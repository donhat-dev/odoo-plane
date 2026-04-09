"""End-to-end smoke tests for the first-running local instance manager PoC."""

from __future__ import annotations

import json
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import unittest
from pathlib import Path
from uuid import uuid4


WORKSPACE_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE_TMP = WORKSPACE_ROOT / ".tmp_test_local_instance_manager_e2e"


def make_case_dir() -> Path:
    """Create a writable temp case directory inside the workspace."""

    WORKSPACE_TMP.mkdir(exist_ok=True)
    case_dir = WORKSPACE_TMP / f"case_{uuid4().hex}"
    case_dir.mkdir()
    return case_dir


def reserve_port() -> int:
    """Reserve a localhost port for a short-lived subprocess."""

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        return sock.getsockname()[1]


def read_framed_message(stream) -> dict:
    """Read one MCP framed JSON message."""

    headers: dict[str, str] = {}
    while True:
        line = stream.readline()
        if not line:
            raise RuntimeError("unexpected EOF while reading MCP headers")
        if line in (b"\r\n", b"\n"):
            break
        key, _, value = line.decode("utf-8").partition(":")
        headers[key.strip().lower()] = value.strip()
    length = int(headers["content-length"])
    payload = stream.read(length)
    return json.loads(payload.decode("utf-8"))


class LocalInstanceManagerE2ETests(unittest.TestCase):
    """Process-level smoke tests for the local service and MCP bridge."""

    def setUp(self) -> None:
        self.case_dir = make_case_dir()
        self.addCleanup(lambda: shutil.rmtree(self.case_dir, ignore_errors=True))
        self.config_path = self.case_dir / "instances.json"
        self.state_path = self.case_dir / "state.db"
        self.compose_path = self.case_dir / "docker-compose.yml"
        self.compose_path.write_text("services: {}\n", encoding="utf-8")
        self.config_path.write_text(
            json.dumps(
                {
                    "instances": [
                        {
                            "id": "demo",
                            "name": "demo",
                            "compose_file": "./docker-compose.yml",
                            "working_dir": ".",
                            "tags": ["workflow_automation_builder"],
                            "repo_paths": {
                                "workflow_automation_builder": str(WORKSPACE_ROOT),
                            },
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )

    def test_service_first_run_health_instances_and_match(self) -> None:
        port = reserve_port()
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "local_instance_manager",
                "--config",
                str(self.config_path),
                "--state",
                str(self.state_path),
                "serve",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            cwd=str(WORKSPACE_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(self._terminate_process, process)

        base_url = f"http://127.0.0.1:{port}"
        self._wait_for_http(base_url + "/api/health")

        with urllib.request.urlopen(base_url + "/api/health") as response:
            health = json.load(response)
        with urllib.request.urlopen(base_url + "/api/instances") as response:
            instances_payload = json.load(response)
        with urllib.request.urlopen(base_url + "/api/match?tag=workflow_automation_builder") as response:
            match_payload = json.load(response)

        self.assertEqual(health["status"], "ok")
        self.assertEqual(len(instances_payload["instances"]), 1)
        self.assertEqual(instances_payload["instances"][0]["id"], "demo")
        self.assertEqual(len(match_payload["matches"]), 1)
        self.assertEqual(match_payload["matches"][0]["id"], "demo")

    def test_mcp_first_run_initialize_list_and_match(self) -> None:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "local_instance_manager",
                "--config",
                str(self.config_path),
                "--state",
                str(self.state_path),
                "mcp",
            ],
            cwd=str(WORKSPACE_ROOT),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.addCleanup(self._terminate_process, process)

        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "match_instances",
                    "arguments": {"tag": "workflow_automation_builder"},
                },
            },
        ]

        for request in requests:
            payload = json.dumps(request).encode("utf-8")
            process.stdin.write(f"Content-Length: {len(payload)}\r\n\r\n".encode("utf-8"))
            process.stdin.write(payload)
            process.stdin.flush()

        initialize_response = read_framed_message(process.stdout)
        tools_response = read_framed_message(process.stdout)
        match_response = read_framed_message(process.stdout)

        self.assertEqual(
            initialize_response["result"]["serverInfo"]["name"],
            "local-odoo-instance-manager",
        )
        tool_names = [tool["name"] for tool in tools_response["result"]["tools"]]
        self.assertIn("match_instances", tool_names)
        match_payload = match_response["result"]["structuredContent"]
        self.assertEqual(len(match_payload), 1)
        self.assertEqual(match_payload[0]["id"], "demo")

    def _wait_for_http(self, url: str, timeout_seconds: float = 10.0) -> None:
        """Poll until the HTTP endpoint responds."""

        deadline = time.time() + timeout_seconds
        last_error: Exception | None = None
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(url) as response:
                    if response.status == 200:
                        return
            except Exception as error:  # noqa: BLE001
                last_error = error
                time.sleep(0.2)
        raise AssertionError(f"service did not start in time: {last_error}")

    def _terminate_process(self, process: subprocess.Popen) -> None:
        """Stop a spawned subprocess if it is still running."""

        if process.poll() is not None:
            self._close_process_streams(process)
            return
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        finally:
            self._close_process_streams(process)

    def _close_process_streams(self, process: subprocess.Popen) -> None:
        """Close any subprocess stdio handles to avoid ResourceWarnings."""

        for stream_name in ("stdin", "stdout", "stderr"):
            stream = getattr(process, stream_name)
            if stream:
                stream.close()


if __name__ == "__main__":
    unittest.main()
