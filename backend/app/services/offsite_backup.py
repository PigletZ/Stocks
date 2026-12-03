"""Encrypt verified local backups before transfer and verify recovery in a scratch database."""
import hashlib
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from .backup_service import artifact_lock, backup_root, checked_path, sha256, _snapshot
from .runtime_state import RuntimeStore, utc_now


OBJECT_NAME = re.compile(r'stocks-\d{8}T\d{6}-[a-f0-9]{32}\.sqlite3\.gpg')


def _run(command, operation, timeout=1800):
    # 不将可能含凭据或远端路径的工具诊断写入任务记录。
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RuntimeError(f'{operation}未完成，请检查工具配置及网络') from error
    if result.returncode:
        raise RuntimeError(f'{operation}失败，请检查密钥、目标权限或网络')


def configuration():
    remote = os.getenv('STOCKS_OFFSITE_REMOTE', '').strip().rstrip('/')
    fingerprint = os.getenv('STOCKS_OFFSITE_RECIPIENT', '').strip().upper()
    if not remote and not fingerprint:
        return None
    if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_ -]*:[^\s]+', remote):
        raise ValueError('请配置包含目录的 rclone 远端')
    if not re.fullmatch(r'[A-F0-9]{40}|[A-F0-9]{64}', fingerprint):
        raise ValueError('请配置接收方完整 GPG 公钥指纹')
    return remote, fingerprint


def _readback(remote, name, output):
    if not OBJECT_NAME.fullmatch(name):
        raise ValueError('异地备份对象名称无效')
    _run(['rclone', 'copyto', remote+'/'+name, str(output)], '读取异地副本')


def upload(remote, fingerprint, store=None, directory=None):
    store = store or RuntimeStore()
    root = backup_root(directory)
    endpoint = hashlib.sha256(remote.encode()).hexdigest()
    with tempfile.TemporaryDirectory(prefix='.offsite-', dir=root) as scratch:
        work = Path(scratch)
        with artifact_lock(store):
            manifest = store.read('backup')
            if not manifest:
                raise RuntimeError('没有通过校验的本机备份')
            source = checked_path(manifest, root)
            checksum = sha256(source)
            if checksum != manifest.get('sha256'):
                raise RuntimeError('本机备份校验和变化')
            last = store.read('backup-offsite') or {}
            if (last.get('source_sha256'), last.get('recipient'), last.get('endpoint'),
                    last.get('source_created_at')) == (checksum, fingerprint, endpoint, manifest['created_at']):
                return last
            if shutil.disk_usage(root).free < source.stat().st_size * 2 + 512 * 1024**2:
                raise RuntimeError('加密和传输核验所需临时空间不足')
            with closing(sqlite3.connect(source.as_uri()+'?mode=ro', uri=True)) as connection:
                snapshot = _snapshot(connection)
            name = f"stocks-{utc_now().strftime('%Y%m%dT%H%M%S')}-{uuid4().hex}.sqlite3.gpg"
            encrypted = work / name
            _run(['gpg', '--batch', '--no-tty', '--trust-model', 'always', '--recipient', fingerprint,
                  '--output', str(encrypted), '--encrypt', str(source)], '加密本机备份')
        digest = sha256(encrypted)
        _run(['rclone', 'copyto', '--immutable', str(encrypted), remote+'/'+name], '上传加密备份')
        copy = work/'readback.gpg'
        _readback(remote, name, copy)
        if sha256(copy) != digest:
            raise RuntimeError('异地副本传输校验失败')
    proof = {'object': name, 'endpoint': endpoint, 'recipient': fingerprint, 'source_sha256': checksum,
             'sha256': digest, 'schema': snapshot[0], 'counts': snapshot[1], 'user_version': snapshot[2],
             'uploaded_at': utc_now().isoformat(), 'source_created_at': manifest['created_at']}
    store.write('backup-offsite', proof)
    return proof


def verify(remote, store=None, directory=None, name=None, digest=None, source_digest=None):
    store = store or RuntimeStore()
    root = backup_root(directory)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    proof = None
    if name is None:
        proof = store.read('backup-offsite')
        if not proof or proof.get('endpoint') != hashlib.sha256(remote.encode()).hexdigest():
            raise RuntimeError('当前远端没有可核对的上传记录')
        name, digest, source_digest = proof['object'], proof['sha256'], proof['source_sha256']
    for checksum in (digest, source_digest):
        if not re.fullmatch(r'[a-f0-9]{64}', checksum or ''):
            raise ValueError('需要上传时记录的密文和原件 SHA-256')
    with tempfile.TemporaryDirectory(prefix='.offsite-restore-', dir=root) as scratch:
        work = Path(scratch)
        ciphertext, restored = work/'download.gpg', work/'restored.sqlite3'
        _readback(remote, name, ciphertext)
        if sha256(ciphertext) != digest:
            raise RuntimeError('异地密文校验和不匹配')
        _run(['gpg', '--batch', '--no-tty', '--output', str(restored), '--decrypt', str(ciphertext)], '解密异地备份')
        if sha256(restored) != source_digest:
            raise RuntimeError('异地恢复原件校验和不匹配')
        with closing(sqlite3.connect(restored.as_uri()+'?mode=ro', uri=True)) as connection:
            if connection.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                raise RuntimeError('异地恢复副本完整性校验失败')
            schema, counts, version = _snapshot(connection)
        if proof and (schema, counts, version) != (proof['schema'], proof['counts'], proof['user_version']):
            raise RuntimeError('异地恢复副本结构或行数不匹配')
    result = {'object': name, 'verified_at': utc_now().isoformat(), 'tables': len(counts), 'rows': sum(counts.values())}
    store.write('backup-offsite-restore', result)
    return result
