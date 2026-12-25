"""Runs inside the grading cell: start the patched service, run the scorer against it, report once.

Usage: python3 -I -c SOURCE '{"serve": [argv], "score": [argv]}'. Standard library only.
The service gets no descriptor but /dev/null: anything else would be a way to the scorer's result.
"""
import json
import os
import subprocess
import sys

TAIL = 65536  # of each scorer stream; escaped as JSON, both still fit in what the host keeps of our output


def start(argv, **output):
    """Start one sandbox. bwrap writes its status on a pipe of its own; no "exit-code" there: it never ran."""
    status, theirs = os.pipe()
    process = subprocess.Popen([argv[0], "--json-status-fd", str(theirs), *argv[1:]], stdin=subprocess.DEVNULL,
                               env={}, pass_fds=(theirs,), **output)
    os.close(theirs)
    return process, status


def ran(status):
    os.set_blocking(status, False)
    with os.fdopen(status, "rb") as file:
        return b'"exit-code"' in (file.read() or b"")


def main():
    plan = json.loads(sys.argv[1])
    service, service_status = start(plan["serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    scorer, scorer_status = start(plan["score"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out, err = scorer.communicate()
    service_exit = service.poll()  # before the kill: None means it was still serving
    service.kill()
    service.wait()
    print(json.dumps({
        "service": {"exit": service_exit, "ran": service_exit is None or ran(service_status)},
        "scorer": {"exit": scorer.returncode, "ran": ran(scorer_status),
                   "stdout": out[-TAIL:].decode("utf-8", "replace"), "stderr": err[-TAIL:].decode("utf-8", "replace")},
    }))


if __name__ == "__main__":
    main()
