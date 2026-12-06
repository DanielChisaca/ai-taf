"""Proxy inverso que registra el tráfico HTTP hacia el servicio bajo prueba (RF4).

Todas las herramientas (AI-TAF y EvoMaster) envían sus peticiones a través del proxy, de modo
que la cobertura de la especificación y los fallos 5xx se miden igual para todas.
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

TEST_HEADER = "x-aitaf-test"
HOP_BY_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
              "transfer-encoding", "upgrade", "content-length", "content-encoding", "host"}


class TrafficProxy:
    def __init__(self, upstream: str, log_path: Path, host: str = "127.0.0.1", port: int = 0):
        self.upstream = upstream.rstrip("/")
        self.log_path = Path(log_path)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._client = httpx.Client(timeout=60, follow_redirects=False)
        proxy = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):  # silencio en consola
                pass

            def _handle(self):
                length = int(self.headers.get("content-length") or 0)
                body = self.rfile.read(length) if length else b""
                headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP and k.lower() != TEST_HEADER}
                test = self.headers.get(TEST_HEADER, "")
                t0 = time.time()
                try:
                    r = proxy._client.request(self.command, proxy.upstream + self.path, content=body, headers=headers)
                    status, content, rheaders = r.status_code, r.content, r.headers
                except httpx.HTTPError as e:
                    status, content, rheaders = 599, f"proxy error: {e}".encode(), {}
                proxy._record({"t": t0, "ms": round((time.time() - t0) * 1000, 1), "method": self.command,
                               "path": self.path, "status": status, "test": test,
                               "body_excerpt": content[:300].decode("utf-8", "replace") if status >= 500 else ""})
                self.send_response(status)
                for k, v in rheaders.items():
                    if k.lower() not in HOP_BY_HOP:
                        self.send_header(k, v)
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(content)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = _handle

        self._server = ThreadingHTTPServer((host, port), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    @property
    def port(self) -> int:
        return self._server.server_address[1]

    def _record(self, rec: dict) -> None:
        with self._lock, self.log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def start(self) -> "TrafficProxy":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._client.close()

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()


def read_traffic(path: Path, since_line: int = 0) -> list[dict]:
    path = Path(path)
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for i, line in enumerate(f) if i >= since_line and line.strip()]
