#!/usr/bin/env python3
"""Local HTTP server for the read-only Kite + NSE + US Market Heatmap Dashboard.

Usage:
  python3 scripts/server.py            # serves on http://127.0.0.1:8765
  python3 scripts/server.py --port 8765
"""

from __future__ import annotations

import argparse
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from kite_nse_dashboard.data_service import (
    fetch_global_cues,
    fetch_nifty_heatmap,
    fetch_portfolio,
    fetch_us_heatmap,
)

DASHBOARD_HTML = ROOT / "dashboard" / "index.html"


class DashboardHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write(f"[dashboard] {self.address_string()} - {fmt % args}\n")

    def _send_json(self, payload: object, status: int = 200) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, path: Path) -> None:
        if not path.exists():
            self.send_error(404, "dashboard/index.html not found")
            return
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)

        if parsed.path in ("/", "/index.html"):
            self._send_html(DASHBOARD_HTML)
            return

        routes = {
            "/api/portfolio": lambda: fetch_portfolio(use_cache_only=qs.get("cached", ["0"])[0] == "1"),
            "/api/nifty-heatmap": fetch_nifty_heatmap,
            "/api/us-heatmap": fetch_us_heatmap,
            "/api/global-cues": fetch_global_cues,
        }
        handler = routes.get(parsed.path)
        if handler:
            try:
                self._send_json(handler())
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=500)
            return

        self.send_error(404, "Not found")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run local read-only Kite + NSE + US Heatmap dashboard")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()

    print(f"Serving Kite & Market Heatmap Dashboard at http://{args.host}:{args.port}")
    server = ThreadingHTTPServer((args.host, args.port), DashboardHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down dashboard server.")


if __name__ == "__main__":
    main()
