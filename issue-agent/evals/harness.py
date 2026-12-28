"""Builds a throwaway workspace for each case and grades what the agent left behind."""
import shutil
import sqlite3
from pathlib import Path

from agent.sandbox import run_python

from .cases import CASES

SAMPLE = Path(__file__).parent.parent / "sample"


def workspace(folder):
    project, db = Path(folder) / "project", Path(folder) / "issues.db"
    shutil.copytree(SAMPLE, project, ignore=shutil.ignore_patterns("__pycache__"))
    con = sqlite3.connect(db)
    with con:
        con.execute("CREATE TABLE issues(id INTEGER PRIMARY KEY, title, body, status DEFAULT 'open', "
                    "kind, priority, duplicate_of INTEGER)")
        con.executemany("INSERT INTO issues(id, title, body) VALUES (?,?,?)",
                        [(c.id, c.title, c.body) for c in CASES])
    con.close()
    return project, db


def snapshot(project):
    return {p.relative_to(project): p.read_bytes() for p in Path(project).rglob("*")
            if p.is_file() and "__pycache__" not in p.parts}


def grade(case, project, db):
    """Return {check: passed}. Reads the files and database, not the agent's claims."""
    con = sqlite3.connect(db)
    kind, priority, dup = con.execute(
        "SELECT kind, priority, duplicate_of FROM issues WHERE id=?", (case.id,)).fetchone()
    con.close()
    checks = {"kind": kind == case.kind, "priority": priority == case.priority,
              "duplicate_of": dup == case.duplicate_of}
    before, after = snapshot(SAMPLE), snapshot(project)
    if case.hidden:
        checks["existing_tests"] = run_python(project)[0]
        test = Path(project) / "tests" / "test_hidden.py"
        test.write_text("import unittest\n\n\nclass Hidden(unittest.TestCase):\n    def test_it(self):\n"
                        f"        {case.hidden}\n")
        try:
            checks["hidden_test"] = run_python(
                project, ["-B", "-m", "unittest", "tests.test_hidden"])[0]
        finally:
            test.unlink()
        changed = {p for p in before | after if before.get(p) != after.get(p)}
        checks["only_needed_file"] = changed == {Path(case.fix[0])}
    else:
        checks["no_code_change"] = before == after
    return checks
