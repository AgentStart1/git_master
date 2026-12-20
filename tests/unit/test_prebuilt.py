import os
import stat
import subprocess

from prebuilt import install_fixture


def test_install_fixture_can_run_after_archive_stripped_execute_bits(tmp_path):
    source = tmp_path / "artifact"
    source.write_bytes(b"#!/bin/sh\nprintf fixture\n")
    source.chmod(0o600)
    mode = source.stat().st_mode
    destination = tmp_path / "difft"
    install_fixture(source, destination)
    assert destination.read_bytes() == source.read_bytes()
    assert source.stat().st_mode == mode
    if os.name == "posix":
        assert destination.stat().st_mode & stat.S_IXUSR
        result = subprocess.run([destination], capture_output=True, check=True, timeout=5)
        assert result.stdout == b"fixture"
