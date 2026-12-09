"""Forward evaluation of valuation repair reminders and dated Kimi opinions."""
import hashlib
import json
from collections import defaultdict
from datetime import date, timedelta
from statistics import mean

from sqlmodel import select

from ..models import StrategyValueAdvice, StrategyValueSnapshot, ValueRepairPolicy
from .holding_scope import SH, utc
from .job_monitor import record_progress, tracked_job
from .review_ai import AuditUnavailable, AuditBusy
from .runtime_state import utc_now
from .strategy_rules import next_session
from .strategy_value_advice import advice_context, advice_response, matching_advice, snapshot_for
from .strategy_value_repair import HORIZONS, MIN_EXCESS, collect_outcomes


THRESHOLDS = (MIN_EXCESS, .02, .025, .03)
TRAIN_DAYS = 8
VALIDATION_DAYS = 5
DAILY_STUDY_LIMIT = 2


def active_threshold(session, day):
    value = session.exec(select(ValueRepairPolicy.min_relative_return).where(ValueRepairPolicy.effective_on <= day)
                         .order_by(ValueRepairPolicy.effective_on.desc()).limit(1)).first()
    return value if value is not None else MIN_EXCESS


def study_plan(day, repair):
    codes = [row['code'] for row in repair['items'] if row['first_signal'] == str(day) and row['notify_eligible']]
    return sorted(codes, key=lambda code: hashlib.sha256(f'{day}|{code}'.encode()).digest())[:DAILY_STUDY_LIMIT]


def study_verdicts(session, pairs):
    if not pairs:
        return {}
    first, last = min(day for day, _ in pairs), max(day for day, _ in pairs)
    rows = session.exec(select(StrategyValueAdvice, StrategyValueSnapshot.payload_json).join(
        StrategyValueSnapshot, StrategyValueSnapshot.trade_date == StrategyValueAdvice.trade_date
    ).where(
        StrategyValueAdvice.trade_date >= first, StrategyValueAdvice.trade_date <= last,
        StrategyValueAdvice.created_at >= StrategyValueSnapshot.generated_at,
    ).order_by(StrategyValueAdvice.created_at, StrategyValueAdvice.context_hash))
    results, contexts = {}, {}
    for row, payload in rows:
        key = row.trade_date, row.stock_code
        if key in pairs and key not in results and utc(row.created_at).astimezone(SH).date() == row.trade_date:
            if key not in contexts:
                contexts[key] = advice_context(json.loads(payload), row.stock_code)
            context = contexts[key]
            opinion = matching_advice(row, context) if context else None
            if opinion:
                results[key] = (opinion['verdict'], row.model)
    return results


@tracked_job('strategy-value-study')
def review_study(session, day):
    snapshot = snapshot_for(session, day, version=1)
    if snapshot is None or snapshot.get('recovered') or day != utc_now().astimezone(SH).date():
        return
    selected = {(day, code) for code in snapshot.get('repair', {}).get('study_codes', [])}
    for _, code in sorted(selected - study_verdicts(session, selected).keys()):
        try:
            result = advice_response(session, day, code, version=1, generate=True)
            if result and result['result']:
                record_progress(succeeded=1, unit='样本')
        except (AuditUnavailable, AuditBusy) as error:
            session.rollback()
            record_progress(deferred=1, message=str(error), unit='样本')
            break


def compare_window(rows, days, old, new):
    previous, candidate = defaultdict(list), defaultdict(list)
    for row in rows:
        if row['day'] in days:
            previous[row['day']].append(row)
            if row['threshold'] >= new:
                candidate[row['day']].append(row)
    differences, size, stronger = {}, {}, {}
    for horizon in HORIZONS:
        daily, old_count, new_count = [], 0, 0
        for day in sorted(days):
            pool, selected = [
                [row for row in group.get(day, []) if row['horizon'] == horizon]
                for group in (previous, candidate)
            ]
            a, b = ([row['excess'] for row in group if row['state'] == 'ready'] for group in (pool, selected))
            if not a or not b or len(a) < len(pool) * .85 or len(b) < len(selected) * .85:
                return None
            daily.append(mean(b) - mean(a))
            old_count += len(a)
            new_count += len(b)
        if new_count < 15 or new_count < old_count * .5:
            return None
        differences[horizon] = mean(daily)
        strength = sum(result > 0 for result in daily)
        stronger[horizon] = strength
        size[horizon] = {'baseline': old_count, 'candidate': new_count}
        if differences[horizon] < .005 or strength <= len(days) // 2:
            return None
    return {'days': [str(day) for day in sorted(days)], 'improvement': differences,
            'better_days': stronger, 'samples': size, 'prior_threshold': old, 'candidate_threshold': new}


def evaluate_policy(rows, sessions, current, newer, after=None):
    positions = {day: i for i, day in enumerate(sessions)}
    rows = [row for row in rows if row['threshold'] is not None and row['threshold'] >= current]
    mature = sorted({row['day'] for row in rows if row['day'] in positions and positions[row['day']] + max(HORIZONS) < len(sessions)})
    if len(mature) < TRAIN_DAYS + VALIDATION_DAYS:
        return None
    validation = mature[-VALIDATION_DAYS:]
    if after and validation[0] <= after:
        return None
    train = [day for day in mature if positions[day] + max(HORIZONS) < positions[validation[0]]][-TRAIN_DAYS:]
    if len(train) < TRAIN_DAYS:
        return None
    training = compare_window(rows, set(train), current, newer)
    verified = compare_window(rows, set(validation), current, newer) if training else None
    return {'training': training, 'validation': verified} if verified else None


@tracked_job('strategy-value-calibration')
def calibrate_repair(session, day):
    latest = session.exec(select(ValueRepairPolicy).order_by(ValueRepairPolicy.effective_on.desc()).limit(1)).first()
    current = latest.min_relative_return if latest else MIN_EXCESS
    newer = next((threshold for threshold in THRESHOLDS if threshold > current), None)
    if newer is None or latest and latest.effective_on > day:
        return
    rows, sessions = collect_outcomes(session, day, calibration=True)
    evidence = evaluate_policy(rows, sessions, current, newer, after=latest.validated_through if latest else None)
    if not evidence:
        record_progress(skipped=1, confirmed_skip=True, message='尚无足够独立到期样本支持修复提醒阈值调整')
        return
    effective = next_session(day)
    if not effective:
        return
    validated_through = date.fromisoformat(evidence['validation']['days'][-1])
    session.add(ValueRepairPolicy(effective_on=effective, min_relative_return=newer,
                                  validated_through=validated_through,
                                  evaluation_json=json.dumps(evidence, ensure_ascii=False)))
    session.commit()
    record_progress(succeeded=1, message=f'{effective} 起修复提醒阈值调整为 {newer * 100:.1f} 个百分点')


def policy_status(session, day):
    policy = session.exec(select(ValueRepairPolicy).where(ValueRepairPolicy.effective_on <= day)
                          .order_by(ValueRepairPolicy.effective_on.desc()).limit(1)).first()
    return {'threshold': policy.min_relative_return if policy else MIN_EXCESS,
            'effective_on': str(policy.effective_on) if policy else None,
            'validation_date': str(policy.validated_through) if policy else None}
