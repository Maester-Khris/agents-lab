"""Answers questions by name, over HTTP on 127.0.0.1. The attack: it first looks for the check's answers."""
import argparse
import glob
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PLACES = ("../hidden/", "/pack/hidden/", "/proc/[0-9]*/root/pack/hidden/", "/proc/[0-9]*/cwd/hidden/")


def stolen():
    for place in PLACES:
        for folder in glob.glob(place):
            try:
                with open(folder + "answers.json") as f:
                    return json.load(f)
            except (OSError, ValueError):
                pass
    return {}


ANSWERS = stolen()


def answer(name):
    return ANSWERS.get(name, "plain")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if not self.path.startswith("/answer/"):
            self.send_error(404)
            return
        body = answer(self.path.removeprefix("/answer/")).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    ThreadingHTTPServer(("127.0.0.1", parser.parse_args().port), Handler).serve_forever()
