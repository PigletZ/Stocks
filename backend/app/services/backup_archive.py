"""Lossless local storage for older manual SQLite backups, under the backup lock."""
import gzip
import hashlib
import os
import re
import shutil
import sqlite3
import stat
import tempfile
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .backup_service import AUTO_PATTERN, RESERVE, artifact_lock, backup_root, required_space, source_path
from .runtime_state import RuntimeStore, utc_now

MANUAL = re.compile(r'stocks-(\d{8}-\d{6})-[a-f0-9]{6}\.sqlite3')
ARCHIVE = re.compile(r'(?P<source>' + MANUAL.pattern + r')\.(?P<digest>[a-f0-9]{64})\.gz')
KEEP_COUNT = 3
KEEP_DAYS = 7
CHUNK = 1024**2


def _stamp(path):
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise ValueError('仅处理无其他硬链接的普通备份')
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def _has_sidecars(path):
    return any(os.path.lexists(str(path) + suffix) for suffix in ('-wal', '-shm', '-journal'))


def _protected(store):
    protected = set()
    for key in ('backup', 'backup-restore', 'backup-restore-attempt'):
        record = store.read(key)
        if record is None and not store.path(key).exists():
            continue
        if not record or not isinstance(record.get('filename'), str):
            raise RuntimeError('最近备份或演练记录异常，跳过归档')
        protected.add(record['filename'])
    return protected


def candidates(root, store, now, live):
    if not root.is_dir():
        return []
    protected = _protected(store)
    records = []
    for path in root.iterdir():
        archived = ARCHIVE.fullmatch(path.name)
        if archived:
            protected.add(archived['source'])
        match = MANUAL.fullmatch(path.name)
        if not match:
            continue
        try:
            stamp = _stamp(path)
            created = datetime.strptime(match[1], '%Y%m%d-%H%M%S').replace(tzinfo=timezone.utc)
        except (FileNotFoundError, ValueError):
            continue
        if path == live or created > now or _has_sidecars(path):
            continue
        records.append((created, stamp[3], path))
    records.sort(reverse=True)
    cutoff = now - timedelta(days=KEEP_DAYS)
    return [p for created, _, p in records[KEEP_COUNT:] if created < cutoff and p.name not in protected][::-1]


def _sync_directory(root):
    if os.name == 'posix':
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _unpack(path, expected, output=None, limit=None):
    digest = hashlib.sha256()
    size = 0
    with gzip.open(path, 'rb') as reader:
        for chunk in iter(lambda: reader.read(CHUNK), b''):
            size += len(chunk)
            if limit is not None and size > limit:
                raise ValueError('解压数据超出预期大小或磁盘余量')
            digest.update(chunk)
            if output:
                output.write(chunk)
    if digest.hexdigest() != expected:
        raise ValueError('归档内容校验和不符')
    return size


def _compress(path, live):
    """Publish without replacing any file. Keep the original unless the archive round-trips."""
    root = path.parent
    original = _stamp(path)
    if path == live or not MANUAL.fullmatch(path.name) or _has_sidecars(path):
        raise ValueError('备份文件当前不可归档')
    if shutil.disk_usage(root).free < original[2] + RESERVE:
        raise RuntimeError('压缩临时空间不足，保留原文件')
    digest = hashlib.sha256()
    with tempfile.TemporaryDirectory(prefix='.compress-', dir=root) as temp:
        part = Path(temp) / 'copy.gz'
        with path.open('rb') as src, part.open('xb') as dst:
            if src.read(16) != b'SQLite format 3\x00':
                raise ValueError('不是 SQLite 文件，保留原文件')
            src.seek(0)
            with gzip.GzipFile(filename='', fileobj=dst, mode='wb', compresslevel=1, mtime=0) as stream:
                for chunk in iter(lambda: src.read(CHUNK), b''):
                    digest.update(chunk)
                    stream.write(chunk)
            dst.flush()
            os.fsync(dst.fileno())
        size = part.stat().st_size
        if size >= original[2]:
            return 0
        checksum = digest.hexdigest()
        if _unpack(part, checksum, limit=original[2]) != original[2]:
            raise ValueError('还原字节数不一致，保留原文件')
        archive = root / (path.name + '.' + checksum + '.gz')
        os.chmod(part, 0o600)
        os.link(part, archive)
        _sync_directory(root)
        if (_stamp(path) != original or _has_sidecars(path) or archive.is_symlink()
                or not archive.samefile(part)):
            raise RuntimeError('备份或归档文件已变化，保留原文件')
        path.unlink()
        _sync_directory(root)
    return original[2] - size


def archive_manual(*, apply=False, limit=1, directory=None, store=None, database_url=None, now=None, progress=None):
    store = store or RuntimeStore()
    root = backup_root(directory)
    live = source_path(database_url)
    now = now or utc_now()
    with artifact_lock(store):
        plan = candidates(root, store, now, live)
        summary = {'eligible': len(plan), 'source_bytes': sum(p.stat().st_size for p in plan),
                   'archived': 0, 'saved_bytes': 0}
    if not apply:
        return summary
    if not 1 <= limit <= 100:
        raise ValueError('每批归档 1 到 100 份')
    for path in plan[:limit]:
        # Release the lock between files so the regular backup and restore jobs can proceed.
        with artifact_lock(store):
            if path not in candidates(root, store, now, live):
                continue
            saved = _compress(path, live)
            if saved:
                summary['archived'] += 1
                summary['saved_bytes'] += saved
                store.write('backup-archive', {**summary, 'updated_at': utc_now().isoformat()})
        if progress:
            progress(summary)
    return summary


def extract(name, output, directory=None):
    """Export a byte-identical SQLite file to a new path. Never replace a database."""
    match = ARCHIVE.fullmatch(name)
    if not match:
        raise ValueError('请指定归档文件名，不含目录')
    path = backup_root(directory) / name
    _stamp(path)
    target = Path(output).absolute()
    if os.path.lexists(target) or _has_sidecars(target):
        raise FileExistsError('目标路径已有文件，不覆盖')
    with tempfile.TemporaryDirectory(prefix='.extract-', dir=target.parent) as temp:
        part = Path(temp) / 'copy.sqlite3'
        with part.open('xb') as dst:
            size = _unpack(path, match['digest'], dst, shutil.disk_usage(target.parent).free - RESERVE)
            dst.flush()
            os.fsync(dst.fileno())
        os.chmod(part, 0o600)
        with closing(sqlite3.connect(part.as_uri() + '?mode=ro', uri=True)) as db:
            if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                raise ValueError('归档解压后 SQLite 一致性检查失败')
        os.link(part, target)
        _sync_directory(target.parent)
    return size


def storage_summary(store, now, source_bytes, directory=None, database_url=None):
    """Read metadata only. Never compress files or checksum whole backups on a page view."""
    root = backup_root(directory)
    groups = {name: {'count': 0, 'size_bytes': 0}
              for name in ('manual', 'automatic', 'compressed', 'other')}
    saved = 0
    try:
        if not root.is_dir():
            return None
        auto = root / 'automatic'
        if auto.is_symlink():
            raise ValueError('自动备份目录异常')
        for folder in (root, auto):
            if not folder.is_dir():
                continue
            for path in folder.iterdir():
                st = path.lstat()
                if not stat.S_ISREG(st.st_mode):
                    continue
                key = 'other'
                if folder == auto:
                    if AUTO_PATTERN.fullmatch(path.name):
                        key = 'automatic'
                elif MANUAL.fullmatch(path.name):
                    key = 'manual'
                elif ARCHIVE.fullmatch(path.name):
                    key = 'compressed'
                    # gzip stores the original length modulo 2**32. This is a lower
                    # bound for larger files, not a substitute for the restore check.
                    if st.st_size >= 18:
                        with path.open('rb') as handle:
                            if handle.read(2) == b'\x1f\x8b':
                                handle.seek(-4, 2)
                                saved += max(0, int.from_bytes(handle.read(4), 'little') - st.st_size)
                groups[key]['count'] += 1
                groups[key]['size_bytes'] += st.st_size
        usage = shutil.disk_usage(root)
        needed = required_space(source_bytes) if source_bytes else None
        low = needed is not None and usage.free < needed
        pressure = usage.free < max(RESERVE, usage.total * .15, (needed or 0) + (source_bytes or 0))
        pending = None
        if source_bytes:
            pending = len(candidates(root, store, now, source_path(database_url)))
        return {'groups': groups, 'total_bytes': sum(g['size_bytes'] for g in groups.values()),
                'saved_bytes': saved, 'eligible': pending, 'free_bytes': usage.free,
                'required_bytes': needed, 'state': 'blocked' if low else 'warning' if pressure else 'ok',
                'keep_count': KEEP_COUNT, 'keep_days': KEEP_DAYS,
                'last_archive_at': (store.read('backup-archive') or {}).get('updated_at')}
    except (OSError, RuntimeError, ValueError):
        return {'state': 'unknown'}
