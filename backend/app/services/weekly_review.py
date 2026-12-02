"""按实际记录时间汇总每周个人复盘；仅查询本地资料，不生成 AI 判断。"""
from collections import Counter
from datetime import datetime,time,timedelta
from sqlalchemy import func
from sqlmodel import select
from ..models import ShortTermEvent,SignalFeedback,ReviewAudit,ReviewAuditFeedback,MarketDailyStat
from .holding_scope import utc,SH
from .runtime_state import utc_now
from .revision_reminders import known_observations,cutoff_for
from .review_records import PENDING
from .notifications import NotificationService
from .etf_service import EtfService
from .outcome_review import LABELS


def excerpt(value):return value if len(value)<=300 else value[:300]+'…（摘录）'

def observation_view(row,verified,as_of):
    verification=verified.get(row.id)
    return {'id':row.id,'code':row.stock_code,'date':str(row.observation_date),'deadline':str(row.deadline),
        'reason':excerpt(row.reason),'criterion':excerpt(row.criterion),'recorded_at':utc(row.created_at).isoformat(),
        'late':utc(row.created_at).astimezone(SH).date()>row.observation_date,
        'verdict':verification.verdict if verification else '待验证',
        'explanation':excerpt(verification.explanation) if verification else '',
        'verified_on':str(verification.review_date) if verification else None,
        'verified_at':utc(verification.updated_at).isoformat() if verification else None,
        'link':{'path':'/review','query':{'date':str(as_of),'observation':str(row.id)}}}


class WeeklyReview:
    def __init__(self,now=None,calendar=None,notifications=None):
        self.now=utc(now or utc_now());self.calendar=calendar or EtfService().cached_trade_dates
        self.notifications=notifications or NotificationService(self.now,calendar=self.calendar)

    def get(self,session,week=None):
        today=self.now.astimezone(SH).date();week=week or today
        start=week-timedelta(days=week.weekday());end=start+timedelta(days=6)
        if start>today:raise ValueError('不能生成未来周报')
        as_of=min(end,today);cutoff=cutoff_for(as_of,self.now)
        first=datetime.combine(start,time.min)-timedelta(hours=8)
        observations,verified=known_observations(session,as_of,cutoff)
        new=[r for r in observations if r.created_at>=first]
        updates=[r for r in observations if r.id in verified and verified[r.id].updated_at>=first]
        pending=[r for r in observations if r.id not in verified or verified[r.id].verdict in PENDING]
        pending.sort(key=lambda r:(r.deadline,r.id))
        next_start=start+timedelta(days=7);next_end=next_start+timedelta(days=6)
        tasks={'overdue':[r for r in pending if r.deadline<=as_of],
            'remaining':[r for r in pending if as_of<r.deadline<=end],
            'next_week':[r for r in pending if next_start<=r.deadline<=next_end]}
        first_ids=select(func.min(ShortTermEvent.id)).where(ShortTermEvent.active.is_(True),ShortTermEvent.notify.is_(True),
            ShortTermEvent.business_date<=as_of,ShortTermEvent.detected_at<cutoff).group_by(ShortTermEvent.event_key,ShortTermEvent.cycle)
        events=session.exec(select(ShortTermEvent.id,ShortTermEvent.kind,ShortTermEvent.business_date,ShortTermEvent.detected_at)
            .where(ShortTermEvent.id.in_(first_ids),ShortTermEvent.detected_at>=first)).all()
        ranked=select(SignalFeedback.id.label('rid'),func.row_number().over(partition_by=(ShortTermEvent.event_key,ShortTermEvent.cycle),
            order_by=(SignalFeedback.effective_date.desc(),SignalFeedback.id.desc())).label('n')).join(ShortTermEvent,ShortTermEvent.id==SignalFeedback.event_id).where(
            SignalFeedback.effective_date<=as_of,SignalFeedback.created_at<cutoff,ShortTermEvent.business_date<=as_of,ShortTermEvent.detected_at<cutoff).subquery()
        feedback=session.exec(select(SignalFeedback,ShortTermEvent.kind).join(ranked,SignalFeedback.id==ranked.c.rid)
            .join(ShortTermEvent,ShortTermEvent.id==SignalFeedback.event_id).where(ranked.c.n==1,SignalFeedback.created_at>=first)).all()
        ai_ranked=select(ReviewAuditFeedback.id.label('rid'),func.row_number().over(partition_by=(ReviewAuditFeedback.audit_id,ReviewAuditFeedback.section,ReviewAuditFeedback.item_index),
            order_by=(ReviewAuditFeedback.effective_date.desc(),ReviewAuditFeedback.id.desc())).label('n')).join(ReviewAudit,ReviewAudit.id==ReviewAuditFeedback.audit_id).where(
            ReviewAuditFeedback.effective_date<=as_of,ReviewAuditFeedback.created_at<cutoff,ReviewAudit.review_date<=as_of,ReviewAudit.created_at<cutoff).subquery()
        ai=session.exec(select(ReviewAuditFeedback).join(ai_ranked,ReviewAuditFeedback.id==ai_ranked.c.rid)
            .where(ai_ranked.c.n==1,ReviewAuditFeedback.created_at>=first)).all()
        signal_counts=Counter(r.rating for r,kind in feedback);ai_counts=Counter(r.rating for r in ai)
        verdicts=Counter(verified[r.id].verdict for r in updates)
        # 处理状态并非所有历史版本均可还原，历史周明确保留未知，避免伪造周末待办数量。
        inbox=self.notifications.get(session,as_of,days=30,grouped=True,focus='all',page_size=1) if as_of==today else None
        calendar=self.calendar(start,as_of)
        closed=as_of if as_of<today or self.now.astimezone(SH).hour>=15 else as_of-timedelta(days=1)
        expected=[d for d in calendar[0] if start<=d<=closed] if calendar else []
        available=set(session.exec(select(MarketDailyStat.stat_date).where(MarketDailyStat.stat_date>=start,MarketDailyStat.stat_date<=closed)).all())
        issues=[]
        repeated=Counter(kind for row,kind in feedback if row.rating in ('noise','incorrect'))
        for kind,count in sorted(repeated.items()):
            if count>=2:issues.append(f'{LABELS.get(kind,kind)}有 {count} 个触发轮次被你标注为干扰或疑似误报，建议核对条件与适用场景。')
        if ai_counts['misunderstood']>=2:issues.append(f'有 {ai_counts["misunderstood"]} 项 AI 意见被标注理解有误，请检查对应纠正依据；这不是客观准确率。')
        if ai_counts['insufficient']>=2:issues.append(f'有 {ai_counts["insufficient"]} 项 AI 意见被标注证据不足，可检查是否缺少验证资料。')
        if tasks['overdue']:issues.append(f'{len(tasks["overdue"])} 条关注已到期限仍待验证，先补结论或明确继续观察的原因。')
        if not issues:issues=['当前留存反馈不足以归纳反复问题，不自动给判断或模型打分。']
        return {'week_start':str(start),'week_end':str(end),'as_of':str(as_of),'partial':as_of<end,'can_finalize':end<today,
            'generated_at':self.now.isoformat(),'next_week_start':str(next_start),'next_week_end':str(next_end),
            'summary':{'new_observations':len(new),'late_observations':sum(utc(r.created_at).astimezone(SH).date()>r.observation_date for r in new),
                'verification_updates':len(updates),'completed_updates':sum(verified[r.id].verdict not in PENDING for r in updates),'verdicts':dict(verdicts),
                'trigger_cycles':len(events),'late_trigger_cycles':sum(utc(r.detected_at).astimezone(SH).date()>r.business_date for r in events),
                'signal_feedback':{key:signal_counts[key] for key in ('useful','noise','incorrect','clear')},
                'ai_feedback':{key:ai_counts[key] for key in ('helpful','misunderstood','insufficient')},
                'unread_items':inbox['counts']['groups_unread'] if inbox else None,'unread_records':inbox['counts']['unread'] if inbox else None,'unread_sources':inbox['counts']['sources'] if inbox else None,
                'overdue':len(tasks['overdue']),'remaining':len(tasks['remaining']),'next_week':len(tasks['next_week'])},
            'coverage':{'calendar_known':bool(calendar),'closed_trade_days':len(expected) if calendar else None,
                'market_days':len(set(expected)&available) if calendar else None,'closed_through':str(closed)},
            'new_observations':[observation_view(r,verified,as_of) for r in sorted(new,key=lambda r:(r.created_at,r.id),reverse=True)],
            'verification_updates':[observation_view(r,verified,as_of) for r in sorted(updates,key=lambda r:verified[r.id].updated_at,reverse=True)],
            'tasks':{key:[observation_view(r,verified,as_of) for r in rows] for key,rows in tasks.items()},'review_points':issues,
            'signal_feedback':[{'rating':r.rating,'comment':excerpt(r.comment),'kind':kind,'date':str(r.effective_date),'created_at':utc(r.created_at).isoformat()} for r,kind in feedback],
            'ai_feedback':[{'rating':r.rating,'comment':excerpt(r.comment),'date':str(r.effective_date),'created_at':utc(r.created_at).isoformat()} for r in ai],
            'method':['按北京时间周一至周日汇总实际录入或更新，当前周仅统计截至今日的部分。关注所属日、实际录入时间及补录分开。',
                '人工验证按同一关注截至查看日可确认的最后一次记录计一次；升级起保留修改版本。反馈按触发轮次或 AI 意见项的最后标注计数，撤回单列。',
                '未处理事项取截至查看日近30个自然日行情和修订事项，加全部复盘待办；待验证关注不受周窗口截断。',
                '历史周无法完整重建当时提醒的处理版本，未处理提醒数量显示未知；人工验证升级前已被覆盖的旧版本仍无法还原。',
                '历史周不采用结束日之后保存的反馈和验证。行情缓存可能事后订正，本报表不是历史点时回放或策略回测。',
                '价格涨跌不代替人工判断，不计算交易收益或模型正确率。所有条目均为本地统计，未自动调用 AI。原文超过300字时标明摘录。']}


from .weekly_exports import markdown,csv_export
