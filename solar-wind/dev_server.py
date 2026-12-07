#!/usr/bin/env python3
"""本地静态服务 + 同源开发代理.

浏览器从 localhost 直连源站会被跨域拦住.
本仓库没有现成的反向代理, 这里也不是对方的 relay.

/solar-api/* -> SOLAR_API_ORIGIN, 默认 https://solar.dev.starintell-insight.com
/grid-api/*  -> GRID_API_ORIGIN, 默认 https://power-grid-api.prod.starintell-insight.com

密钥:
- 光伏/风电: 浏览器 x-api-key, 否则 SOLAR_API_KEY. 只加在 /solar-api.
- 输电: 浏览器 x-api-key, 否则 GRID_API_KEY. 只加在 /grid-api.
- 不会把光伏密钥转给输电主机. 两种密钥都不要写进仓库.
"""

from __future__ import annotations

import json
import os
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
SOLAR_ORIGIN = os.environ.get("SOLAR_API_ORIGIN", "https://solar.dev.starintell-insight.com").rstrip("/")
GRID_ORIGIN = os.environ.get("GRID_API_ORIGIN", "https://power-grid-api.prod.starintell-insight.com").rstrip("/")
API_KEY = os.environ.get("SOLAR_API_KEY", "")
GRID_API_KEY = os.environ.get("GRID_API_KEY", "")
PORT = int(os.environ.get("PORT", "8000"))
HOST = os.environ.get("HOST", "127.0.0.1")


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/solar-wind-dev/health":
            self._health()
            return
        if path.startswith("/solar-api/") or path == "/solar-api":
            self._proxy("/solar-api", SOLAR_ORIGIN, API_KEY)
            return
        if path.startswith("/grid-api/") or path == "/grid-api":
            self._proxy("/grid-api", GRID_ORIGIN, GRID_API_KEY)
            return
        super().do_GET()

    def _health(self):
        body = json.dumps(
            {
                "ok": True,
                "proxy": True,
                "upstream": SOLAR_ORIGIN,
                "solarUpstream": SOLAR_ORIGIN,
                "gridUpstream": GRID_ORIGIN,
                "keyFromEnv": bool(API_KEY),
                "gridKeyFromEnv": bool(GRID_API_KEY),
            },
            ensure_ascii=False,
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _proxy(self, prefix, origin, env_key):
        if any(char in self.path for char in "\r\n "):
            self.send_error(400, "bad proxy path")
            return
        rest = self.path[len(prefix) :]
        if not rest.startswith("/"):
            rest = "/" + rest
        upstream = origin + rest
        headers = {"Accept": self.headers.get("Accept", "application/json")}
        incoming = self.headers.get("x-api-key")
        key = incoming or env_key
        if key:
            headers["x-api-key"] = key
        request = Request(upstream, headers=headers, method="GET")
        try:
            with urlopen(request, timeout=60) as response:
                body = response.read()
                status = getattr(response, "status", 200)
                content_type = response.headers.get("Content-Type", "application/json")
        except HTTPError as error:
            body = error.read()
            status = error.code
            content_type = error.headers.get("Content-Type", "application/json") if error.headers else "text/plain"
        except URLError as error:
            body = json.dumps(
                {"error": "upstream_unreachable", "detail": str(error.reason), "upstream": origin},
                ensure_ascii=False,
            ).encode("utf-8")
            status = 502
            content_type = "application/json; charset=utf-8"
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        # 只记请求行, 不记请求头, 避免把 x-api-key 打进日志.
        super().log_message(fmt, *args)


def main():
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"serving {ROOT}")
    print(f"open http://{HOST}:{PORT}/solar-wind/")
    print(f"proxy /solar-api -> {SOLAR_ORIGIN}")
    print(f"proxy /grid-api -> {GRID_ORIGIN}")
    print("solar x-api-key: browser header, otherwise SOLAR_API_KEY")
    print("grid x-api-key: browser header, otherwise GRID_API_KEY")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
