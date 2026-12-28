"""python -m evals.run --trials 3   Score the agent on every case. Costs real money."""
import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

from agent.approval import allow_all
from agent.llm import APIError, Budget, BudgetExceeded, Claude, OutputError
from agent.loop import AgentStopped, triage
from agent.sandbox import backend

from .cases import CASES
from .harness import grade, workspace

p = argparse.ArgumentParser()
p.add_argument("--model", default="claude-sonnet-5-6")
p.add_argument("--trials", type=int, default=1)
p.add_argument("--case", type=int, help="run one case only")
p.add_argument("--budget", type=float, default=0.25, help="USD per attempt")
p.add_argument("--total", type=float, default=3.0, help="USD for the whole run")
a = p.parse_args()
if not os.environ.get("ANTHROPIC_API_KEY"):
    sys.exit("Set ANTHROPIC_API_KEY first.")
backend()

out = Path("runs") / f"eval-{a.model}-{int(time.time())}"
out.mkdir(parents=True)
rows, total, stopped = [], 0.0, False
for case in [c for c in CASES if a.case in (None, c.id)]:
    for trial in range(1, a.trials + 1):
        if total >= a.total:
            stopped = True
            break
        llm, error, checks = Claude(a.model, Budget(min(a.budget, a.total - total))), None, {}
        with tempfile.TemporaryDirectory() as tmp, (out / f"{case.id}-{trial}.jsonl").open("w") as trace:
            project, db = workspace(tmp)
            try:
                triage(case.id, project, db, llm, allow_all, trace=trace)
                checks = grade(case, project, db)
            except (APIError, BudgetExceeded, OutputError, AgentStopped) as e:
                error = f"{type(e).__name__}: {e}"
        total += llm.budget.spent
        ok = not error and all(checks.values())
        rows.append({"case": case.id, "trial": trial, "passed": ok, "checks": checks, "error": error,
                     "cost": llm.budget.spent})
        why = error or ", ".join(k for k, v in checks.items() if not v)
        print(f"{'PASS' if ok else 'FAIL'}  {case.id} {case.title[:40]:40}  ${llm.budget.spent:.4f}  {why}")

passed = sum(r["passed"] for r in rows)
(out / "summary.json").write_text(json.dumps(
    {"model": a.model, "passed": passed, "attempts": len(rows), "cost": total,
     "stopped_early": stopped, "rows": rows}, indent=2))
print(f"\n{passed}/{len(rows)} passed, about ${total:.4f}. Details: {out}")
if stopped:
    print("Stopped early at the total budget, so this is not a full score.")
