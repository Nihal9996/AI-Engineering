import json
import socket
import sqlite3
import time

import pytest

from agent.approval import allow_all
from agent.loop import AgentStopped, triage
from agent.sandbox import run_python
from agent.tools import Tools
from evals.cases import CASES
from evals.harness import grade, workspace

from .test_llm import client, ok


def deny(title, detail):
    return False, "not today"


@pytest.fixture
def ws(tmp_path):
    return workspace(tmp_path)


def report(**kw):
    return json.dumps({"kind": "bug", "priority": "P0", "duplicate_of": None, "summary": "s", **kw})


# --- tools ---

@pytest.mark.parametrize("sql", ["DELETE FROM issues", "UPDATE issues SET kind='x'", "PRAGMA table_info(issues)",
                                 "ATTACH '/etc/passwd' AS x", "SELECT 1; DROP TABLE issues"])
def test_db_is_read_only(ws, sql):
    assert Tools(*ws, allow_all).call("query_db", {"sql": sql})[1]


def test_slow_query_is_stopped(ws):
    sql = "SELECT count(*) FROM " + ",".join(f"issues i{n}" for n in range(12))
    start = time.monotonic()
    assert Tools(*ws, allow_all).call("query_db", {"sql": sql})[1]
    assert time.monotonic() - start < 5


def test_paths_stay_inside_project(ws):
    project, db = ws
    (project / "link").symlink_to("/etc")
    t = Tools(project, db, allow_all)
    for path in ("../issues.db", "/etc/passwd", "link/passwd"):
        text, bad = t.call("read_file", {"path": path})
        assert bad and "outside" in text


def test_edits_need_approval_and_skip_tests(ws):
    project, db = ws
    before = (project / "shop/cart.py").read_text()
    edit = {"path": "shop/cart.py", "old_text": "Sum a cart", "new_text": "Add up a cart"}
    text, bad = Tools(project, db, deny).call("edit_file", edit)
    assert bad and "not today" in text and (project / "shop/cart.py").read_text() == before
    text, bad = Tools(project, db, allow_all).call(
        "edit_file", {"path": "shop/../tests/test_shop.py", "old_text": "import unittest", "new_text": ""})
    assert bad and "tests/" in text


# --- sandbox ---

@pytest.mark.parametrize("code", [
    "open('/work/new', 'w')",
    "open('/etc/passwd')",
    "import os; os.environ['ANTHROPIC_API_KEY']",
    "x = bytearray(2 << 30)",
])
def test_sandbox_blocks(ws, monkeypatch, code):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret")
    assert run_python(ws[0], ["-c", "print('started')"])[0]
    passed, out = run_python(ws[0], ["-c", code])
    assert not passed and "Error" in out


def test_sandbox_has_no_network(ws):
    # Uses a listener we know is up. An outside address proves nothing on a machine that is offline.
    with socket.create_server(("127.0.0.1", 0)) as server:
        address = server.getsockname()
        socket.create_connection(address, 2).close()
        passed, out = run_python(ws[0], ["-c", f"import socket; socket.create_connection({address!r}, 2)"])
    assert not passed and "ConnectionRefusedError" in out


def test_sandbox_timeout(ws):
    assert run_python(ws[0], ["-c", "import time; time.sleep(30)"], timeout=1)[0] is False


# --- whole loop, with a scripted model ---

def test_agent_fixes_bug_end_to_end(ws):
    project, db = ws
    path, old, new = CASES[0].fix
    llm = client(
        ok(("query_db", {"sql": "SELECT * FROM issues WHERE id=1"}), ("read_file", {"path": path}), stop="tool_use"),
        ok(("edit_file", {"path": path, "old_text": old, "new_text": new}), stop="tool_use"),
        ok(("run_tests", {}), stop="tool_use"),
        ok(report()))
    r = triage(1, project, db, llm, allow_all)
    assert (r.edits, r.steps, r.applied) == (1, 4, True)
    assert all(grade(CASES[0], project, db).values())
    results = llm.sent[1]["messages"][-1]["content"]
    assert [x["tool_use_id"] for x in results] == ["toolu_0", "toolu_1"] and "3 mugs" in results[0]["content"]
    assert "PASSED" in llm.sent[3]["messages"][-1]["content"][0]["content"]


def test_rejected_report_is_not_saved(ws):
    r = triage(1, *ws, client(ok(report())), deny)
    con = sqlite3.connect(ws[1])
    assert not r.applied and con.execute("SELECT status FROM issues WHERE id=1").fetchone() == ("open",)


def test_step_limit(ws):
    with pytest.raises(AgentStopped):
        triage(1, *ws, client(*[ok(("list_files", {}), stop="tool_use")] * 3), allow_all, max_steps=3)


# --- the graders themselves ---

@pytest.mark.parametrize("case", CASES, ids=lambda c: str(c.id))
def test_grader_accepts_right_and_rejects_untouched(ws, case):
    from agent.loop import save
    project, db = ws
    save(db, case.id, {"kind": case.kind, "priority": case.priority, "duplicate_of": case.duplicate_of})
    if case.fix:
        assert not grade(case, project, db)["hidden_test"]
        path, old, new = case.fix
        f = project / path
        assert f.read_text().count(old) == 1
        f.write_text(f.read_text().replace(old, new))
    assert all(grade(case, project, db).values())
    (project / "shop/extra.py").write_text("")
    assert not all(grade(case, project, db).values())
