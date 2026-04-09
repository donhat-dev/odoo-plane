"""HTTP API for the local instance manager."""

from __future__ import annotations

import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .manager import InstanceManager


UI_DIR = Path(__file__).resolve().parent / "ui"


def create_server(host: str, port: int, manager: InstanceManager) -> ThreadingHTTPServer:
    """Create an HTTP server bound to a manager instance."""

    class RequestHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path in {"/", "/index.html"}:
                return self._send_file(UI_DIR / "index.html", "text/html; charset=utf-8")
            if parsed.path == "/app.js":
                return self._send_file(UI_DIR / "app.js", "application/javascript; charset=utf-8")
            if parsed.path == "/styles.css":
                return self._send_file(UI_DIR / "styles.css", "text/css; charset=utf-8")
            if parsed.path == "/api/health":
                return self._send_json({"status": "ok"})
            if parsed.path == "/api/instances":
                items = manager.list_instances()
                return self._send_json({"instances": items, "items": items})
            if parsed.path == "/api/match":
                params = parse_qs(parsed.query)
                tag = params.get("tag", [None])[0]
                commit = params.get("commit", [None])[0]
                if not tag:
                    return self._send_json({"error": "tag is required"}, status=HTTPStatus.BAD_REQUEST)
                matches = manager.match_instances(tag, commit=commit)
                return self._send_json({"matches": matches, "items": matches})
            if parsed.path.startswith("/api/instances/"):
                instance_id = parsed.path.split("/")[3]
                try:
                    item = manager.get_instance(instance_id)
                except KeyError as error:
                    return self._send_json({"error": str(error)}, status=HTTPStatus.NOT_FOUND)
                return self._send_json({"instance": item, "item": item, **item})
            return self._send_json({"error": "not-found"}, status=HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            payload = self._read_json()
            if not parsed.path.startswith("/api/instances/"):
                return self._send_json({"error": "not-found"}, status=HTTPStatus.NOT_FOUND)
            instance_id = parsed.path.split("/")[3]
            try:
                if parsed.path.endswith("/lock/acquire"):
                    return self._send_json(
                        manager.acquire_lock(instance_id, str(payload.get("holder") or "anonymous"), str(payload.get("operation") or "inspect"))
                    )
                if parsed.path.endswith("/lock/release"):
                    return self._send_json(
                        manager.release_lock(instance_id, str(payload.get("holder") or "anonymous"), force=bool(payload.get("force", False)))
                    )
                if "/actions/" in parsed.path:
                    action = parsed.path.rsplit("/", 1)[-1]
                    return self._send_json(
                        manager.run_action(instance_id, action, holder=str(payload.get("holder") or "manual-ui"), force=bool(payload.get("force", False)))
                    )
            except (KeyError, RuntimeError, ValueError) as error:
                return self._send_json({"error": str(error)}, status=HTTPStatus.BAD_REQUEST)
            return self._send_json({"error": "not-found"}, status=HTTPStatus.NOT_FOUND)

        def log_message(self, format: str, *args) -> None:  # noqa: A003
            return

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8"))

        def _send_json(self, payload: object, status: int = HTTPStatus.OK) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_file(self, path: Path, content_type: str) -> None:
            body = path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return ThreadingHTTPServer((host, port), RequestHandler)
