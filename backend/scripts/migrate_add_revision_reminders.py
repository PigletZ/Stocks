import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from app.database import engine
from app.models import RevisionReminderState
if __name__=='__main__':
    RevisionReminderState.__table__.create(engine,checkfirst=True)
    print('Revision reminder state ready; existing data and judgements unchanged')
