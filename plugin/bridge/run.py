"""Run a shell command and print its output shaped.

For harnesses whose hooks can change a command but not its result:
``run [--session ID] [--pwd FILE] -- COMMAND``. The exit code is the command's
own, and FILE receives the directory the command ended in.
"""
from __future__ import annotations

import argparse
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from typing import Any, List

import client
import hooks

# Nothing shows while a command runs, and a harness may kill a slow one. After
# this long its output is passed on as it comes, and is not shaped.
HOLD_SECONDS = 90.0
# Ranking a larger output would not finish in time.
MAX_BYTES = 4_000_000
RECALL = "run: {} read {{}}:START-END".format(client.home() / "bin" / "oracle-vector-agent")


def _pass_on(output: Any, child: "subprocess.Popen[bytes]") -> None:
    """Copy the output so far and whatever still comes."""
    while True:
        ended = child.poll() is not None
        shutil.copyfileobj(output, sys.stdout.buffer)
        sys.stdout.buffer.flush()
        if ended:
            return
        time.sleep(0.2)


def _shaped(output: Any, command: str, session: str) -> bytes:
    original: bytes = output.read(MAX_BYTES + 1)
    if len(original) > MAX_BYTES:
        return original + output.read()
    described = {
        "tool": "bash",
        "text": original.decode("utf-8", errors="replace"),
        "command": command,
        "first_line": 1,
        "ranged": False,
        "cwd": os.getcwd(),
    }
    try:
        shaped = client.shape(described, session, hooks.load_intent(session), recall=RECALL)
    except Exception as exc:  # The command has run; its output must reach the model.
        client.debug("{}: {}".format(type(exc).__name__, exc))
        return original
    return original if shaped is None else shaped.encode("utf-8") + b"\n"


def main(arguments: List[str]) -> int:
    parser = argparse.ArgumentParser(prog="oracle-vector-agent run")
    parser.add_argument("--session", default="run")
    parser.add_argument("--pwd", default=os.devnull)
    parser.add_argument("command")
    options = parser.parse_args(arguments)

    # A file and not a pipe: a server the command leaves behind keeps a pipe open.
    with tempfile.NamedTemporaryFile(prefix="ova-run-") as file, open(file.name, "rb") as output:
        script = "trap 'pwd >\"$OVA_PWD\"' EXIT\n" + options.command
        child = subprocess.Popen(
            ["bash", "-c", script], stdout=file, stderr=subprocess.STDOUT, env={**os.environ, "OVA_PWD": options.pwd}
        )
        signal.signal(signal.SIGTERM, lambda *_: child.terminate())
        try:
            child.wait(HOLD_SECONDS)
        except subprocess.TimeoutExpired:
            pass
        if child.returncode is None or child.returncode < 0:
            _pass_on(output, child)
        else:
            sys.stdout.buffer.write(_shaped(output, options.command, options.session))
            sys.stdout.buffer.flush()
    return child.returncode if child.returncode >= 0 else 128 - child.returncode
