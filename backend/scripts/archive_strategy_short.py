"""Archive the first complete short strategy ranking for the current session."""
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlmodel import Session
from app.database import engine
from app.services.strategy_short_archive import archive_short_list
from app.services.strategy_portfolio_ledger import advance_portfolio
from app.services.strategy_price_limits import full_day_suspensions, refresh_limits


def settle_portfolios(session):
    advance_portfolio(session, read_suspensions=full_day_suspensions)


if __name__ == '__main__':
    failed = False
    for task in (archive_short_list, refresh_limits, settle_portfolios):
        try:
            with Session(engine) as session:
                task(session)
        except Exception:
            logging.exception('Short strategy task failed: %s', task.__name__)
            failed = True
    sys.exit(int(failed))
