"""Create the append-only closing ranking archive."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.database import engine
from app.models import (StrategyPortfolioDay, StrategyPortfolioRevision, StrategyPriceLimit, StrategyShortArchiveRun,
                        StrategyShortSnapshot, StrategyUniverseDay)


if __name__ == '__main__':
    for model in (StrategyShortSnapshot, StrategyShortArchiveRun, StrategyPriceLimit, StrategyPortfolioDay,
                  StrategyPortfolioRevision, StrategyUniverseDay):
        model.__table__.create(engine, checkfirst=True)
    print('Short strategy snapshot table ready')
