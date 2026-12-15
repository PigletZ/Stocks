import copy
import json
import sqlite3
from contextlib import closing
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import Mock,patch
import pandas as pd
from sqlmodel import select
import test_system as fixtures
from app.models import Stock,WatchlistItem,ShortTermMinute,ShortTermPeriod,ShortTermEvent,ShortTermSamplingRound
from app.services.minute_budget import MinuteBudget,MinuteBudgetError,capability
from app.services.runtime_state import SystemPreferences,save_preferences
from app.services.tushare_client import TushareError
from app.services.short_term_monitor import scan_intraday
from app.services.short_term_coverage import check_sampling, sampling_status
from app.services.notifications import NotificationService
from app.services import backup_service as backups
from scripts.install_backup_monitor import updated_crontab


class ReliabilityTests(unittest.TestCase):
    setUp=fixtures.SystemTests.setUp

    def budget(self,now=None,limit=None):
        if limit is not None:save_preferences(SystemPreferences(minute_hourly_limit=limit),self.store)
        def calendar(start, end):
            days = [start + timedelta(days=offset) for offset in range((end - start).days + 1)]
            return [day for day in days if day.weekday() < 5], self.now
        return MinuteBudget(self.store,now or self.now,calendar)

    def stock(self):
        self.session.add(Stock(code='600519',name='fixture',exchange='SH'))
        self.session.add(WatchlistItem(stock_code='600519',created_at=datetime(2026,1,1)))
        self.session.commit()

    def calendar(self):
        self.etf.cached_trade_dates=Mock(return_value=([self.now.date()],self.now))

    def database(self):
        path=self.root/'live.sqlite3'
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('CREATE TABLE original (id INTEGER PRIMARY KEY, value TEXT)')
            db.execute('INSERT INTO original VALUES (1,?)',('original data',))
            db.execute('PRAGMA user_version=7')
        return path

    def test_low_quota_disables_continuous_rules_and_read_does_not_write(self):
        policy=self.budget().policy(1)
        self.assertEqual(policy['hourly_limit'],10);self.assertFalse(policy['continuous_rules_available'])
        self.assertGreater(policy['sampling_interval_seconds'],360)
        self.assertFalse(self.store.path('minute-budget').exists())

    def test_rolling_hour_budget_survives_new_instances_and_spaces_rounds(self):
        for index in range(10):
            now=self.now+timedelta(seconds=365*index)
            self.assertTrue(self.budget(now).reserve(1)['allowed'])
            self.assertFalse(self.budget(now+timedelta(seconds=1)).reserve(1)['allowed'])
        self.assertFalse(self.budget(self.now+timedelta(seconds=3600)).reserve(1)['allowed'])
        self.assertTrue(self.budget(self.now+timedelta(seconds=3650)).reserve(1)['allowed'])

    def test_multiple_batches_are_reserved_before_network_and_failed_calls_not_refunded(self):
        self.assertTrue(self.budget().reserve(4)['allowed'])
        self.assertEqual(len(self.store.read('minute-budget')['attempts']),4)
        self.budget().failure(RuntimeError('upstream fixture HTTP 502'))
        self.assertEqual(len(self.store.read('minute-budget')['attempts']),4)
        self.assertEqual(self.budget().policy(4)['required_hourly_calls'],240)

    def test_concurrent_reservations_cannot_overspend_same_round(self):
        with ThreadPoolExecutor(max_workers=8) as executor:
            decisions=list(executor.map(lambda _:self.budget().reserve(1)['allowed'],range(16)))
        self.assertEqual(sum(decisions),1)
        self.assertEqual(len(self.store.read('minute-budget')['attempts']),1)

    def test_actual_hour_limit_reduces_config_and_persists_cooldown(self):
        budget=self.budget(limit=120);self.assertTrue(budget.policy(1)['continuous_rules_available'])
        budget.reserve(1);budget.failure(TushareError('rt_min 频率超限(10次/小时)',kind='rate_limit'))
        policy=self.budget(self.now+timedelta(minutes=20)).policy(1)
        self.assertEqual(policy['hourly_limit'],10);self.assertFalse(policy['allowed'])
        self.assertIn('频率超限',policy['last_error'])
        self.assertFalse(self.budget(self.now+timedelta(minutes=59)).reserve(1)['allowed'])
        self.assertTrue(self.budget(self.now+timedelta(seconds=3606)).reserve(1)['allowed'])

    def test_manual_config_change_cannot_bypass_active_cooldown(self):
        budget=self.budget();budget.reserve(1);budget.failure(TushareError('rt_min 10次/小时',kind='rate_limit'))
        changed=self.budget(self.now+timedelta(seconds=10),limit=600)
        self.assertFalse(changed.reserve(1)['allowed'])

    def test_daily_quota_reserves_one_round_per_window_and_keeps_afternoon_capacity(self):
        save_preferences(SystemPreferences(minute_hourly_limit=120,minute_daily_limit=3),self.store)
        morning = self.now.replace(hour=3,minute=31,second=0)
        policy = self.budget(morning-timedelta(hours=1)).policy(1,scheduled=True)
        self.assertFalse(policy['continuous_rules_available'])
        self.assertEqual(policy['planned_times'], ['11:30','14:00','15:00'])
        self.assertEqual(policy['remaining_today'],3)
        self.assertTrue(self.budget(morning).reserve(1,scheduled=True)['allowed'])
        self.assertFalse(self.budget(morning+timedelta(seconds=10)).reserve(1,scheduled=True)['allowed'])
        afternoon = morning.replace(hour=6,minute=1)
        self.assertTrue(self.budget(afternoon).reserve(1,scheduled=True)['allowed'])
        final = afternoon+timedelta(hours=1)
        self.assertEqual(self.budget(final).reserve(1,scheduled=True)['remaining_today'],0)
        self.assertEqual(self.budget(final).policy(1,scheduled=True)['blocked'],'daily_budget')
        self.assertTrue(self.budget(morning+timedelta(days=1)).reserve(1,scheduled=True)['allowed'])

    def test_next_request_uses_confirmed_holidays_for_both_sampling_modes(self):
        closing = self.now.replace(hour=8, minute=5, second=0)
        next_session = closing.date() + timedelta(days=4)
        calendar = Mock(side_effect=lambda start, end: (
            [day for day in (closing.date(), next_session) if start <= day <= end], self.now))
        policy = MinuteBudget(self.store, closing, calendar).policy(1, scheduled=True)
        self.assertEqual(policy['next_request_at'], f'{next_session}T02:01:00+00:00')
        save_preferences(SystemPreferences(minute_hourly_limit=80), self.store)
        continuous = MinuteBudget(self.store, closing, calendar).policy(1, scheduled=True)
        self.assertEqual(continuous['next_request_at'], f'{next_session}T01:31:00+00:00')
        self.assertFalse(continuous['allowed'])
        pending = MinuteBudget(self.store, closing, Mock(return_value=None)).policy(1, scheduled=True)
        self.assertTrue(pending['calendar_pending'])
        self.assertIsNone(pending['next_request_at'])
        self.assertFalse(pending['allowed'])

    def test_next_request_today_does_not_depend_on_next_year_cache(self):
        closing_day = self.now.date().replace(month=12, day=31)
        morning = datetime.combine(closing_day, datetime.min.time(), tzinfo=timezone.utc).replace(hour=1)
        def calendar(start, end):
            return ([closing_day], self.now) if start == end == closing_day else None
        pending = MinuteBudget(self.store, morning, calendar).policy(1, scheduled=True)
        self.assertEqual(pending['next_request_at'], f'{closing_day}T02:01:00+00:00')
        evening = MinuteBudget(self.store, morning.replace(hour=8, minute=5), calendar).policy(1, scheduled=True)
        self.assertTrue(evening['calendar_pending'])
        self.assertIsNone(evening['next_request_at'])

    def test_legacy_daily_limit_does_not_block_the_following_morning(self):
        last = self.now.replace(hour=5,minute=22,second=0)
        self.store.write('minute-budget',{'version':1,'attempts':[], 'configured_limit':10,'observed_limit':10,
            'last_error':'rt_min 访问频率超限(10次/天)', 'last_error_at':last.isoformat(),
            'retry_after':(last+timedelta(seconds=86405)).isoformat()})
        now = last+timedelta(days=1,hours=-3,minutes=-21)
        attempt = self.budget(now).reserve(1,scheduled=True)
        self.assertTrue(attempt['allowed'])
        self.assertEqual(attempt['daily_limit'],10)
        self.assertEqual(attempt['remaining_today'],9)
        self.budget(now).failure(TushareError('rt_min 频率超限(10次/天)',kind='rate_limit'))
        same_day = self.budget(now+timedelta(hours=4)).policy(1,scheduled=True)
        self.assertEqual(same_day['remaining_today'],0)
        self.assertEqual(same_day['blocked'],'daily_budget')
        self.assertIsNone(self.store.read('minute-budget')['retry_after'])

    def test_continuous_mode_uses_minute_slots_despite_cron_jitter(self):
        first=self.now.replace(second=20)
        self.assertTrue(self.budget(first,limit=120).reserve(1)['allowed'])
        self.assertFalse(self.budget(first+timedelta(seconds=10)).reserve(1)['allowed'])
        self.assertTrue(self.budget(first+timedelta(seconds=45)).reserve(1)['allowed'])

    def test_legacy_polling_initializes_conservative_one_hour_boundary(self):
        self.store.write('short-term-intraday',{'phase':'trading','pool':3,'checked_at':self.now.isoformat(),
            'errors':['Tushare rt_min 频率超限(10次/小时)']})
        policy=self.budget().reserve(1)
        self.assertFalse(policy['allowed']);self.assertEqual(policy['observed_hourly_limit'],10)
        self.assertTrue(self.budget(self.now+timedelta(seconds=3606)).reserve(1)['allowed'])

    def test_corrupt_budget_and_future_clock_fail_closed(self):
        self.budget().initialize();self.store.path('minute-budget').write_text('bad json')
        with self.assertRaises(MinuteBudgetError):self.budget().reserve(1)
        self.store.write('minute-budget',{'version':1,'attempts':[(self.now+timedelta(hours=1)).isoformat()]})
        with self.assertRaises(MinuteBudgetError):self.budget().reserve(1)

    def test_low_frequency_uses_a_closed_period_without_running_continuous_event_rules(self):
        self.stock();self.calendar();now=self.now.replace(hour=2,minute=1,second=0)
        client=Mock();client.query.return_value=pd.DataFrame([
            {'ts_code':'600519.SH','time':'2026-11-19 10:00:00','open':10,'close':10.3,'amount':100}])
        for offset in range(1,22):self.session.add(ShortTermMinute(stock_code='600519',bar_time=(now-timedelta(minutes=offset)).replace(tzinfo=None),close='10',amount='10'))
        self.session.commit()
        report=scan_intraday(self.session,client,self.etf,self.store,now)
        self.assertEqual(report['status'],'ready');self.assertEqual(report['fresh'],1)
        client.query.assert_called_once_with('rt_min',ts_code='600519.SH',freq='30MIN')
        self.assertEqual(report['move_ready'],0)
        self.assertEqual(report['period_ready'],1)
        sampling = self.session.exec(select(ShortTermSamplingRound)).one()
        self.assertEqual((sampling.period_minutes, sampling.status, sampling.expected, sampling.received), (30, 'complete', 1, 1))
        self.assertEqual(self.session.exec(select(ShortTermPeriod)).one().opening,'10')
        event = self.session.exec(select(ShortTermEvent)).one()
        self.assertEqual(event.kind,'move_30m')
        evidence = json.loads(event.snapshot_json)['period']
        self.assertTrue(evidence['from'].endswith('01:30:00+00:00'))
        self.assertTrue(evidence['to'].endswith('02:00:00+00:00'))
        second=Mock();later=scan_intraday(self.session,second,self.etf,self.store,now+timedelta(minutes=1))
        second.query.assert_not_called();self.assertEqual(later['status'],'waiting')
        self.assertEqual(later['quota']['last_success']['fresh'],1)

    def test_verified_continuous_budget_still_requires_six_real_consecutive_bars(self):
        self.stock();self.calendar();self.budget(limit=60)
        start=self.now.replace(hour=2,minute=0,second=0)
        for index in range(6):
            now=start+timedelta(minutes=index);client=Mock()
            client.query.return_value=pd.DataFrame([{'ts_code':'600519.SH','time':f'2026-11-19 10:0{index}:00','close':10+index*.1,'amount':100}])
            report=scan_intraday(self.session,client,self.etf,self.store,now)
            if index<5:self.assertEqual(report['move_ready'],0)
        self.assertEqual(report['move_ready'],1)
        self.assertTrue(self.session.exec(select(ShortTermEvent)).all())

    def test_rate_limit_error_has_real_cause_and_blocks_next_worker(self):
        self.stock();self.calendar();self.budget(limit=120);now=self.now.replace(hour=2,minute=1,second=0)
        client=Mock();client.query.side_effect=TushareError('rt_min 频率超限(10次/小时)',kind='rate_limit')
        report=scan_intraday(self.session,client,self.etf,self.store,now)
        self.assertEqual(report['source_errors'],0);self.assertEqual(report['status'],'limited')
        self.assertIn('10次/小时',report['message'])
        next_client=Mock();scan_intraday(self.session,next_client,self.etf,self.store,now+timedelta(minutes=5))
        next_client.query.assert_not_called()

    def test_sampler_distinguishes_no_data_from_a_missing_window_and_waits_for_grace(self):
        self.stock(); self.calendar()
        before = self.now.replace(hour=1, minute=58, second=0)
        self.assertEqual(check_sampling(self.session, self.store, before, self.etf)['state'], 'pending')
        client = Mock()
        client.query.return_value = pd.DataFrame()
        first = before.replace(hour=2, minute=1)
        scan_intraday(self.session, client, self.etf, self.store, first)
        empty = check_sampling(self.session, self.store, first, self.etf)
        self.assertEqual((empty['reason'], empty['failed'], empty['missed']), ('empty', 1, 0))
        not_due = check_sampling(self.session, self.store, first.replace(minute=34), self.etf)
        self.assertEqual(not_due['rounds'][1]['status'], 'pending')
        missed = check_sampling(self.session, self.store, first.replace(minute=35), self.etf)
        self.assertEqual((missed['reason'], missed['failed'], missed['missed']), ('missed', 1, 1))
        self.assertEqual(len(self.session.exec(select(ShortTermEvent)).all()), 1)

    def test_provider_quota_incident_is_readonly_on_status_deduplicated_and_recovers_next_day(self):
        self.stock(); self.calendar()
        save_preferences(SystemPreferences(minute_daily_limit=10), self.store)
        now = self.now.replace(hour=2, minute=1, second=0)
        limited = Mock()
        limited.query.side_effect = TushareError('rt_min 频率超限(10次/天)', kind='rate_limit')
        scan_intraday(self.session, limited, self.etf, self.store, now)
        today = now.date()
        budget = capability(self.session, self.store, now)
        self.assertEqual((budget['reserved_today'], budget['provider_daily_exhausted']), (1, True))
        report = sampling_status(self.session, today, now, 'trading', budget, {})
        self.assertEqual((report['state'], report['reason'], report['complete']), ('interrupted', 'provider_quota', 0))
        self.assertEqual(report['rounds'][1]['status'], 'paused')
        self.assertFalse(self.session.exec(select(ShortTermEvent)).all())
        check_sampling(self.session, self.store, now, self.etf)
        next_slot = now.replace(minute=31)
        bypass = Mock()
        scan_intraday(self.session, bypass, self.etf, self.store, next_slot)
        bypass.query.assert_not_called()
        coverage = check_sampling(self.session, self.store, next_slot, self.etf)
        self.assertEqual((coverage['failed'], coverage['not_requested']), (1, 1))
        self.assertEqual((coverage['rounds'][0]['attempted'], coverage['rounds'][1]['attempted']), (True, False))
        assistant = Mock()
        assistant.dashboard.return_value = {'reminders': [], 'scope_count': 0}
        active = NotificationService(next_slot, assistant).get(self.session, source='monitor')['items']
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]['link']['query']['mode'], 'intraday')
        tomorrow = now + timedelta(days=1)
        self.etf.cached_trade_dates.return_value = ([tomorrow.date()], tomorrow)
        recovered = Mock()
        recovered.query.return_value = pd.DataFrame([{'ts_code': '600519.SH', 'time': '2026-11-20 10:00:00',
                                                      'open': 10, 'close': 10, 'amount': 100}])
        scan_intraday(self.session, recovered, self.etf, self.store, tomorrow)
        check_sampling(self.session, self.store, tomorrow, self.etf)
        result = NotificationService(tomorrow, assistant).get(self.session, source='monitor', state='all')['items']
        self.assertEqual([(item['state'], item['title']) for item in result], [('resolved', '盘中异动监测已恢复')])

    def test_watchdog_does_not_invent_preinstallation_or_holiday_interruptions(self):
        self.stock(); self.calendar()
        noon = self.now.replace(hour=4, minute=0, second=0)
        historical = check_sampling(self.session, self.store, noon, self.etf)
        self.assertEqual(historical['missed'], 0)
        self.assertEqual(historical['rounds'][0]['status'], 'unverified')
        self.etf.cached_trade_dates.return_value = ([], noon)
        holiday = check_sampling(self.session, self.store, noon + timedelta(days=1), self.etf)
        self.assertEqual(holiday['state'], 'holiday')
        self.assertFalse(self.session.exec(select(ShortTermEvent)).all())

    def alerts(self,same=True):
        record={'run_id':'one','started_at':self.now.isoformat(),'status':'error','errors':['real quota fixture 10/hour']}
        jobs=[{'key':'short-term','name':'fixture','status':'error','message':'generic sampling','record':record}]
        another=copy.deepcopy(record)
        if not same:another.update(run_id='two')
        maintenance=[{'action':'short_term','name':'fixture','status':'error','message':'generic sampling','record':another}]
        with patch('app.services.system_service.job_statuses',return_value=jobs),patch('app.services.system_service.maintenance_statuses',return_value=maintenance):
            result=self.service.get_status(self.session)
        return [item for item in result['alerts'] if item['key'].startswith(('job-short','maintenance-short'))]

    def test_same_run_alert_merged_and_actual_failure_used(self):
        alerts=self.alerts();self.assertEqual(len(alerts),1);self.assertIn('real quota',alerts[0]['detail'])

    def test_different_run_failures_not_hidden_as_duplicates(self):
        self.assertEqual(len(self.alerts(False)),2)

    def test_backup_restore_matches_snapshot_without_touching_live_data(self):
        source=self.database();directory=self.root/'backups'
        manifest=backups.backup_database('sqlite:///'+str(source),directory,self.store)
        with closing(sqlite3.connect(source)) as db, db:db.execute('INSERT INTO original VALUES (2,?)',('later data',))
        live_hash=backups.sha256(source)
        proof=backups.verify_restore(directory,self.store)
        self.assertEqual(proof['row_count'],1);self.assertEqual(proof['table_count'],1)
        self.assertEqual(backups.sha256(source),live_hash)
        self.assertTrue((directory/manifest['filename']).exists())
        self.assertFalse(list(directory.glob('.restore-check-*')))
        self.assertEqual(self.store.read('backup-restore-attempt')['status'],'ok')

    def test_same_size_tampering_detected_and_last_success_proof_preserved(self):
        source=self.database();directory=self.root/'backups'
        manifest=backups.backup_database('sqlite:///'+str(source),directory,self.store)
        proof=backups.verify_restore(directory,self.store);path=directory/manifest['filename']
        content=bytearray(path.read_bytes());content[150]^=1;path.write_bytes(content)
        with self.assertRaises(RuntimeError):backups.verify_restore(directory,self.store)
        self.assertEqual(self.store.read('backup-restore'),proof)
        self.assertEqual(self.store.read('backup-restore-attempt')['status'],'error')

    def test_automatic_daily_idempotency_and_manual_file_retention(self):
        source=self.database();directory=self.root/'backups'
        manual=backups.backup_database('sqlite:///'+str(source),directory,self.store)
        first=backups.automatic_backup('sqlite:///'+str(source),directory,self.store,self.now)
        second=backups.automatic_backup('sqlite:///'+str(source),directory,self.store,self.now)
        self.assertTrue(first['created']);self.assertFalse(second['created'])
        self.assertTrue((directory/manual['filename']).exists())
        self.assertEqual(first['manifest']['filename'],second['manifest']['filename'])
        with patch('app.services.system_service.settings.backup_dir',str(directory)):
            self.assertEqual(self.service._backup_info()['status'],'ok')

    def test_low_disk_preserves_every_existing_backup(self):
        source=self.database();directory=self.root/'backups';directory.mkdir()
        manual=directory/'manual.sqlite3';manual.write_bytes(b'keep')
        with patch('app.services.backup_service.shutil.disk_usage',return_value=Mock(free=0)):
            with self.assertRaises(RuntimeError):backups.automatic_backup('sqlite:///'+str(source),directory,self.store,self.now)
        self.assertEqual(manual.read_bytes(),b'keep');self.assertFalse(list(directory.glob('automatic/*')))

    def test_retention_only_prunes_registered_automatic_files_and_pins_restore(self):
        root=self.root/'backups';automatic=root/'automatic';automatic.mkdir(parents=True)
        records=[]
        for offset in range(45):
            now=self.now-timedelta(days=offset)
            name=f'auto-stocks-{now.strftime("%Y%m%d-%H%M%S")}-{offset:06x}.sqlite3'
            (automatic/name).write_bytes(b'own')
            records.append({'filename':name,'subdirectory':'automatic','created_at':now.isoformat(),'size_bytes':3,'check':'ok','sha256':backups.sha256(automatic/name)})
        manual=root/'stocks-manual.sqlite3';manual.write_bytes(b'manual')
        unregistered=automatic/'auto-stocks-20000101-000000-abcdef.sqlite3';unregistered.write_bytes(b'unknown')
        pinned=records[-1]['filename'];self.store.write('backup-restore',{'filename':pinned,'subdirectory':'automatic','check':'ok'})
        remaining,removed,unknown=backups._prune(records,root,self.store)
        self.assertGreater(removed,0);self.assertEqual(unknown,0);self.assertLessEqual(len(remaining),12)
        self.assertTrue((automatic/pinned).exists());self.assertTrue(manual.exists());self.assertTrue(unregistered.exists())
        self.assertTrue(all((automatic/row['filename']).exists() for row in records[:7]))

    def test_symlinked_automatic_directory_rejected(self):
        source=self.database();directory=self.root/'backups';directory.mkdir();outside=self.root/'outside';outside.mkdir()
        try:(directory/'automatic').symlink_to(outside,target_is_directory=True)
        except OSError:self.skipTest('symlink unavailable')
        with self.assertRaises(RuntimeError):backups.automatic_backup('sqlite:///'+str(source),directory,self.store,self.now)
        self.assertFalse(list(outside.iterdir()))

    def test_backup_cron_preserves_other_plans_and_is_repeatable(self):
        old='CRON_TZ=Asia/Shanghai\n0 16 * * 1-5 existing\n'
        revised=updated_crontab(old,'/project/backend','/venv/python')
        self.assertIn('existing',revised);self.assertIn('15 2 * * *',revised);self.assertIn('15 3 * * 0',revised)
        self.assertEqual(updated_crontab(revised,'/project/backend','/venv/python'),revised)


if __name__=='__main__':unittest.main()
