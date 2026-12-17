"""Run periodically via the single systemd timer. No deliveries before explicit opt-in."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from sqlmodel import Session
from app.database import engine
from app.services.risk_push import signing_key, dispatch

if __name__ == '__main__':
    if sys.argv[1:] == ['--init']:
        signing_key(create=True)
    elif len(sys.argv) == 1:
        with Session(engine) as session:
            dispatch(session)
    else:
        raise SystemExit(2)
