"""Runs a project's tests with no network, no secrets and a read-only project.

The agent edits this code, so running it means running untrusted code. If neither
bubblewrap nor Docker works we refuse to run; there is no unsandboxed fallback.
"""
import os
import resource
import shutil
import subprocess
import sys
import tempfile
import uuid
from functools import lru_cache

TESTS = ["-B", "-m", "unittest", "discover", "-s", "tests", "-t", "."]
IMAGE = "python:3.13-slim"


class SandboxUnavailable(RuntimeError):
    pass


def _bwrap(root, args):
    py = os.path.realpath(sys.executable)
    cmd = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--clearenv",
           "--setenv", "PATH", "/usr/bin:/bin", "--proc", "/proc", "--dev", "/dev",
           "--tmpfs", "/tmp", "--ro-bind", "/usr", "/usr"]
    for d in ("/lib", "/lib64", "/bin"):
        if os.path.exists(d):
            cmd += ["--ro-bind", d, d]
    if not sys.base_prefix.startswith("/usr"):
        cmd += ["--ro-bind", sys.base_prefix, sys.base_prefix]
    return cmd + ["--ro-bind", str(root), "/work", "--chdir", "/work", py, *args]


def _docker(root, args, name):
    return ["docker", "run", "--rm", "--name", name, "--network", "none", "--read-only",
            "--tmpfs", "/tmp", "--memory", "512m", "--pids-limit", "64", "--cpus", "1",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--user", "65534",
            "-v", f"{root}:/work:ro", "-w", "/work", IMAGE, "python", *args]


@lru_cache
def backend():
    probes = {"bwrap": ["bwrap", "--ro-bind", "/", "/", "--unshare-all", "true"],
              "docker": ["docker", "info"]}
    for name, probe in probes.items():
        if shutil.which(name) and not subprocess.run(probe, capture_output=True).returncode:
            return name
    raise SandboxUnavailable("Install bubblewrap (Linux) or start Docker.")


def _limits():
    resource.setrlimit(resource.RLIMIT_AS, (1 << 30, 1 << 30))
    resource.setrlimit(resource.RLIMIT_CPU, (30, 30))
    resource.setrlimit(resource.RLIMIT_FSIZE, (1 << 20, 1 << 20))


def run_python(root, args=TESTS, timeout=30):
    """Return (passed, output). Output keeps its tail, where the failures are."""
    kind, name = backend(), f"agent-{uuid.uuid4().hex[:12]}"
    cmd = _bwrap(root, args) if kind == "bwrap" else _docker(root, args, name)
    with tempfile.TemporaryFile() as out:
        try:
            code = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=out, timeout=timeout,
                                  preexec_fn=_limits if kind == "bwrap" else None).returncode
        except subprocess.TimeoutExpired:
            if kind == "docker":
                subprocess.run(["docker", "kill", name], capture_output=True)
            return False, f"Stopped after {timeout}s."
        out.seek(0)
        return code == 0, out.read().decode(errors="replace")[-6000:]
