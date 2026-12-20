"""Exercise exit accounting without a display, server or native abort."""
import json
from pathlib import Path
import runpy
import subprocess
import sys

import pytest


@pytest.mark.parametrize("codes", [[0, 0, 0], [1, 0, 0], [0, 134, 0]])
def test_isolated_exit_and_unstarted_cases(tmp_path, monkeypatch, codes):
    remaining = iter(codes)
    nodes = [f"tests/e2e/test_logs.py::test_{i}[manual]" for i in range(3)]
    output = tmp_path / "results"

    class Launcher:
        pid = 100

        def __init__(self, command, **kwargs):
            assert command[:2] == ["sh", "tests/run-x11.sh"]
            self.node = command[2]
            self.xml = Path(command[command.index("--junitxml") + 1])

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def wait(self):
            code = next(remaining)
            if code != 134:
                name = self.node.split("::")[-1]
                self.xml.write_text(f'<testsuite><testcase name="{name}"/></testsuite>')
            return code

    script = Path(__file__).parents[1] / "isolate_x11.py"
    main = runpy.run_path(str(script))["main"]
    monkeypatch.setattr(subprocess, "Popen", Launcher)
    monkeypatch.setattr(sys, "argv", [str(script), "--app-binary", sys.executable,
                                    "--failing-difft-binary", sys.executable,
                                    "--artifacts", str(output), *nodes])
    assert main() == max(codes)
    records = [json.loads(line) for line in (output / "runs.jsonl").read_text().splitlines()]
    launched = [r["starting"] for r in records if "starting" in r]
    if 134 in codes:
        assert launched == nodes[:2] and records[-1]["unstarted"] == nodes[2:]
    else:
        assert launched == nodes
