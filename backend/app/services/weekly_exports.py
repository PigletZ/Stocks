"""周报中文导出；所有单元格统一处理公式前缀，零与未知分开。"""
import csv
import html
import io
from datetime import datetime
from .holding_scope import SH
from .outcome_review import LABELS

RATINGS={'useful':'有帮助','noise':'重复／干扰','incorrect':'疑似误报','clear':'撤回',
    'helpful':'有帮助','misunderstood':'理解有误','insufficient':'证据不足'}
SOURCES={'review':'复盘待办','short_term':'短线异动','monitor':'监测状态','seat':'游资／席位','etf':'宽基 ETF','revision':'关联数据修订'}
SECTIONS={'new_observations':'本周新增关注','verification_updates':'本周人工验证更新',
    'overdue':'已到期仍待验证','remaining':'本周剩余待办','next_week':'下周待办'}
METRICS={'new_observations':('新增关注','条'),'late_observations':('其中事后补录关注','条'),
    'verification_updates':('人工验证更新','条'),'completed_updates':('其中完成验证','条'),
    'trigger_cycles':('首次记录触发轮次','轮'),'late_trigger_cycles':('其中跨日采集轮次','轮'),
    'unread_items':('未处理事项','项'),'unread_records':('未处理提醒记录','条'),
    'overdue':('已到期仍待验证','条'),'remaining':('本周剩余待办','条'),'next_week':('下周待办','条')}


def display(value):return '未知' if value is None else str(value)


def timestamp(value):
    if not value:return ''
    return datetime.fromisoformat(value.replace('Z','+00:00')).astimezone(SH).strftime('%Y-%m-%d %H:%M:%S')+' 北京时间'


def metrics(report):
    summary=report['summary']
    rows=[(label,display(summary[key]),unit) for key,(label,unit) in METRICS.items()]
    for verdict in ('待验证','继续观察','符合预期','不符合预期'):
        rows.append(('人工验证更新 · '+verdict,summary['verdicts'].get(verdict,0),'条'))
    for key,title in [('signal_feedback','提醒反馈'),('ai_feedback','AI 意见人工标注')]:
        rows.extend((title+' · '+RATINGS.get(rating,rating),value,'项' if key=='ai_feedback' else '轮') for rating,value in summary[key].items())
    if summary['unread_sources'] is None:rows.append(('未处理提醒来源分布','未知','历史处理版本不完整'))
    else:rows.extend(('未处理提醒 · '+SOURCES.get(key,key),value,'条') for key,value in summary['unread_sources'].items())
    coverage=report['coverage']
    rows.extend([('官方交易日历','已确认' if coverage['calendar_known'] else '未知',''),
        ('已收盘交易日',display(coverage['closed_trade_days']),'日'),('已有市场统计',display(coverage['market_days']),'日'),
        ('收盘覆盖截止日',coverage['closed_through'],'')])
    return rows


def metadata(report):
    final=report.get('final')
    return [('周报所属周',report['week_start']+' 至 '+report['week_end']),('统计截至日期',report['as_of']),
        ('生成时间',timestamp(report['generated_at'])),('报表类型',f'已保存定稿 · 第 {final["version"]} 版' if final else '实时汇总，未定稿'),
        *([('定稿保存时间',timestamp(final['created_at']))] if final else [])]


def markdown(report):
    def clean(value):
        result=html.escape(str(value)).replace('\r',' ').replace('\n',' ')
        for char in ('\\','`','*','_','[',']','|','#','>'):result=result.replace(char,'\\'+char)
        return result
    lines=[f"# 每周复盘 · {report['week_start']} 至 {report['week_end']}",'']
    lines.extend(f'- {label}：{clean(value)}' for label,value in metadata(report))
    lines.extend(['','## 本周汇总','','| 指标 | 数值 | 单位／说明 |','| --- | --- | --- |'])
    lines.extend(f'| {clean(label)} | {clean(value)} | {clean(unit)} |' for label,value,unit in metrics(report))
    lines.extend(['','## 待核对的问题',*[f'- {clean(item)}' for item in report['review_points']],''])
    for key,title in SECTIONS.items():
        rows=report[key] if key in ('new_observations','verification_updates') else report['tasks'][key]
        lines.extend(['## '+title,''])
        for row in rows:
            lines.append(f"- {clean(row['code'])} · 所属 {row['date']} · 期限 {row['deadline']} · {clean(row['verdict'])}"+
                f"；理由：{clean(row['reason'])}；条件：{clean(row['criterion'])}；验证说明：{clean(row['explanation'])}"+
                f"；录入：{timestamp(row['recorded_at'])}；补录：{'是' if row['late'] else '否'}"+
                f"；验证所属：{row['verified_on'] or '未验证'}；实际验证：{timestamp(row['verified_at']) or '未验证'}")
        if not rows:lines.append('- 无记录')
        lines.append('')
    for key,title in [('signal_feedback','提醒反馈'),('ai_feedback','AI 意见人工反馈')]:
        lines.extend(['## '+title,''])
        for row in report[key]:
            kind=LABELS.get(row.get('kind'),row.get('kind',''))
            lines.append(f"- {row['date']} · {clean(RATINGS.get(row['rating'],row['rating']))} · {clean(kind)} · {clean(row['comment'])}；保存：{timestamp(row['created_at'])}")
        if not report[key]:lines.append('- 无标注')
    lines.extend(['','## 统计口径',*[f'- {clean(item)}' for item in report['method']]])
    return '\n'.join(lines)+'\n'


def csv_export(report):
    output=io.StringIO();writer=csv.writer(output)
    def safe(value):
        text='' if value is None else str(value)
        return "'"+text if text.lstrip().startswith(('=','+','-','@')) or text.startswith(('\t','\r','\n')) else text
    def write(row):writer.writerow([safe(value) for value in row])
    write(['类别','代码','所属日','实际记录时间（北京时间）','验证期限','状态／指标','数值／理由','条件／说明','单位／补录','验证所属日','实际验证时间（北京时间）'])
    for label,value in metadata(report):write(['报告信息','','','','',label,value])
    for label,value,unit in metrics(report):write(['汇总','','','','',label,value,'',unit])
    for key,title in SECTIONS.items():
        rows=report[key] if key in ('new_observations','verification_updates') else report['tasks'][key]
        for row in rows:write([title,row['code'],row['date'],timestamp(row['recorded_at']),row['deadline'],row['verdict'],row['reason'],
            row['criterion']+'；验证说明：'+row['explanation'],'事后补录' if row['late'] else '当日录入',row['verified_on'],timestamp(row['verified_at'])])
    for key,title in [('signal_feedback','提醒反馈'),('ai_feedback','AI 意见人工反馈')]:
        for row in report[key]:write([title,'',row['date'],timestamp(row['created_at']),'',RATINGS.get(row['rating'],row['rating']),row['comment'],LABELS.get(row.get('kind'),row.get('kind',''))])
    for note in report['review_points']:write(['待核对问题','','','','','',note])
    for note in report['method']:write(['统计口径','','','','','',note])
    return '\ufeff'+output.getvalue()
