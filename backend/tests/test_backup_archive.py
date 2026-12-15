import gzip
import shutil
import sqlite3
import unittest
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock, patch

import test_system as fixtures
from app.services import backup_archive as archive
from app.services.backup_service import sha256, backup_database, automatic_backup, required_space


class ArchiveTests(unittest.TestCase):
    setUp = fixtures.SystemTests.setUp

    def prepare(self):
        self.dir = self.root / 'backups'
        self.dir.mkdir()
        self.db = self.root / 'live.db'
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('create table records(value blob)')
            db.execute('insert into records values (zeroblob(90000))')
        self.files = []
        for days in (1, 2, 4, 6, 7, 8, 9, 10, 11):
            name = (self.now - timedelta(days=days)).strftime('stocks-%Y%m%d-%H%M%S-123abc.sqlite3')
            self.files.append(Path(shutil.copyfile(self.db, self.dir / name)))
        self.opts = dict(directory=self.dir, database_url='sqlite:///' + str(self.db), store=self.store, now=self.now)
        self.usage = patch('app.services.backup_archive.shutil.disk_usage', return_value=Mock(free=10*1024**3))
        self.disk = self.usage.start()
        self.addCleanup(self.usage.stop)

    def test_preview_and_roundtrip_preserve_live_latest_proof_and_recent(self):
        self.prepare()
        self.store.write('backup', {'filename':self.files[-1].name})
        self.store.write('backup-restore', {'filename':self.files[-2].name})
        self.assertEqual(archive.archive_manual(**self.opts)['eligible'], 2)
        self.assertTrue(all(p.exists() for p in self.files))
        result = archive.archive_manual(**self.opts, apply=True)
        self.assertEqual(result['archived'], 1)
        copy = next(self.dir.glob('*.gz'))
        self.assertEqual(result['saved_bytes'], self.db.stat().st_size-copy.stat().st_size)
        self.assertEqual([p for p in self.files if not p.exists()], [self.files[-3]])
        self.assertEqual(archive.archive_manual(**self.opts)['eligible'], 1)
        out = self.root/'verified.db'
        archive.extract(copy.name, out, self.dir)
        self.assertEqual(sha256(out), sha256(self.db))
        with self.assertRaises(FileExistsError):
            archive.extract(copy.name, self.db, self.dir)
        with self.assertRaises(ValueError):
            archive.extract('../'+copy.name, self.root/'elsewhere', self.dir)
        copy.write_bytes(gzip.compress(b'corruption'))
        with self.assertRaises(ValueError):
            archive.extract(copy.name, self.root/'bad.db', self.dir)
        self.assertFalse((self.root/'bad.db').exists())

    def test_skip_live_unmanaged_linked_and_active_files(self):
        self.prepare()
        self.opts['database_url']='sqlite:///'+str(self.files[-1])
        shutil.copyfile(self.db, self.dir/'manual.sqlite3')
        (self.dir/(self.files[-2].name+'-wal')).touch()
        import os
        os.link(self.files[-3], self.dir/'other.sqlite3')
        plan = archive.archive_manual(**self.opts,apply=True,limit=20)
        self.assertEqual(plan['archived'],1)
        self.assertTrue(all(p.exists() for p in self.files[-3:]))
        self.assertTrue((self.dir/'manual.sqlite3').exists())

    def test_failures_leave_original_in_place(self):
        self.prepare()
        self.disk.return_value.free = 0
        with self.assertRaises(RuntimeError):
            archive.archive_manual(**self.opts, apply=True)
        self.disk.return_value.free = 10*1024**3
        with patch.object(archive, '_unpack', side_effect=ValueError('bad checksum')):
            with self.assertRaises(ValueError):
                archive.archive_manual(**self.opts,apply=True)
        self.assertTrue(all(p.exists() for p in self.files))
        self.assertEqual(list(self.dir.glob('*.gz')), [])
        self.store.write('backup-restore', {})
        with self.assertRaises(RuntimeError):
            archive.archive_manual(**self.opts,apply=True)

    def test_inventory_preview_and_reserve_are_read_only(self):
        self.prepare()
        self.disk.return_value.total = 40 * 1024**3
        original_size = self.db.stat().st_size
        saved = archive.archive_manual(**self.opts, apply=True, limit=2)['saved_bytes']
        view = archive.storage_summary(**self.opts, source_bytes=original_size)
        self.assertEqual(view['groups']['compressed']['count'], 2)
        self.assertEqual(view['groups']['manual']['count'], 7)
        self.assertEqual(view['eligible'], 2)
        self.assertEqual(view['saved_bytes'], saved)
        self.assertEqual(view['total_bytes'] + saved, original_size * len(self.files))
        self.assertEqual(view['state'], 'ok')
        self.disk.return_value.free = required_space(original_size) - 1
        self.assertEqual(archive.storage_summary(**self.opts, source_bytes=original_size)['state'], 'blocked')
        with self.assertRaises(RuntimeError):
            backup_database(self.opts['database_url'], self.dir, self.store)
        self.assertEqual(len(list(self.dir.iterdir())), len(self.files))

    def test_tampered_automatic_backup_is_not_reused_or_deleted(self):
        self.prepare()
        first = automatic_backup(**self.opts)['manifest']
        path = self.dir/'automatic'/first['filename']
        path.write_bytes(b'x' * first['size_bytes'])
        second = automatic_backup(**self.opts)
        self.assertTrue(second['created'])
        self.assertEqual(second['unverified'], 1)
        self.assertTrue(path.exists())
        self.assertTrue((path.parent/second['manifest']['filename']).exists())
        self.assertFalse(automatic_backup(**self.opts)['created'])

    def test_archive_refuses_sidecars_and_changed_sources_during_verification(self):
        self.prepare()
        original = self.files[-1]
        verify = archive._unpack

        def change(*args, **kwargs):
            count = verify(*args, **kwargs)
            Path(str(original)+'-journal').touch()
            return count

        with patch.object(archive, '_unpack', side_effect=change):
            with self.assertRaises(RuntimeError):
                archive.archive_manual(**self.opts, apply=True)
        self.assertTrue(original.exists())
        self.assertEqual(sha256(original), sha256(self.db))

    def test_nightly_run_limits_archive_work_and_preserves_backup_on_error(self):
        self.prepare()
        from scripts import backup_database as script
        with patch.object(script, 'archive_manual', side_effect=OSError('failed')) as convert, \
                patch.object(script, 'record_progress') as record, \
                patch.object(script, 'automatic_backup') as run:
            run.return_value = {'created': True, 'unverified': 0}
            script.main.__wrapped__(True)
            convert.assert_called_once_with(apply=True,limit=1)
            self.assertEqual(record.call_args.kwargs['failed'], 1)
            run.return_value = {'created': False, 'unverified': 0}
            script.main.__wrapped__(True)
            self.assertEqual(convert.call_count, 1)

    def test_always_keeps_three_newest_even_across_long_gaps(self):
        self.prepare()
        self.opts['now'] += timedelta(days=60)
        result=archive.archive_manual(**self.opts,apply=True,limit=40)
        self.assertEqual(result['archived'],6)
        self.assertTrue(all(p.exists() for p in self.files[:3]))
        self.assertEqual(archive.archive_manual(**self.opts,apply=True)['eligible'],0)
