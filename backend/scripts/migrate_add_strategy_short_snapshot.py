"""Create the append-only closing ranking archive."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.database import engine
from app.models import StrategyShortArchiveRun, StrategyShortSnapshot


if __name__ == '__main__':
    StrategyShortSnapshot.__table__.create(engine, checkfirst=True)
    StrategyShortArchiveRun.__table__.create(engine, checkfirst=True)
    print('Short strategy snapshot table ready')
