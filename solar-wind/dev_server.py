#!/usr/bin/env python3
"""本地静态服务 + 同源开发代理.

浏览器从 localhost 直连 https://solar.dev.starintell-insight.com 会被跨域拦住.
本仓库没有现成的反向代理, 这里也不是对方的 relay, 只在开发时把
/solar-api/* 原样转到说明文档里的 solar 源站.

密钥:
- 浏览器 getApiKey() 放进请求头 x-api-key 时, 代理原样转发;
- 请求没有该头, 且进程环境变量 SOLAR_API_KEY 有值时, 由代理补上;
- 两种方式都不要把密钥写进仓库.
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
API_KEY = os.environ.get("SOLAR_API_KEY", "")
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
            self._proxy()
            return
        super().do_GET()

    def _health(self):
        body = json.dumps(
            {
                "ok": True,
                "proxy": True,
                "upstream": SOLAR_ORIGIN,
                "keyFromEnv": bool(API_KEY),
            },
            ensure_ascii=False,
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _proxy(self):
        if any(char in self.path for char in "\r\n "):
            self.send_error(400, "bad proxy path")
            return
        rest = self.path[len("/solar-api") :]
        if not rest.startswith("/"):
            rest = "/" + rest
        upstream = SOLAR_ORIGIN + rest
        headers = {"Accept": self.headers.get("Accept", "application/json")}
        incoming = self.headers.get("x-api-key")
        key = incoming or API_KEY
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
                {"error": "upstream_unreachable", "detail": str(error.reason), "upstream": SOLAR_ORIGIN},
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
    print("x-api-key: from the browser when getApiKey() is set, otherwise SOLAR_API_KEY")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
