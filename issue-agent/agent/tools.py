"""The agent's tools. Limits live here in code, not in the prompt."""
import difflib
import json
import sqlite3
import time
from pathlib import Path

from .sandbox import run_python
from .schema import check


def _tool(name, description, **props):
    return {"name": name, "description": description, "strict": True,
            "input_schema": {"type": "object", "properties": props, "required": list(props),
                             "additionalProperties": False}}


S = {"type": "string"}
SPECS = [
    _tool("query_db", "Run one read-only SELECT on the issue tracker (SQLite). Table: "
          "issues(id, title, body, status, kind, priority, duplicate_of). Returns up to 50 rows.", sql=S),
    _tool("list_files", "List every file in the project."),
    _tool("read_file", "Read a project file.", path=S),
    _tool("edit_file", "Replace old_text with new_text in an existing project file. old_text must occur "
          "exactly once. A person reviews the diff and may reject it. Files in tests/ can't be edited.",
          path=S, old_text=S, new_text=S),
    _tool("run_tests", "Run the project's tests in a sandbox. Returns pass or fail and the output."),
]


class ToolError(Exception):
    """A mistake the model can read and recover from."""


class Tools:
    def __init__(self, project, db, approve):
        self.root, self.db, self.approve = Path(project).resolve(), Path(db).resolve(), approve
        self.edits = 0

    def call(self, name, args):
        """Return (text, is_error)."""
        spec = next((s for s in SPECS if s["name"] == name), None)
        if not spec:
            return f"No tool called {name}.", True
        if errors := check(args, spec["input_schema"]):
            return "; ".join(errors), True
        try:
            return getattr(self, name)(**args), False
        except (ToolError, OSError, UnicodeError, sqlite3.Error, sqlite3.Warning) as e:
            return f"{type(e).__name__}: {e}", True

    def _path(self, path):
        full = (self.root / path).resolve()  # resolve() also follows symlinks
        if not full.is_relative_to(self.root):
            raise ToolError("That path is outside the project.")
        return full

    def query_db(self, sql):
        allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}
        con = sqlite3.connect(f"{self.db.as_uri()}?mode=ro", uri=True)
        try:
            # mode=ro alone still lets ATTACH open other files on disk.
            con.set_authorizer(lambda op, *_: sqlite3.SQLITE_OK if op in allowed else sqlite3.SQLITE_DENY)
            deadline = time.monotonic() + 2
            con.set_progress_handler(lambda: time.monotonic() > deadline, 1000)
            cur = con.execute(sql)
            names = [c[0] for c in cur.description or []]
            rows = [dict(zip(names, r)) for r in cur.fetchmany(50)]
        finally:
            con.close()
        return json.dumps(rows, default=str)[:20_000]

    def list_files(self):
        return "\n".join(sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*")
                                if p.is_file() and "__pycache__" not in p.parts))

    def read_file(self, path):
        text = self._path(path).read_text()
        if len(text) > 50_000:
            raise ToolError("File is over 50,000 characters.")
        return text

    def edit_file(self, path, old_text, new_text):
        full = self._path(path)
        rel = full.relative_to(self.root)
        if rel.parts[:1] == ("tests",):
            raise ToolError("Files in tests/ can't be edited. Fix the code instead.")
        before = full.read_text()
        if not old_text or before.count(old_text) != 1:
            raise ToolError(f"old_text occurs {before.count(old_text) if old_text else 0} times; it must occur once.")
        after = before.replace(old_text, new_text)
        diff = "".join(difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                            f"a/{rel}", f"b/{rel}"))
        ok, reason = self.approve(f"Edit {rel}", diff)
        if not ok:
            raise ToolError(f"The reviewer rejected this edit: {reason or 'no reason given'}")
        if full.read_text() != before:  # what was approved must be what gets written
            raise ToolError("The file changed during review. Read it again.")
        full.write_text(after)
        self.edits += 1
        return "Edit applied."

    def run_tests(self):
        passed, output = run_python(self.root)
        return f"{'PASSED' if passed else 'FAILED'}\n{output}"
