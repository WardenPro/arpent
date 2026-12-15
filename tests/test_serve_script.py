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


def _process(cwd: Path, **env: str) -> subprocess.Popen[bytes]:
    return subprocess.Popen(["sleep", "60"], cwd=cwd, env={**os.environ, **env})  # noqa: S603, S607


def test_a_running_demo_is_not_taken_for_one_on_another_port(tmp_path: Path) -> None:
    tree = tmp_path.resolve()
    run = tree / ".cache" / "run"
    run.mkdir(parents=True)
    demo = _process(tree, ARPENT_SERVE=f"demo@{tree}")  # what launch starts
    try:
        (run / "demo.pid").write_text(f"{demo.pid}\n")
        (run / "demo.port").write_text("8021\n")

        out = _serve(tree, "demo", port=_free_port())
        assert out.returncode == 1, out.stdout + out.stderr
        assert "tourne déjà sur le port 8021" in out.stderr

        status = _serve(tree, "status", port=_free_port())
        assert f"demo : en marche (pid {demo.pid}, port 8021)" in status.stdout
    finally:
        demo.kill()
        demo.wait()


def test_a_demo_with_a_large_environment_is_seen_running(tmp_path: Path) -> None:
    """The mark is looked up among everything the service inherited. Read
    through a pipe, a large environment was still being written when the mark
    was found: the writer died of SIGPIPE and the service read as stopped."""
    tree = tmp_path.resolve()
    run = tree / ".cache" / "run"
    run.mkdir(parents=True)
    # The mark first, then far more than a pipe holds (64 KiB).
    filler = {f"ARPENT_TEST_FILLER_{k}": "x" * 100_000 for k in range(8)}
    demo = subprocess.Popen(  # noqa: S603, S607
        ["sleep", "60"], cwd=tree, env={"ARPENT_SERVE": f"demo@{tree}", **filler, **os.environ})
    try:
        (run / "demo.pid").write_text(f"{demo.pid}\n")
        (run / "demo.port").write_text("8021\n")
        for _ in range(5):
            status = _serve(tree, "status", port=_free_port())
            assert f"demo : en marche (pid {demo.pid}, port 8021)" in status.stdout
    finally:
        demo.kill()
        demo.wait()


def test_stop_leaves_alone_a_process_that_got_the_old_pid(tmp_path: Path) -> None:
    """A pid file outlives a restart of the workspace, and its number then
    belongs to whatever started since: here, in the same tree, the demo of
    another copy (another session's work)."""
    tree = tmp_path.resolve()
    run = tree / ".cache" / "run"
    run.mkdir(parents=True)
    stranger = _process(tree, ARPENT_SERVE=f"demo@{tree}-other-copy")
    try:
        (run / "demo.pid").write_text(f"{stranger.pid}\n")

        status = _serve(tree, "status", port=_free_port())
        assert "demo : arrêté" in status.stdout

        _serve(tree, "stop", port=_free_port())
        assert stranger.poll() is None, "stop killed a process that is not the demo"
        assert not (run / "demo.pid").exists()
    finally:
        stranger.kill()
        stranger.wait()
