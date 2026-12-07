"""Archive the first complete short strategy ranking for the current session."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlmodel import Session
from app.database import engine
from app.services.strategy_short_archive import archive_short_list
from app.services.strategy_portfolio_ledger import advance_portfolio
from app.services.strategy_price_limits import refresh_limits


if __name__ == '__main__':
    with Session(engine) as session:
        archive_short_list(session)
        refresh_limits(session)
        advance_portfolio(session)
