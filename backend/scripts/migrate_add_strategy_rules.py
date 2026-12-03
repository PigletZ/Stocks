"""增加版本历史，既有行情和策略数据继续保留。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.database import engine
from app.services.strategy_rules import install_history


if __name__ == '__main__':
    install_history(engine)
    print('Strategy rule version history ready')
