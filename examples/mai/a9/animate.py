"""Run after align_a9.py to redraw lips. Keeps the A8.1 frames separate."""
import json
from pathlib import Path
import sys

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent))
import mai
mai.LINES=json.loads((HERE/"lines.json").read_text(encoding="utf8"))
if __name__=="__main__":
    print(mai.render(HERE/"shots",{}))
