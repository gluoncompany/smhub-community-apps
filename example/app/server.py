#!/usr/bin/env python3
"""The example app: one page with a title from its settings, and a count of its visits. Standard library only."""

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("APP_DATA", "/opt/my-app/data")
PORT = int(os.environ.get("APP_PORT", "8190"))
COUNT_FILE = os.path.join(DATA, "count.json")
# the hub writes this file when the user saves the settings; before that it is not there
CONFIG_FILE = os.path.join(DATA, "config.json")
lock = threading.Lock()


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            value = json.load(f)
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def count_visit():
    with lock:
        count = read_json(COUNT_FILE).get("count", 0) + 1
        # write beside it and swap: a power cut never leaves half a file
        with open(COUNT_FILE + ".new", "w", encoding="utf-8") as f:
            json.dump({"count": count}, f)
        os.replace(COUNT_FILE + ".new", COUNT_FILE)
        return count


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def answer(self, code, kind, data):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/":
            with open(os.path.join(HERE, "index.html"), "rb") as f:
                self.answer(200, "text/html; charset=utf-8", f.read())
        elif self.path == "/api/visit":
            # the same default as in schema.json
            title = read_json(CONFIG_FILE).get("title") or "My app works"
            self.answer(200, "application/json", json.dumps({"title": title, "count": count_visit()}).encode())
        else:
            self.answer(404, "text/plain", b"not found")


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
