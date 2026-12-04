"""Generate the latest closed-session value snapshot."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlmodel import Session

from app.database import engine
from app.services.strategy_value import generate_value_snapshot


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--refresh', action='store_true', help='Replace the latest snapshot after a successful refresh')
    options = parser.parse_args()
    with Session(engine) as session:
        result = generate_value_snapshot(session, refresh=options.refresh)
    if result is not None:
        print('Value snapshot:', result['date'], result['report_period'], result['coverage']['qualified'])
