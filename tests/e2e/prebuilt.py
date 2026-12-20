"""Prepare an isolated PATH entry without modifying the supplied artifact."""
import os
import shutil
import stat


def install_fixture(source, program):
    shutil.copyfile(source, program)
    if os.name == "posix":
        # A transferred artifact may lack its mode bits. Grant only its owner execution.
        program.chmod(program.stat().st_mode | stat.S_IXUSR)
