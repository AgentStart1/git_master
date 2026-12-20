"""Preserve each selected desktop case even if a later interpreter aborts."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import time
import xml.etree.ElementTree as ET


def record(folder, **fields):
    with (folder / "runs.jsonl").open("a", encoding="utf8") as out:
        print(json.dumps(dict(time=time.time(), **fields)), file=out, flush=True)
        os.fsync(out.fileno())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--app-binary", required=True)
    parser.add_argument("--failing-difft-binary", required=True)
    parser.add_argument("--artifacts", type=Path, required=True)
    parser.add_argument("nodes", nargs="+")
    args = parser.parse_args()
    for binary in (args.app_binary, args.failing_difft_binary):
        if not Path(binary).is_file() or not os.access(binary, os.X_OK):
            parser.error("both executables must be prebuilt")
    if len(set(args.nodes)) != len(args.nodes):
        parser.error("duplicate selection")
    args.artifacts.mkdir(parents=True, exist_ok=False)
    record(args.artifacts, plan=args.nodes)
    failed = False
    for index, node in enumerate(args.nodes):
        if not node.startswith("tests/e2e/test_") or ".py::test_" not in node:
            parser.error("expected an exact tests/e2e node ID")
        output = args.artifacts / str(index + 1)
        output.mkdir()
        xml = output / "case.xml"
        command = ["sh", "tests/run-x11.sh", node, "-sv", "--app-binary", args.app_binary,
                   "--failing-difft-binary", args.failing_difft_binary,
                   "--artifacts", str(output), "--junitxml", str(xml)]
        record(args.artifacts, starting=node)
        with (output / ".console").open("xb") as log:
            with subprocess.Popen(command, env={**os.environ, "PYTHONUNBUFFERED": "1",
                                  "PYTHONFAULTHANDLER": "1"}, stdout=log, stderr=subprocess.STDOUT) as proc:
                record(args.artifacts, node=node, launcher_pid=proc.pid)
                code = proc.wait()
        record(args.artifacts, node=node, exit_code=code, xml=xml.is_file())
        if code not in (0, 1) or not xml.is_file():
            record(args.artifacts, stopped=node, unstarted=args.nodes[index + 1:])
            return code or 1
        tests = list(ET.parse(xml).iter("testcase"))
        if len(tests) != 1 or tests[0].get("name") != node.split("::")[-1]:
            raise AssertionError(f"expected exactly {node}")
        failed |= code != 0 or tests[0].find("skipped") is not None
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
