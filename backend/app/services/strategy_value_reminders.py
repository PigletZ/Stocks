"""Save one notification per value repair phase for watchlist and holdings."""
from sqlmodel import select

from ..models import WatchlistItem
from .holding_scope import cutoff_for, positions
from .short_term import candidate, current_events, persist


PHASES = {
    'started': ('估值修复首次触发', 1),
    'confirmed': ('估值修复确认', 2),
    'fundamentals': ('修复跟踪中财务依据转弱', 2),
}
FINANCIAL_EVIDENCE = {'profit': '扣非盈利转弱', 'cash': '经营现金流覆盖未达标',
                      'debt': '负债或权益未达到财务要求', 'earnings_quality': '盈利质量未达标'}


def save_value_reminders(session, day, repair, now):
    cutoff = cutoff_for(day, now)
    watched = set(session.exec(select(WatchlistItem.stock_code).where(WatchlistItem.created_at < cutoff)).all())
    held = positions(session, day, now)['positions']
    scope = watched | held.keys()
    if not scope:
        return 0
    existing = {row.event_key for row in current_events(session, day, 'value')}
    signal_day = str(day)
    events = []
    rows = [*repair['items'], *(row for row in repair.get('closed', []) if row['ended_on'] == signal_day)]
    for row in rows:
        if row['code'] not in scope or not row['first_signal']:
            continue
        if row.get('risk') == 'fundamentals' and row.get('risk_on') == signal_day:
            phase = 'fundamentals'
        elif row['confirmed_on'] == signal_day and row.get('notify_eligible', True):
            phase = 'confirmed'
        elif row['first_signal'] == signal_day and row.get('notify_eligible', True):
            phase = 'started'
        else:
            continue
        title, level = PHASES[phase]
        data = row['evidence'] or {}
        excess = data.get('relative_return')
        threshold = repair.get('min_relative_return', .015)
        rule = '从收盘数据核对折价变化、可比同行表现和最新已披露财务。'
        if phase == 'fundamentals':
            evidence = FINANCIAL_EVIDENCE.get(row.get('financial_failure'), '正常化盈利基准下降')
            rule = f'已触发修复的股票出现财务变化。{evidence}。'
        event = candidate(day, 'value', 'value_repair_' + phase, row['code'], f"{row['name']} · {title}", level,
                          f'{excess * 100:.2f}' if excess is not None else '', f'{threshold * 100:.2f}',
                          rule, now.isoformat(), unit=' 个百分点', name=row['name'])
        if event['key'] in existing:
            continue
        event['snapshot'].update(repair_cycle=row['first_signal'], repair=row,
                                 scope_note='快照生成时的自选或持仓范围。')
        events.append(event)
    return persist(session, events, now, commit=False)
