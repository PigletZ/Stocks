"""Create additive value study tables without modifying existing data."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.database import engine
from app.models import (StrategyValueAdvice, StrategyValueProfitInputs, StrategyValueRevision,
                        StrategyValueRevisionCheck, ValueRepairPolicy)


if __name__ == '__main__':
    StrategyValueAdvice.__table__.create(engine, checkfirst=True)
    StrategyValueRevision.__table__.create(engine, checkfirst=True)
    StrategyValueRevisionCheck.__table__.create(engine, checkfirst=True)
    StrategyValueProfitInputs.__table__.create(engine, checkfirst=True)
    ValueRepairPolicy.__table__.create(engine, checkfirst=True)
    print('Value advice cache ready')
