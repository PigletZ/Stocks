import json
import os
import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

from sqlmodel import SQLModel, Session, create_engine, select

with patch.dict(os.environ, {
    'AUTH_USERNAME': 'fixture', 'AUTH_PASSWORD': 'fixture-only', 'AUTH_SECRET': 'fixture-signing-key-' * 3,
}):
    from app.models import (DataRevision, ShortTermEvent, Stock, StrategyValueAdvice, StrategyValueRevisionCheck,
                            StrategyValueSnapshot, WatchlistItem)
    from app.services import strategy_value, strategy_value_validation
    from app.services.strategy_execution import next_open
    from app.services.strategy_value_advice import advice_context, advice_key, advice_response
    from app.services.strategy_value_reminders import save_value_reminders
    from app.services.strategy_value_versions import append_snapshot, compare_versions, snapshot_record, version_options


class StrategyFollowupTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine('sqlite://')
        SQLModel.metadata.create_all(engine)
        self.session = Session(engine)
        self.addCleanup(engine.dispose)
        self.addCleanup(self.session.close)
        self.day = date(2026, 12, 4)

    def test_next_open_includes_cost_and_refuses_to_assume_locked_fills(self):
        quote = (11, 1000, 2)
        expected_end = Decimal('23.1')
        status, score = next_open((11, 11.5, 10.8, 11, 100), quote, Decimal('20'),
                                  expected_end, Decimal('100'), Decimal('101'))
        self.assertEqual(status, 'simulated')
        self.assertAlmostEqual(score, 3.75)
        self.assertEqual(next_open((11, 11, 11, 11, 100), quote, Decimal('20'),
                                   expected_end, Decimal('100'), Decimal('101')), ('locked', None))
        self.assertEqual(next_open((11, 11.5, 10.8, 11, 100), (10, 1000, 2), Decimal('20'),
                                   expected_end, Decimal('100'), Decimal('101')), ('unavailable', None))

    def test_historical_recovery_only_fills_gaps_and_keeps_current_archive(self):
        days = [self.day - timedelta(days=offset) for offset in (3, 2, 1, 0)]
        payload = '{"status":"already saved"}'
        self.session.add(StrategyValueSnapshot(trade_date=days[0], payload_json='{}'))
        self.session.add(StrategyValueSnapshot(trade_date=days[-1], payload_json=payload))
        self.session.commit()
        selection = dict(status='ready', date=str(self.day), latest_closed=str(self.day))
        with patch.object(strategy_value, '_selection', return_value=(selection, days)), \
                patch.object(strategy_value, 'save_snapshot') as save:
            result = strategy_value.generate_value_snapshot.__wrapped__(self.session, catch_up=True)
        self.assertEqual(result, json.loads(payload))
        self.assertEqual([call.args[1][-1] for call in save.call_args_list], days[1:3])
        self.assertTrue(all(call.kwargs['recovered'] for call in save.call_args_list))
        self.assertEqual(self.session.get(StrategyValueSnapshot, self.day).payload_json, payload)

    def test_scheduled_recheck_only_consumes_relevant_sources_and_retries_failures(self):
        service = strategy_value
        day = self.day
        sessions = [day - timedelta(days=offset) for offset in (3, 2, 1, 0)]
        now = datetime(2026, 12, 4, 14, tzinfo=timezone.utc)
        period = date(2026, 9, 30)
        selection = {'status': 'ready', 'date': str(day), 'latest_closed': str(day)}
        self.session.add(Stock(code='600001', name='制造样本', exchange='SH', industry='机械', list_date=date(2020, 1, 1)))
        self.session.commit()

        def audit(source, business_day, before, after):
            row = DataRevision(source=source, subject='600001', business_date=business_day,
                               before_json=json.dumps(before), after_json=json.dumps(after),
                               captured_at=(now + timedelta(minutes=1)).replace(tzinfo=None))
            self.session.add(row)
            self.session.commit()
            return row.id

        repair = {'ready': True, 'items': [], 'closed': []}
        rank = ([], {}, {'600001': ['机械', 100, 10]}, {}, {}, {})
        with patch.object(service, '_selection', return_value=(selection, sessions)), \
                patch.object(service, 'utc_now', return_value=now), \
                patch.object(service, 'value_quotes', return_value=({'600001': {}}, 1, 1)), \
                patch.object(service, 'fundamentals', return_value=(period, {}, {}, {}, ['600001'])), \
                patch.object(service, 'pull_adjusted_profits', return_value={}) as pull, \
                patch.object(service, 'rank_value', return_value=rank) as calculate, \
                patch.object(service, 'build_repair', return_value=repair):
            run = service.generate_value_snapshot.__wrapped__
            run(self.session, catch_up=True)
            original = snapshot_record(self.session, day, 1).payload_json
            self.assertEqual(self.session.get(StrategyValueRevisionCheck, day).revision_id, 0)

            audit('stock_quotes', day, {'change_pct': 1.1}, {'change_pct': 1.2})
            future = {'cached_f_ann_date': '2026-12-05', 'report_type': '1', 'n_cashflow_act': 5}
            ignored = audit('financial_cashflow', period, future, {**future, 'n_cashflow_act': 6})
            run(self.session, catch_up=True)
            self.assertEqual(pull.call_count, 1)
            self.assertEqual(self.session.get(StrategyValueRevisionCheck, day).revision_id, ignored)

            relevant = audit('stock_quotes', day, {'total_mv': 1000}, {'total_mv': 1200})
            calculate.side_effect = ValueError('fixture reporting delay')
            run(self.session, catch_up=True)
            self.assertEqual(self.session.get(StrategyValueRevisionCheck, day).revision_id, ignored)
            self.assertEqual(snapshot_record(self.session, day).version, 1)

            calculate.side_effect = None
            calculate.return_value = ([], {}, {'600001': ['机械', 100, 12]}, {}, {}, {})
            revised = run(self.session, catch_up=True)
            self.assertEqual(revised['valuation_basis']['600001'][2], 12)
            self.assertEqual(snapshot_record(self.session, day).version, 2)
            self.assertEqual(snapshot_record(self.session, day, 1).payload_json, original)
            self.assertEqual(self.session.get(StrategyValueRevisionCheck, day).revision_id, relevant)
            run(self.session, catch_up=True)
            self.assertEqual(pull.call_count, 3)

            prior = {'cached_f_ann_date': '2026-10-20', 'report_type': '1', 'n_cashflow_act': 5}
            checked = audit('financial_cashflow', period, prior, {**prior, 'cached_f_ann_date': '2026-12-05'})
            run(self.session, catch_up=True)
            self.assertEqual(pull.call_count, 4)
            self.assertEqual(snapshot_record(self.session, day).version, 2)
            self.assertEqual(self.session.get(StrategyValueRevisionCheck, day).revision_id, checked)

    def test_value_reminders_are_scoped_and_idempotent(self):
        now = datetime(2026, 12, 4, 14, tzinfo=timezone.utc)
        self.session.add(WatchlistItem(stock_code='600001', created_at=now.replace(tzinfo=None) - timedelta(hours=1)))
        self.session.commit()
        base = {'code': '600001', 'name': '自选样本', 'first_signal': str(self.day), 'confirmed_on': None,
                'risk': None, 'evidence': {'relative_return': .025}, 'notify_eligible': True}
        repair = {'items': [base, {**base, 'code': '600002'}]}
        self.assertEqual(save_value_reminders(self.session, self.day, repair, now), 1)
        self.session.commit()
        self.assertEqual(save_value_reminders(self.session, self.day, repair, now), 0)
        record = self.session.exec(select(ShortTermEvent)).one()
        self.assertEqual((record.mode, record.subject, record.kind), ('value', '600001', 'value_repair_started'))

    def test_policy_uses_both_horizons_and_non_overlapping_windows(self):
        sessions = [self.day + timedelta(days=i) for i in range(140)]
        events = []
        for pos in [*range(8), *range(69, 74)]:
            for horizon in (20, 60):
                for i in range(5):
                    events.append({'day': sessions[pos], 'state': 'ready', 'horizon': horizon,
                                   'threshold': .025 if i < 3 else .017, 'excess': .04 if i < 3 else -.01})
        module = strategy_value_validation
        self.assertIsNotNone(module.evaluate_policy(events, sessions, .015, .02))
        self.assertIsNone(module.evaluate_policy(events, sessions, .015, .02, after=sessions[69]))
        short = [row for row in events if row['horizon'] == 20]
        self.assertIsNone(module.evaluate_policy(short, sessions, .015, .02))

    def test_revisions_preserve_the_first_snapshot_and_compare_archived_evidence(self):
        first = {'date': str(self.day), 'report_period': '2026-09-30', 'items': [
            {'code': '600001', 'normalized_pe': 10}, {'code': '600002', 'normalized_pe': 11},
        ]}
        second = {**first, 'items': [
            {'code': '600003', 'normalized_pe': 9}, {'code': '600001', 'normalized_pe': 12},
        ]}
        timestamp = datetime(2026, 12, 4, 13, 30, tzinfo=timezone.utc)
        original, added = append_snapshot(self.session, self.day, first, timestamp)
        self.assertTrue(added)
        self.session.commit()
        original_payload = original.payload_json
        revision, added = append_snapshot(self.session, self.day, second, timestamp + timedelta(minutes=40))
        self.assertTrue(added)
        self.session.commit()
        self.assertEqual(revision.version, 2)
        self.assertEqual(snapshot_record(self.session, self.day).version, 2)
        self.assertEqual(snapshot_record(self.session, self.day, 1).payload_json, original_payload)
        self.assertFalse(append_snapshot(self.session, self.day, second, timestamp)[1])
        self.assertEqual([row['version'] for row in version_options(self.session, self.day)], [2, 1])
        diff = compare_versions(self.session, self.day, 1, 2, '600001')
        self.assertEqual((diff['entered'], diff['left'], diff['rank_changed']), (1, 1, 1))
        self.assertEqual((diff['company']['before']['rank'], diff['company']['after']['rank']), (1, 2))
        self.assertEqual([(item['before'], item['after']) for item in diff['company']['fields']], [(10, 12)])
        self.assertIsNone(compare_versions(self.session, self.day, 1, 3))

    def test_study_and_advice_match_evidence_and_study_ignores_next_day_opinion(self):
        first = {'date': str(self.day), 'report_period': '2026-09-30', 'items': [
            {'code': '600001', 'industry': '食品', 'normalized_pe': 10},
            {'code': '600002', 'industry': '食品', 'normalized_pe': 11},
        ]}
        second = {**first, 'items': [{**first['items'][0], 'normalized_pe': 12}, first['items'][1]]}
        append_snapshot(self.session, self.day, first, datetime(2026, 12, 4, 13, 30))
        self.session.commit()
        append_snapshot(self.session, self.day, second, datetime(2026, 12, 4, 14))
        for snapshot, code, hour, verdict in [(second, '600001', 14, 'caution'), (first, '600001', 15, 'support'),
                                                (first, '600002', 16, 'caution')]:
            self.session.add(StrategyValueAdvice(
                context_hash=advice_key('sample-pro', advice_context(snapshot, code), prompt=1),
                trade_date=self.day, stock_code=code, model='sample-pro',
                created_at=datetime(2026, 12, 4, hour), result_json=json.dumps({'verdict': verdict}),
            ))
        self.session.commit()
        pairs = {(self.day, '600001'), (self.day, '600002')}
        self.assertEqual(strategy_value_validation.study_verdicts(self.session, pairs),
                         {(self.day, '600001'): ('support', 'sample-pro')})
        with patch('app.services.strategy_value_advice.resolve_model', return_value='upgraded-pro'), \
                patch('app.services.strategy_value_advice.ai_status', return_value={'configured': True, 'model': 'upgraded-pro'}), \
                patch('app.services.strategy_value_advice.request_evidence_review', return_value={'verdict': 'uncertain'}):
            original = advice_response(self.session, self.day, '600001', version=1)
            revised = advice_response(self.session, self.day, '600001')
            generated = advice_response(self.session, self.day, '600001', version=2, generate=True)
            self.assertEqual((original['version'], original['model'], original['result']), (1, 'sample-pro', {'verdict': 'support'}))
            self.assertEqual((revised['version'], revised['result']), (2, {'verdict': 'caution'}))
            self.assertEqual((generated['version'], generated['model'], generated['result']), (2, 'upgraded-pro', {'verdict': 'uncertain'}))
