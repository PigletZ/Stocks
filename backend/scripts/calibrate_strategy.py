"""从已到期的本地行情生成量价策略阈值建议。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlmodel import Session

from app.database import engine
from app.services.strategy_calibration import run_calibration


if __name__ == '__main__':
    with Session(engine) as session:
        report = run_calibration(session)
        if report:
            print('Strategy calibration:', report['analysis_date'], report['status'])
