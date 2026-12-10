"""统一站内提醒视图，复用源提醒状态；读取不生成事件或调用外部服务。"""
from datetime import timedelta
from sqlalchemy import and_, func, or_
from sqlmodel import select
from ..models import ShortTermEvent, ShortTermEventState
from .holding_scope import positions, utc
from .review_assistant import ReviewAssistant
from .short_term import SH, event_view, monitoring_scope, preferences
from .runtime_state import utc_now
from .notification_groups import groups
from .signal_feedback import latest as latest_feedback
from .etf_service import EtfService

SOURCES = ('review', 'short_term', 'monitor', 'seat', 'etf', 'revision', 'value', 'strategy')


def event_rows(session, start, day, now):
    monitor = ShortTermEvent.mode == 'monitor'
    ids = select(func.max(ShortTermEvent.id)).where(or_(ShortTermEvent.business_date >= start, monitor),
        ShortTermEvent.business_date <= day, ShortTermEvent.detected_at <= now.replace(tzinfo=None))
    ids = ids.group_by(ShortTermEvent.event_key)
    rows = session.exec(select(ShortTermEvent).where(ShortTermEvent.id.in_(ids), ShortTermEvent.notify.is_(True),
        or_(ShortTermEvent.business_date >= start, and_(monitor, ShortTermEvent.active.is_(True))))).all()
    keys = list({row.event_key for row in rows});states = {}
    for offset in range(0, len(keys), 200):
        records = session.exec(select(ShortTermEventState).where(ShortTermEventState.event_key.in_(keys[offset:offset+200]),
            ShortTermEventState.effective_date <= day).order_by(ShortTermEventState.effective_date, ShortTermEventState.id)).all()
        states.update({(row.event_key, row.cycle): row for row in records})
    return [event_view(row, states.get((row.event_key, row.cycle)), now) for row in rows]


class NotificationService:
    def __init__(self, now=None, assistant=None, calendar=None):
        self.now = utc(now or utc_now())
        self.assistant = assistant or ReviewAssistant()
        self.calendar = calendar or EtfService().cached_trade_dates

    def get(self, session, day=None, days=30, source='all', state='unread', holdings_only=False, page=1, page_size=20, grouped=False, focus='all'):
        day = day or self.now.astimezone(SH).date()
        if day > self.now.astimezone(SH).date():raise ValueError('不能读取未来日期的提醒')
        start = day-timedelta(days=days-1)
        holdings = positions(session, day, self.now)
        held = holdings['positions'];items = []
        events = event_rows(session, start, day, self.now)
        feedback=latest_feedback(session,[row['id'] for row in events],day)
        for row in events:
            kind = row['mode'] if row['mode'] in ('value', 'strategy', 'monitor') else 'seat' if row['kind'].startswith('seat_flow_') else 'etf' if row['category']=='etf' else 'short_term'
            code = row['subject'] if row['category']=='stock' else None
            status = 'resolved' if not row['active'] else 'ignored' if row['ignored'] else 'unread' if row['unread'] else 'cooling' if row['cooling'] else 'read'
            query = {'tab':'short-term','mode':row['mode'],'date':row['date'],'event':str(row['id'])}
            link = {'path':'/','query':query}
            evidence = link
            if kind=='seat':evidence={'path':'/','query':{'tab':'dragon-tiger','date':row['date'],
                'seat_stock':row['subject'],'seat_batch':str(row['snapshot'].get('batch_id',''))}}
            elif kind=='etf':evidence={'path':'/etfs','query':{'view':'funds','date':row['date'],
                'fund_batch':str(row['snapshot'].get('batch_id',''))}}
            if kind == 'value':
                link = evidence = {'path': '/strategies', 'query': {'tab': 'value', 'value_date': row['date'],
                                                                    'value_code': code, 'value_version': '1'}}
            elif kind == 'strategy':
                link = evidence = {'path': '/strategies', 'query': {'date': row['date'], 'archive_status': '1'}}
            elif kind == 'monitor':
                link = evidence = {'path': '/', 'query': {'tab': 'short-term', 'mode': 'intraday'}}
            items.append({'key':'event:'+str(row['id']),'source':kind,'title':row['title'],
                'message':row['snapshot']['rule'],'priority':row['level'],'date':row['date'],
                'code':code,'name':row['snapshot'].get('name'),'unread':row['unread'],'state':status,
                'holding':held.get(code),'recorded_at':row['detected_at'],'link':link,'evidence_link':evidence,
                'event':row,'review':None,'feedback':feedback.get(row['id'])})
        review = self.assistant.dashboard(session, day, include_entries=False)
        for row in review['reminders']:
            link = {'path':'/review','query':{'date':str(day),'observation':str(row['observation_id'])}}
            items.append({'key':'review:'+row['key'],'source':'review','title':row['title'],'message':row['message'],
                'priority':{'warning':2,'attention':1,'info':0}[row['level']],'date':str(day),
                'code':row['code'],'name':row['name'],'unread':not row['hidden'],
                'state':('snoozed' if row['snooze_until'] else 'read') if row['hidden'] else 'unread',
                'holding':held.get(row['code']),'recorded_at':None,'link':link,'evidence_link':link,
                'event':None,'review':row,'feedback':None})
        from .revision_reminders import collect
        items.extend(collect(session,day,days,self.now,holdings))
        all_unread=sum(row['unread'] for row in items)
        recent=[];calendar_known=False
        if focus=='recent':
            calendar=self.calendar(day-timedelta(days=60),day)
            if calendar:
                recent=sorted(set(value for value in calendar[0] if value<=day))[-3:]
                calendar_known=len(recent)==3
            if calendar_known:items=[row for row in items if row['source'] in ('review','revision','strategy','monitor') or row['date'] in {str(value) for value in recent}]
        unread_groups=groups([row for row in items if row['unread']])
        counts = {'unread':sum(item['unread'] for item in items), 'total':len(items),
            'holdings_unread':sum(item['unread'] and bool(item['holding']) for item in items),
            'sources':{name:sum(item['unread'] and item['source']==name for item in items) for name in SOURCES},
            'groups_unread':len(unread_groups),'holdings_groups_unread':sum(bool(row['preview']['holding']) for row in unread_groups),
            'sources_groups':{name:sum(row['preview']['source']==name for row in unread_groups) for name in SOURCES}}
        visible = [item for item in items if (source=='all' or item['source']==source)
            and (state=='all' or (item['unread'] if state=='unread' else item['state'] in ('read','ignored','snoozed','resolved')))
            and (not holdings_only or item['holding'])]
        visible.sort(key=lambda item:(-item['priority'],not bool(item['holding']),not item['unread'],
            -int(item['date'].replace('-','')),item['key']))
        displayed=groups(visible) if grouped else visible
        total = len(displayed);pages = max(1,(total+page_size-1)//page_size);page=min(page,pages)
        config = preferences();scope = monitoring_scope(session,day,config,self.now)
        monitored = set(scope['codes'][:config.max_stocks]) if config.enabled else set()
        return {'date':str(day),'window_start':str(start),'days':days,'counts':counts,
            'items':[] if grouped else displayed[(page-1)*page_size:page*page_size],
            'groups':displayed[(page-1)*page_size:page*page_size] if grouped else [],'grouped':grouped,
            'record_total':len(visible),'total':total,'page':page,'pages':pages,
            'focus':{'requested':focus,'applied':focus=='recent' and calendar_known,'dates':[str(value) for value in recent],
                'all_unread':all_unread,'older_unread':all_unread-counts['unread']},
            'holdings':{key:value for key,value in holdings.items() if key!='positions'},
            'monitor':{'settings':config.model_dump(mode='json'),'pool':len(scope['codes']),
                'holdings_monitored':sum(code in monitored for code in scope['holdings']),
                'holdings_outside_limit':sum(code not in monitored for code in scope['holdings'])},
            'coverage':{'event_dates':sorted({item['date'] for item in events if item['mode'] != 'monitor'}),
                'review_scope_count':review['scope_count']},
            'note':'行情提醒按所选自然日窗口展示已保存触发，复盘待办核对截至查看日的关注；没有提醒不代表行情或数据正常。持仓关联按查看日计算。'}
