"""Generate and repair recent value snapshots, then evaluate independent samples."""
import argparse
from datetime import date
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlmodel import Session

from app.database import engine
from app.services.strategy_value import generate_value_snapshot
from app.services.strategy_value_validation import calibrate_repair, review_study


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--refresh', action='store_true', help='Append a new revision when the latest evidence changes')
    options = parser.parse_args()
    with Session(engine) as session:
        result = generate_value_snapshot(session, refresh=options.refresh, catch_up=True)
        if result is not None:
            day = date.fromisoformat(result['date'])
            print('Value snapshot:', day, result['report_period'], result['coverage']['qualified'], flush=True)
            calibrate_repair(session, day)
            review_study(session, day)
