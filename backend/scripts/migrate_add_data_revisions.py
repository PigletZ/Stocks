"""增加源数据修订记录、ETF 后台报价表及事务内审计触发器。"""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from app.database import engine
from app.services.data_revisions import install_triggers

if __name__=='__main__':
    install_triggers(engine)
    print('Data revision tables and update triggers ready; original rows unchanged')
