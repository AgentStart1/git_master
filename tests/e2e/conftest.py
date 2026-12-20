from pathlib import Path
import json
import os
import time
from contextlib import ExitStack
import subprocess
import sys
import tempfile
import pytest
from driver import App

ROOT = Path(__file__).resolve().parents[2]


def pytest_addoption(parser):
    parser.addoption("--app-binary", help="Prebuilt executable; otherwise build once")
    parser.addoption("--failing-difft-binary", help="Prebuilt failing diff fixture for runtime-only test environments")
    parser.addoption("--artifacts", default="test-results/e2e", help="Failure logs, view trees and window screenshots")


@pytest.fixture(scope="session")
def binary(request):
    if sys.platform not in ("win32", "linux"):
        pytest.skip("Desktop driver supports Windows and Linux/X11")
    value = request.config.getoption("--app-binary")
    if value:
        path = Path(value).resolve()
        assert path.is_file() and os.access(path, os.X_OK), f"Not executable: {path}"
        return path
    # Dedicated output avoids overwriting a developer's running application on Windows.
    path = ROOT / "target" / "debug" / ("git_master_e2e.exe" if sys.platform == "win32" else "git_master_e2e")
    subprocess.run(["cargo", "rustc", "--bin", "git_master", "--", "-o", str(path)], cwd=ROOT, check=True)
    assert path.is_file() and os.access(path, os.X_OK), f"Not executable: {path}"
    return path


@pytest.fixture
def isolated_git(tmp_path, monkeypatch):
    # Local-only remotes and synthetic identities; do not inherit personal Git configuration.
    config = tmp_path / "empty-gitconfig"
    config.touch()
    for key in list(os.environ):
        if key.startswith("GIT_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    return tmp_path


@pytest.fixture
def app_factory(binary, request, isolated_git):
    apps = []
    parent = Path(request.config.getoption("--artifacts")) / request.node.name
    parent.mkdir(parents=True, exist_ok=True)
    # Share preferences across restarts inside a case, never across pytest runs.
    folder = Path(tempfile.mkdtemp(dir=parent))

    def launch(workspace, **options):
        app = App(binary, workspace, folder, os.environ.copy(), **options)
        apps.append(app)
        return app
    yield launch
    with ExitStack() as cleanup:
        for app in apps:
            cleanup.callback(app.close)
        if getattr(request.node, "failed", False):
            for app in apps:
                app.save_failure()


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    if item.config.getoption("setupplan"):
        return
    parent = Path(item.config.getoption("--artifacts")) / item.name
    parent.mkdir(parents=True, exist_ok=True)
    item.phase_dir = Path(tempfile.mkdtemp(prefix="phases-", dir=parent))
    write_phase(item, phase="starting")


def write_phase(item, **fields):
    with (item.phase_dir / "phases.jsonl").open("a", encoding="utf8") as out:
        print(json.dumps(dict(pid=os.getpid(), node=item.nodeid, time=time.time(), **fields)),
              file=out, flush=True)
        os.fsync(out.fileno())


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if item.config.getoption("setupplan"):
        return
    # JUnit may never be finalized if a later native call aborts Python.
    if not hasattr(item, "phase_dir"):
        return
    entry = dict(phase=report.when, outcome=report.outcome)
    if report.failed:
        item.failed = True
        if call.excinfo:
            entry.update(error=call.excinfo.typename, stack=[
                (Path(frame.path).name, frame.lineno + 1, frame.name)
                for frame in call.excinfo.traceback if Path(frame.path).parent.name == "e2e"])
        # Never include assertion values in the shareable phase record.
        with (item.phase_dir / f".{report.when}.longrepr").open("x", encoding="utf8") as out:
            out.write(report.longreprtext)
            out.flush()
            os.fsync(out.fileno())
    write_phase(item, **entry)


@pytest.fixture(scope="session")
def failing_difft(tmp_path_factory, request):
    folder = tmp_path_factory.mktemp("failing-difft")
    program = folder / ("difft.exe" if sys.platform == "win32" else "difft")
    prebuilt = request.config.getoption("--failing-difft-binary")
    if prebuilt:
        from prebuilt import install_fixture
        install_fixture(Path(prebuilt).resolve(), program)
    else:
        subprocess.run(["rustc", "--edition=2024", str(ROOT / "tests/fixtures/difft_failure.rs"),
            "-o", str(program)], check=True)
    probe = subprocess.run([str(program), "--version"], check=True, timeout=10,
                           capture_output=True, text=True)
    assert probe.stdout.strip() == "Difftastic test fixture", probe.stdout
    return folder
