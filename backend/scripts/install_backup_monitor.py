"""管理备份/恢复演练 cron，保留其他任务并备份原计划。"""
import re,shlex,subprocess,sys
from datetime import datetime,timedelta
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from app.services.runtime_state import BACKEND_DIR,RuntimeStore,utc_now

BEGIN='# BEGIN stocks backup monitor'
END='# END stocks backup monitor'


def updated_crontab(current,backend,python):
    if current.count(BEGIN)!=current.count(END) or current.count(BEGIN)>1:raise ValueError('备份计划区块不完整')
    if any(char in str(backend)+str(python) for char in ('\n','\r','%')):raise ValueError('不支持的计划路径')
    clean=re.sub(r'(?ms)^'+re.escape(BEGIN)+r'\n.*?^'+re.escape(END)+r'(?:\n|$)','',current)
    command=f'cd {shlex.quote(str(backend))} && {shlex.quote(str(python))}'
    return clean.rstrip()+'\n\n'+BEGIN+'\n15 2 * * * '+command+' scripts/backup_database.py --automatic >> logs/backup.log 2>&1\n15 3 * * 0 '+command+' scripts/verify_backup_restore.py >> logs/backup_restore.log 2>&1\n'+END+'\n'


def main():
    if datetime.now().astimezone().utcoffset()!=timedelta(hours=8):raise RuntimeError('服务器时区需为 UTC+08:00')
    result=subprocess.run(['crontab','-l'],capture_output=True,text=True,check=True)
    zones=re.findall(r'(?m)^CRON_TZ\s*=\s*(.+)$',result.stdout)
    if zones and zones[-1].strip().strip('\"\'') not in ('Asia/Shanghai','PRC'):raise RuntimeError('cron 时区需核对')
    revised=updated_crontab(result.stdout,BACKEND_DIR,sys.executable)
    if revised!=result.stdout:
        RuntimeStore().write('cron-before-backup-monitor',{'content':result.stdout,'saved_at':utc_now().isoformat()})
        subprocess.run(['crontab','-'],input=revised,text=True,check=True)
    print('Daily backup and weekly isolated restore schedules installed')


if __name__=='__main__':main()
