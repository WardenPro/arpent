"""`.devcontainer/serve.sh`, which keeps the demo up for a port forward.

An agent shows its work on a demo of its own, on a port of its own
(CLAUDE.md, « Fin de tâche »): the script must take that port, and must never
greet a server another session left on it as the one it just started.

Each test runs a copy of the script in a directory of its own, so that a demo
running in this tree (the one the rule asks for) does not change the outcome.
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
from pathlib import Path

import pytest

SERVE = Path(__file__).resolve().parent.parent / ".devcontainer" / "serve.sh"

pytestmark = pytest.mark.skipif(
    os.name == "nt" or shutil.which("bash") is None,
    reason="bash script of the Linux dev workspace",
)


def _serve(tree: Path, *args: str, port: int) -> subprocess.CompletedProcess[str]:
    script = tree / ".devcontainer" / "serve.sh"
    script.parent.mkdir(exist_ok=True)
    shutil.copy(SERVE, script)
    env = {**os.environ, "ARPENT_DEMO_PORT": str(port)}
    return subprocess.run(  # noqa: S603 — fixed script, no shell
        ["bash", str(script), *args], env=env, capture_output=True,
        text=True, timeout=30, check=False,
    )


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def test_demo_refuses_a_port_another_server_holds(tmp_path: Path) -> None:
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        port = other.getsockname()[1]
        out = _serve(tmp_path, "demo", port=port)
    assert out.returncode == 1, out.stdout + out.stderr
    assert f"le port {port} est déjà pris" in out.stderr


def test_a_running_demo_is_not_taken_for_one_on_another_port(tmp_path: Path) -> None:
    run = tmp_path / ".cache" / "run"
    run.mkdir(parents=True)
    (run / "demo.pid").write_text(f"{os.getpid()}\n")  # alive for the test's length
    (run / "demo.port").write_text("8021\n")

    out = _serve(tmp_path, "demo", port=_free_port())
    assert out.returncode == 1, out.stdout + out.stderr
    assert "tourne déjà sur le port 8021" in out.stderr

    status = _serve(tmp_path, "status", port=_free_port())
    assert f"demo : en marche (pid {os.getpid()}, port 8021)" in status.stdout
