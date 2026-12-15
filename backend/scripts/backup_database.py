"""手动或自动生成校验备份；原有手动备份不自动清理。"""
import argparse
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from app.services.backup_service import backup_database,automatic_backup
from app.services.backup_archive import archive_manual
from app.services.job_monitor import tracked_job,record_progress


@tracked_job('backup')
def main(automatic=False):
    if automatic:
        result=automatic_backup()
        record_progress(succeeded=int(result['created']),skipped=int(not result['created']),confirmed_skip=not result['created'],
            message='自动备份已校验，按7天/4周策略保留；未核验旧文件 '+str(result['unverified'])+' 项。' if result['created'] else '今日自动备份已校验并存在，复用已有副本')
        if result['created']:
            try:
                archive_manual(apply=True, limit=1)
            except (OSError, ValueError, RuntimeError, EOFError) as error:
                record_progress(failed=1, message=f'新备份已完成，历史手工副本归档未完成。{error}')
    else:
        backup_database();record_progress(succeeded=1,message='手动备份已生成并通过一致性与内容校验')
    print('Backup task completed; see structured status')


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--automatic',action='store_true')
    main(parser.parse_args().automatic)
