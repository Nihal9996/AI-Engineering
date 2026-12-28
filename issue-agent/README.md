# issue-agent

An agent that triages issues for a small Python project. It reads the issue tracker, looks at the code, fixes bugs it can confirm, runs the tests and files a triage report. A person approves every change.

It calls the Claude API over plain HTTP. The only runtime dependency is `httpx`.

## Run it

Needs Python 3.11+ and either [bubblewrap](https://github.com/containers/bubblewrap) (`apt install bubblewrap`) or Docker. On Windows, use WSL.

```bash
pip install -r requirements.txt
python -m pytest tests              # no API key needed
export ANTHROPIC_API_KEY=...
python -m evals.setup_demo          # creates runs/demo with 8 issues
python -m agent 1                   # triage issue 1, asking before each change
python -m evals.run --trials 3      # score it on all 8 issues
```

## How it works

| File | Job |
|---|---|
| `agent/llm.py` | Streaming, retries, cost cap, JSON output |
| `agent/loop.py` | The agent loop, prompt and report schema |
| `agent/tools.py` | Database, file and test tools, with their limits |
| `agent/sandbox.py` | Runs tests with no network, no secrets and a read-only project |
| `agent/approval.py` | Shows a diff and waits for a person |
| `evals/` | 8 issues with known answers, and the graders |

## Decisions

- **Limits are in code, not in the prompt.** The model has no tool that writes to the tracker. The program saves the report, for the one issue it was asked about, so text inside an issue can't redirect the write.
- **The cost cap is checked before each call.** It estimates the input, then lowers `max_tokens` to what the remaining budget can pay for. The estimate is rough, so set a spend limit in the Claude Console too.
- **A broken stream restarts from the top.** Tools run only after a complete response, so a retry never repeats an action.
- **No sandbox, no run.** If neither bubblewrap nor Docker works, the agent stops.
- **Evals grade the files and the database.** Bug fixes must pass a hidden test the agent never sees, and may touch only the file at fault.

## Eval results

Not run yet. Paste the output of `python -m evals.run --trials 3` here, with the model and date.

## Known limits

- The Docker sandbox has not been tested. Bubblewrap has.
- Eight cases is enough to catch breakage, not to compare models closely.
- Approval happens in a terminal, so there is no hosted version yet.
