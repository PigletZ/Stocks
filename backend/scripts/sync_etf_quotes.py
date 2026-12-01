import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from sqlmodel import Session
from app.database import engine
from app.services.etf_sync import sync_recent_quotes
from app.services.collection_timing import collection_target

if __name__=='__main__':
    with Session(engine) as session:
        sync_recent_quotes(session,collection_target())
