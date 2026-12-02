import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from app.database import engine
from app.services.verification_history import install
if __name__=='__main__':
    install(engine)
    print('Weekly finals and prospective verification history installed; existing records preserved')
