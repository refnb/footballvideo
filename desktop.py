"""Serve the football workbench and its offline OCR files on this PC."""

import argparse
import os
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


ADDRESS = ("127.0.0.1", 19443)
URL = f"http://{ADDRESS[0]}:{ADDRESS[1]}/#chat"
ROOT = Path(__file__).resolve().parent
FILES = {
    "/": ("workbench.html", "text/html; charset=utf-8"),
    "/ocr/tesseract.min.js": ("ocr/tesseract.min.js", "text/javascript"),
    "/ocr/worker.min.js": ("ocr/worker.min.js", "text/javascript"),
    "/ocr/tesseract-core-lstm.wasm.js": ("ocr/tesseract-core-lstm.wasm.js", "text/javascript"),
    "/ocr/chi_sim.traineddata.gz": ("ocr/chi_sim.traineddata.gz", "application/gzip"),
}


class LocalServer(ThreadingHTTPServer):
    # Windows allows a second listener on a busy port with SO_REUSEADDR.
    allow_reuse_address = False


class WorkbenchHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_HEAD(self):
        if self.headers.get("Host") != f"{ADDRESS[0]}:{ADDRESS[1]}":
            self.send_error(403)
            return
        if self.path not in FILES:
            self.send_error(404)
            return
        name, content_type = FILES[self.path]
        try:
            data = (ROOT / name).read_bytes()
        except OSError:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("X-Football-Workbench", "desktop")
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        if self.command == "GET":
            self.wfile.write(data)

    do_GET = do_HEAD


def workbench_running():
    connection = HTTPConnection(*ADDRESS, timeout=1)
    try:
        connection.request("HEAD", "/")
        response = connection.getresponse()
        return response.status == 200 and response.getheader("X-Football-Workbench") == "desktop"
    except (OSError, HTTPException):
        return False
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-open", action="store_true", help="Start without opening the browser")
    args = parser.parse_args()
    try:
        server = LocalServer(ADDRESS, WorkbenchHandler)
    except OSError:
        if not workbench_running():
            raise SystemExit("Cannot start the workbench on 127.0.0.1:19443. Check the port.")
        server = None

    print(URL, flush=True)
    if not args.no_open:
        try:
            os.startfile(URL)
        except OSError:
            print("Open the link above in Chrome or Edge.")
    if server is not None:
        with server:
            print("Keep this window open. Press Ctrl+C to stop.", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
