"""python -m evals.setup_demo   Create runs/demo to try the agent on by hand."""
import shutil
from pathlib import Path

from .cases import CASES
from .harness import workspace

demo = Path("runs/demo")
shutil.rmtree(demo, ignore_errors=True)
demo.mkdir(parents=True)
workspace(demo)
for c in CASES:
    print(c.id, c.title)
