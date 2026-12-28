"""python -m agent ISSUE_ID   Triage one issue, asking before every change."""
import argparse
import os
import sys
import time
from pathlib import Path

from .approval import ask
from .llm import APIError, Budget, BudgetExceeded, Claude, OutputError
from .loop import AgentStopped, triage
from .sandbox import SandboxUnavailable, backend

p = argparse.ArgumentParser(prog="agent")
p.add_argument("issue", type=int)
p.add_argument("--project", default="runs/demo/project")
p.add_argument("--db", default="runs/demo/issues.db")
p.add_argument("--model", default="claude-sonnet-5-6")
p.add_argument("--budget", type=float, default=0.50, help="most to spend, in USD")
a = p.parse_args()

if not os.environ.get("ANTHROPIC_API_KEY"):
    sys.exit("Set ANTHROPIC_API_KEY first.")
if not Path(a.db).exists():
    sys.exit(f"{a.db} not found. Create the demo with: python -m evals.setup_demo")
llm = Claude(a.model, Budget(a.budget))
Path("runs").mkdir(exist_ok=True)
log = Path(f"runs/issue-{a.issue}-{int(time.time())}.jsonl")
try:
    backend()
    with log.open("w") as trace:
        r = triage(a.issue, a.project, a.db, llm, ask, trace=trace,
                   on_text=lambda t: print(t, end="", flush=True))
    print(f"\n{'Saved' if r.applied else 'Not saved'}. {r.edits} edit(s), {r.steps} steps.")
except (APIError, BudgetExceeded, OutputError, AgentStopped, SandboxUnavailable) as e:
    sys.exit(f"\nStopped: {e}")
finally:
    print(f"Spent about ${llm.budget.spent:.4f}. Trace: {log}")
