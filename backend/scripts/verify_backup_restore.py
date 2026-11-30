"""仅在私有临时数据库恢复备份，不提供线上覆盖式恢复。"""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from app.services.backup_service import verify_restore
from app.services.job_monitor import tracked_job,record_progress


@tracked_job('backup-restore')
def main():
    result=verify_restore()
    record_progress(succeeded=1,message=f"隔离恢复通过：{result['table_count']} 张表，结构及行数匹配；业务库未覆盖。")
    print('Isolated backup restoration verified; live database untouched')


if __name__=='__main__':main()
