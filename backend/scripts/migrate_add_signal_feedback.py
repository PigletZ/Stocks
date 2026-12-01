"""仅增加人工触发反馈表，不修改原提醒、台账或历史快照。"""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from app.database import engine
from app.models import SignalFeedback


if __name__=='__main__':
    SignalFeedback.__table__.create(engine,checkfirst=True)
    print('Signal feedback table ready; original records unchanged')
