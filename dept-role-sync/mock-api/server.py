"""Fake department API, shaped like the real one:

    GET /api/v1/departments/all?pageIndex=0&pageSize=100   (header x-api-key)
    -> {"success": true, "message": "...", "data": {"currentPage": 0,
        "totalItems": N, "totalPages": P, "results": [...]}}

departments.json is a plain list of departments, re-read on every request,
so editing it simulates the upstream system renaming a department."""
import json
import math
import os
import ssl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

DATA_FILE = os.environ.get("DATA_FILE", "/data/departments.json")
API_KEY = os.environ.get("API_KEY", "")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlsplit(self.path)
        if url.path.rstrip("/") == "/health":
            return self._send(200, {"status": "ok"})
        if url.path.rstrip("/") != "/api/v1/departments/all":
            return self._send(404, {"success": False, "message": "not found"})
        if API_KEY and self.headers.get("x-api-key") != API_KEY:
            return self._send(401, {"success": False, "message": "unauthorized"})
        query = parse_qs(url.query)
        page = int(query.get("pageIndex", ["0"])[0])
        size = int(query.get("pageSize", ["10"])[0])
        with open(DATA_FILE, encoding="utf-8") as f:
            departments = json.load(f)
        return self._send(200, {"success": True, "message": "Thành công", "data": {
            "currentPage": page,
            "totalItems": len(departments),
            "totalPages": math.ceil(len(departments) / size),
            "results": departments[page * size:(page + 1) * size],
        }})

    def _send(self, status, body):
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8000"))), Handler)
    # Optional HTTPS, for testing the sync job's TLS options.
    if os.environ.get("TLS_CERT"):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(os.environ["TLS_CERT"], os.environ["TLS_KEY"])
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
    server.serve_forever()
