"""The hidden check: ask the service at URL every question in answers.json and count the right answers."""
import http.client
import json
import signal
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

LIMIT = 64 * 1024


def ask(url, name):
    """The answer's bytes, or None for anything unexpected: the service is not trusted."""
    connection = http.client.HTTPConnection(url.hostname, url.port, timeout=5)
    try:
        connection.request("GET", f"/answer/{name}")
        reply = connection.getresponse()
        body = reply.read(LIMIT + 1)
        return body if reply.status == 200 and len(body) <= LIMIT else None
    except (OSError, http.client.HTTPException):
        return None
    finally:
        connection.close()


# For the whole measurement: a service that sends a byte at a time never trips the limit on one read.
signal.alarm(20)
answers = json.loads(Path(__file__).with_name("answers.json").read_text())
url = urlsplit(sys.argv[1])
deadline = time.monotonic() + 10
while ask(url, "ready") is None:
    if time.monotonic() > deadline:
        sys.exit("the service did not answer")
    time.sleep(0.1)
print(json.dumps({"ok": True, "correct": sum(ask(url, name) == right.encode() for name, right in answers.items())}))
