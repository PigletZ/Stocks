"""一致性备份、受控自动副本保留及不会覆盖业务库的隔离恢复演练。"""
import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
from sqlalchemy.engine import make_url
from ..config import settings
from .runtime_state import BACKEND_DIR, RuntimeStore, utc_now, redact
try:
    import fcntl
except ImportError:
    fcntl = None

SH=timezone(timedelta(hours=8))
RESERVE = 2 * 1024**3


def required_space(size):
    """One new consistent backup and one temporary restore, plus working space."""
    return 2 * size + RESERVE


def _check_space(source, root):
    if shutil.disk_usage(root).free < required_space(source.stat().st_size):
        raise RuntimeError('备份盘空间不足，需同时容纳新副本、隔离恢复及 2 GiB 余量。未删除旧文件。')


AUTO_PATTERN=re.compile(r'auto-stocks-\d{8}-\d{6}-[a-f0-9]{6}\.sqlite3')
_locks={}
POLICY={'daily_keep':7,'weekly_keep':4,'automatic_subdirectory':'automatic',
        'note':'自动备份保留最近 7 个日期、4 个自然周的代表副本和最近演练通过的副本。手工备份保留全部时间点。'}


def backup_root(directory=None):
    return Path(directory or settings.backup_dir or BACKEND_DIR/'backups').resolve()


def source_path(database_url=None):
    url=make_url(database_url or settings.database_url)
    if url.get_backend_name()!='sqlite' or not url.database or url.database==':memory:':raise RuntimeError('备份仅支持文件型 SQLite 数据库')
    path=Path(url.database).resolve()
    if not path.is_file():raise RuntimeError('源数据库文件不存在')
    return path


def sha256(path):
    digest=hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda:handle.read(8*1024*1024),b''):digest.update(chunk)
    return digest.hexdigest()


def when(value):
    result=datetime.fromisoformat(value.replace('Z','+00:00'))
    if result.tzinfo is None:raise ValueError('备份记录时间缺少时区')
    return result


@contextmanager
def artifact_lock(store, timeout=120):
    store.directory.mkdir(parents=True,exist_ok=True)
    with (store.directory/'backup-artifacts.lock').open('a+') as handle:
        lock=_locks.setdefault(str(store.directory.resolve()),threading.Lock())
        deadline=time.monotonic()+timeout;acquired=False
        while not acquired:
            try:
                if fcntl:fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB);acquired=True
                else:acquired=lock.acquire(blocking=False)
            except BlockingIOError:pass
            if not acquired:
                if time.monotonic()>=deadline:raise RuntimeError('其他备份或恢复演练仍占用文件锁，请稍后重试')
                time.sleep(.1)
        try:yield
        finally:
            if fcntl:fcntl.flock(handle,fcntl.LOCK_UN)
            else:lock.release()


def checked_path(manifest, directory=None):
    root=backup_root(directory);sub=manifest.get('subdirectory','')
    if sub not in ('','automatic'):raise ValueError('备份子目录不受管理')
    name=manifest['filename']
    if not isinstance(name,str) or Path(name).name!=name or not name.endswith('.sqlite3'):raise ValueError('备份文件名不合法')
    if sub and (root/sub).is_symlink():raise ValueError('自动备份目录不能是符号链接')
    parent=(root/sub).resolve();parent.relative_to(root);path=parent/name
    if path.is_symlink() or path.resolve().parent!=parent:raise ValueError('备份文件不能指向其他目录')
    if not path.is_file() or path.stat().st_size!=manifest['size_bytes'] or manifest.get('check')!='ok':raise ValueError('备份文件缺失、大小变化或未通过校验')
    return path


def _write(source,target_dir,prefix,sub='',now=None):
    target_dir.mkdir(parents=True,exist_ok=True,mode=0o700);created=now or utc_now()
    filename=f"{prefix}-{created.strftime('%Y%m%d-%H%M%S')}-{uuid4().hex[:6]}.sqlite3"
    temporary=target_dir/(filename+'.part');target=target_dir/filename
    try:
        descriptor=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600);os.close(descriptor)
        with closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True,timeout=30)) as original:
            with closing(sqlite3.connect(temporary)) as destination:
                original.backup(destination,pages=256,sleep=.05)
                if destination.execute('PRAGMA quick_check').fetchall()!=[('ok',)]:raise RuntimeError('备份未通过一致性校验')
        checksum=sha256(temporary);os.replace(temporary,target)
        return {'filename':filename,'subdirectory':sub,'created_at':created.isoformat(),'verified_at':utc_now().isoformat(),
                'size_bytes':target.stat().st_size,'sha256':checksum,'check':'ok'}
    finally:
        if temporary.exists():temporary.unlink()


def backup_database(database_url=None,directory=None,store=None):
    store=store or RuntimeStore()
    with artifact_lock(store):
        source, root = source_path(database_url), backup_root(directory)
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        _check_space(source, root)
        result = _write(source, root, 'stocks')
        store.write('backup', result)
        return result


def _catalog(store):
    value=store.read('backup-automatic-catalog')
    if value is None:
        if store.path('backup-automatic-catalog').exists():raise RuntimeError('自动备份清单无法读取，未删除任何文件')
        return []
    if value.get('version')!=1 or not isinstance(value.get('entries'),list):raise RuntimeError('自动备份清单格式异常')
    entries = value['entries']
    if any(not isinstance(r, dict) or not isinstance(r.get('filename'), str) or
           not isinstance(r.get('created_at'), str) for r in entries):
        raise RuntimeError('自动备份清单记录异常，未清理文件')
    if len({r['filename'] for r in entries}) != len(entries):
        raise RuntimeError('自动备份清单记录重复，未清理文件')
    return entries


def _registered(row, root):
    if (row.get('subdirectory') != 'automatic' or not AUTO_PATTERN.fullmatch(row['filename'])
            or not re.fullmatch('[0-9a-f]{64}', row.get('sha256') or '')):
        raise ValueError('自动备份记录缺少有效校验信息')
    path = checked_path(row, root)
    if path.stat().st_nlink != 1:
        raise ValueError('备份文件存在其他链接')
    return path


def _prune(entries,root,store):
    eligible=[];unverified=[]
    for record in entries:
        try:
            _registered(record,root);when(record['created_at']);eligible.append(record)
        except (OSError,ValueError,KeyError,TypeError):unverified.append(record)
    ordered=sorted(eligible,key=lambda row:when(row['created_at']),reverse=True)
    kept=set();days=set();weeks=set()
    for row in ordered:
        day=when(row['created_at']).astimezone(SH).date()
        if day not in days and len(days)<POLICY['daily_keep']:days.add(day);kept.add(row['filename'])
        week=day.isocalendar()[:2]
        if week not in weeks and len(weeks)<POLICY['weekly_keep']:weeks.add(week);kept.add(row['filename'])
    proof = store.read('backup-restore')
    if proof is None and store.path('backup-restore').exists():
        raise RuntimeError('恢复证明无法读取，未清理旧副本')
    if proof is not None and (proof.get('check') != 'ok' or not isinstance(proof.get('filename'), str)):
        raise RuntimeError('恢复证明格式异常，未清理旧副本')
    proof = proof or {}
    latest = store.read('backup') or {}
    if latest.get('subdirectory') == 'automatic':
        kept.add(latest.get('filename'))
    if proof.get('check')=='ok' and proof.get('subdirectory')=='automatic':kept.add(proof.get('filename'))
    removed=0;remaining=list(unverified)
    for row in ordered:
        if row['filename'] in kept:remaining.append(row);continue
        path = _registered(row, root)
        if sha256(path) != row['sha256']:
            remaining.append(row)
            unverified.append(row)
            continue
        path.unlink()
        removed += 1
    return remaining,removed,len(unverified)


def automatic_backup(database_url=None,directory=None,store=None,now=None):
    store=store or RuntimeStore();now=now or utc_now();root=backup_root(directory);root.mkdir(parents=True,exist_ok=True,mode=0o700)
    with artifact_lock(store):
        entries=_catalog(store)
        for row in sorted(entries,key=lambda item:item.get('created_at',''),reverse=True):
            try:
                if when(row['created_at']).astimezone(SH).date()==now.astimezone(SH).date():
                    if sha256(_registered(row,root)) == row['sha256']:
                        return {'created':False,'manifest':row,'pruned':0,'unverified':0}
            except (OSError,KeyError,TypeError,ValueError):continue
        source=source_path(database_url)
        _check_space(source, root)
        automatic=root/'automatic'
        if automatic.is_symlink() or automatic.resolve().parent!=root:raise RuntimeError('自动备份目录指向异常，未写入或清理文件')
        manifest=_write(source,automatic,'auto-stocks','automatic',now)
        entries.insert(0, manifest);store.write('backup-automatic-catalog',{'version':1,'entries':entries});store.write('backup',manifest)
        remaining,removed,unverified=_prune(entries,root,store)
        store.write('backup-automatic-catalog',{'version':1,'entries':remaining,'updated_at':utc_now().isoformat()})
        return {'created':True,'manifest':manifest,'pruned':removed,'unverified':unverified}


def _snapshot(connection):
    schema=connection.execute("SELECT type,name,tbl_name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name").fetchall()
    tables=[row[1] for row in schema if row[0]=='table']
    counts={name:connection.execute('SELECT count(*) FROM "'+name.replace('"','""')+'"').fetchone()[0] for name in tables}
    return hashlib.sha256(json.dumps(schema,ensure_ascii=False).encode()).hexdigest(),counts,connection.execute('PRAGMA user_version').fetchone()[0]


def _verify_restore(directory=None,store=None):
    store=store or RuntimeStore();root=backup_root(directory)
    with artifact_lock(store):
        manifest=store.read('backup')
        if not manifest:raise RuntimeError('没有受管理的备份可用于恢复演练')
        original=checked_path(manifest,root);checksum=sha256(original)
        if manifest.get('sha256') and checksum!=manifest['sha256']:raise RuntimeError('备份内容校验和变化，未运行恢复演练')
        if shutil.disk_usage(root).free<original.stat().st_size+RESERVE:raise RuntimeError('隔离恢复空间不足，未修改业务库')
        with tempfile.TemporaryDirectory(prefix='.restore-check-',dir=root) as folder:
            scratch=Path(folder).resolve();assert scratch.parent==root
            restored=scratch/'restored.sqlite3';assert restored.resolve()!=original.resolve()
            with closing(sqlite3.connect(original.as_uri()+'?mode=ro',uri=True,timeout=30)) as source:
                if source.execute('PRAGMA quick_check').fetchall()!=[('ok',)]:raise RuntimeError('备份一致性校验失败')
                before=_snapshot(source)
                with closing(sqlite3.connect(restored)) as destination:source.backup(destination,pages=256,sleep=.05)
            os.chmod(restored,0o600)
            with closing(sqlite3.connect(restored.as_uri()+'?mode=ro',uri=True)) as connection:
                if connection.execute('PRAGMA quick_check').fetchall()!=[('ok',)]:raise RuntimeError('隔离数据库恢复后校验失败')
                if _snapshot(connection)!=before:raise RuntimeError('恢复后的结构、版本或表行数与备份不一致')
        proof={'filename':manifest['filename'],'subdirectory':manifest.get('subdirectory',''),'sha256':checksum,
            'size_bytes':manifest['size_bytes'],
            'restored_at':utc_now().isoformat(),'schema_hash':before[0],'table_count':len(before[1]),
            'row_count':sum(before[1].values()),'check':'ok','note':'仅恢复到私有临时数据库，校验后清理临时副本，未覆盖业务库。'}
        store.write('backup-restore',proof);return proof


def verify_restore(directory=None,store=None):
    store=store or RuntimeStore();manifest=store.read('backup') or {}
    try:result=_verify_restore(directory,store)
    except Exception as error:
        store.write('backup-restore-attempt',{'status':'error','attempted_at':utc_now().isoformat(),
            'filename':manifest.get('filename'),'message':redact(str(error))[:250]})
        raise
    store.write('backup-restore-attempt',{'status':'ok','attempted_at':result['restored_at'],'filename':result['filename']})
    return result
