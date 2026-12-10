"""Check monitoring receipts without requesting market data."""
import sys
from pathlib import Path

from sqlmodel import Session

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.database import engine
from app.services.job_monitor import record_progress, tracked_job
from app.services.short_term_coverage import REASONS, WATCHDOG, check_sampling


@tracked_job(WATCHDOG)
def main():
    with Session(engine) as session:
        report = check_sampling(session)
    record_progress(succeeded=1, message=REASONS.get(report['reason'], '已核对盘中采样记录'))


if __name__ == '__main__':
    main()
