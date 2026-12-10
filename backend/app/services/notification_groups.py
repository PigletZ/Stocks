"""跨日同类提醒的展示分组，不改变任何源事件或处理状态。"""
import hashlib
import json
from decimal import Decimal,InvalidOperation


def identity(item):
    if item.get('revision'):return ['revision',item['revision']['group_key']]
    event=item['event']
    if not event:return ['review',item['review']['key']]
    if item['source'] == 'value':
        return ['value', event['subject'], event['snapshot']['repair_cycle']]
    direction=''
    if event['kind'] in ('daily_move','move_5m','after_limit_weak','seat_flow_day','seat_flow_multi'):
        try:
            value=Decimal(event['snapshot']['actual'])
            direction=('positive' if value>0 else 'negative' if value<0 else 'flat') if value.is_finite() else 'unknown'
        except (InvalidOperation,ValueError,TypeError):direction='unknown'
    key=[item['source'],event['kind'],event['subject'],event['mode'],event['level'],direction,event['cycle']]
    if event['cycle']>1:key.append(event['date'])
    return key


def groups(items):
    grouped={}
    for item in items:
        key=hashlib.sha256(json.dumps(identity(item),ensure_ascii=False).encode()).hexdigest()
        grouped.setdefault(key,[]).append(item)
    result=[]
    for key,records in grouped.items():
        records.sort(key=lambda row:(row['date'],row['event']['id'] if row['event'] else 0),reverse=True)
        preview=next((row for row in records if row['unread']),records[0])
        event=preview['event']
        result.append({'key':key,'preview':preview,'items':records,'records':len(records),
            'unread':sum(row['unread'] for row in records),'first_date':min(row['date'] for row in records),
            'last_date':max(row['date'] for row in records),'priority':preview['priority'],
            'retriggered':bool(event and event['cycle']>1 and event['mode'] != 'monitor')})
    result.sort(key=lambda row:(-row['priority'],not bool(row['preview']['holding']),
        -int(row['last_date'].replace('-','')),row['key']))
    return result
