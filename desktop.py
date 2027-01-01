"""Serve the football workbench, offline OCR and local production on this PC."""

import argparse
import json
import os
import re
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

from production import Invalid, Production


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

    def allowed(self):
        host, port = self.server.server_address
        return (self.headers.get("Host") == f"{host}:{port}"
                and self.headers.get('Origin', f'http://{host}:{port}') == f'http://{host}:{port}'
                and self.headers.get('Sec-Fetch-Site') in (None, 'same-origin', 'none'))

    def reply(self, status, obj):
        data = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(data)

    def do_POST(self):
        if (not self.allowed() or not self.headers.get('Origin')
                or self.headers.get('X-Workbench') != 'reel'):
            return self.reply(403, {'error': '请从本机工作台提交。'})
        match = re.fullmatch(r'/api/jobs(?:/([a-f0-9]{32})/(source|confirm|retry))?', self.path)
        if not match:
            return self.reply(404, {'error': '制作地址不存在。'})
        key, action = match.groups()
        jobs = self.server.jobs
        try:
            size = int(self.headers.get('Content-Length', '-1'))
            content = self.headers.get_content_type()
            if action == 'source':
                if content != 'application/octet-stream':
                    raise Invalid('请选择视频文件。')
                self.connection.settimeout(90)
                job = jobs.upload(key, self.rfile, size)
            else:
                if not 0 < size <= 65536 or content != 'application/json':
                    raise Invalid('制作单格式或大小异常。')
                body = json.loads(self.rfile.read(size))
                if not isinstance(body, dict):
                    raise Invalid('制作单需要包含球员和素材信息。')
                if action == 'confirm':
                    if not isinstance(body.get('cuts'), list):
                        raise Invalid('请提供已核对的回合。')
                    job = jobs.resume(key, body['cuts'])
                elif action == 'retry':
                    job = jobs.resume(key)
                else:
                    job = jobs.create(body)
        except Invalid as exc:
            return self.reply(400, {'error': str(exc)})
        except KeyError:
            return self.reply(404, {'error': '找不到制作任务，请刷新。'})
        except (ValueError, RecursionError):
            return self.reply(400, {'error': '无法读取制作单，请重新填写。'})
        except OSError:
            return self.reply(500, {'error': '无法保存素材或任务，请检查磁盘空间和文件权限。'})
        self.reply(200, job)

    def send_video(self, key, kind, download):
        try:
            path = self.server.jobs.media(key, kind)
            f = path.open('rb')
        except (KeyError, OSError):
            return self.send_error(404)
        with f:
            size = os.fstat(f.fileno()).st_size
            start, end = 0, size - 1
            requested = self.headers.get('Range')
            if requested:
                match = re.fullmatch(r'bytes=([0-9]{0,18})-([0-9]{0,18})', requested)
                if match and match[1]:
                    start = int(match[1])
                    if match[2]:
                        end = min(end, int(match[2]))
                elif match and match[2]:
                    start = max(0, size - int(match[2]))
                else:
                    start = size
                if start > end:
                    self.send_response(416)
                    self.send_header('Content-Range', f'bytes */{size}')
                    self.end_headers()
                    return
            self.send_response(206 if requested else 200)
            self.send_header('Accept-Ranges', 'bytes')
            self.send_header('Content-Type', 'video/webm' if path.suffix.lower() == '.webm' else 'video/mp4')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
            self.send_header('Cache-Control', 'private, no-store')
            if requested:
                self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
            if download:
                label = '集锦' if kind == 'final' else '原声'
                name = re.sub(r'[^\w-]', '_', self.server.jobs.jobs[key]['name'])
                filename = quote(f'{name}-{label}-{key[:6]}.mp4')
                self.send_header('Content-Disposition', f"attachment; filename*=UTF-8''{filename}")
            remaining = end - start + 1
            self.send_header('Content-Length', str(remaining))
            self.end_headers()
            if self.command == 'GET':
                f.seek(start)
                try:
                    while remaining:
                        chunk = f.read(min(remaining, 512 * 1024))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
                except ConnectionError:
                    pass  # Browser aborted or sought to a different position.

    def do_HEAD(self):
        host, port = self.server.server_address
        if self.headers.get('Host') != f'{host}:{port}' or (self.path not in FILES and not self.allowed()):
            self.send_error(403)
            return
        if self.path == '/api/jobs':
            return self.reply(200, {'jobs': self.server.jobs.list()})
        media = re.fullmatch(r'/api/jobs/([a-f0-9]{32})/(final|original|source)\.mp4(\?download=1)?', self.path)
        if media and not (media[2] == 'source' and media[3]):
            return self.send_video(*media.groups())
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
        server.jobs = Production()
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
