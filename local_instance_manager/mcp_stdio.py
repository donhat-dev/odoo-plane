"""Minimal MCP stdio bridge for the local instance manager."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .config import default_config_path
from .manager import InstanceManager


def _read_message() -> dict[str, Any] | None:
    headers: dict[str, str] = {}
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            return None
        if line in {b"\r\n", b"\n"}:
            break
        key, _, value = line.decode("utf-8").partition(":")
        headers[key.strip().lower()] = value.strip()
    length = int(headers.get("content-length", "0"))
    if length <= 0:
        return None
    return json.loads(sys.stdin.buffer.read(length).decode("utf-8"))


def _write_message(payload: dict[str, Any]) -> None:
    body = json.dumps(payload).encode("utf-8")
    sys.stdout.buffer.write(f"Content-Length: {len(body)}\r\n\r\n".encode("utf-8"))
    sys.stdout.buffer.write(body)
    sys.stdout.buffer.flush()


def _tools() -> list[dict[str, Any]]:
    return [
        {
            "name": "list_instances",
            "description": "List managed local Odoo instances.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        },
        {
            "name": "get_instance",
            "description": "Get one instance by id.",
            "inputSchema": {
                "type": "object",
                "properties": {"instance_id": {"type": "string"}},
                "required": ["instance_id"],
                "additionalProperties": False,
            },
        },
        {
            "name": "match_instances",
            "description": "Find reusable instances for a repo tag and optional exact commit.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "tag": {"type": "string"},
                    "commit": {"type": "string"},
                },
                "required": ["tag"],
                "additionalProperties": False,
            },
        },
        {
            "name": "acquire_lock",
            "description": "Acquire or queue a FIFO lock for an instance.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "instance_id": {"type": "string"},
                    "holder": {"type": "string"},
                    "operation": {"type": "string"},
                },
                "required": ["instance_id", "holder"],
                "additionalProperties": False,
            },
        },
        {
            "name": "release_lock",
            "description": "Release a held lock for an instance.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "instance_id": {"type": "string"},
                    "holder": {"type": "string"},
                    "force": {"type": "boolean"},
                },
                "required": ["instance_id", "holder"],
                "additionalProperties": False,
            },
        },
        {
            "name": "instance_action",
            "description": "Run a thin lifecycle action (up/down/restart).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "instance_id": {"type": "string"},
                    "holder": {"type": "string"},
                    "action": {"type": "string", "enum": ["up", "down", "restart"]},
                    "force": {"type": "boolean"},
                },
                "required": ["instance_id", "action"],
                "additionalProperties": False,
            },
        },
    ]


def _tool_result(payload: object) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
        "structuredContent": payload,
    }


def event_loop(manager: InstanceManager) -> None:
    """Run the MCP request loop."""

    while True:
        message = _read_message()
        if message is None:
            return
        request_id = message.get("id")
        method = message.get("method")
        params = message.get("params", {})
        try:
            if method == "initialize":
                _write_message(
                    {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "result": {
                            "protocolVersion": "2024-11-05",
                            "capabilities": {"tools": {}},
                            "serverInfo": {"name": "local-odoo-instance-manager", "version": "0.1.0"},
                        },
                    }
                )
                continue
            if method == "notifications/initialized":
                continue
            if method == "tools/list":
                _write_message({"jsonrpc": "2.0", "id": request_id, "result": {"tools": _tools()}})
                continue
            if method == "tools/call":
                name = str(params.get("name"))
                arguments = dict(params.get("arguments", {}))
                if name == "list_instances":
                    payload = manager.list_instances()
                elif name == "get_instance":
                    payload = manager.get_instance(str(arguments["instance_id"]))
                elif name == "match_instances":
                    payload = manager.match_instances(str(arguments["tag"]), commit=arguments.get("commit"))
                elif name == "acquire_lock":
                    payload = manager.acquire_lock(str(arguments["instance_id"]), str(arguments["holder"]), str(arguments.get("operation") or "inspect"))
                elif name == "release_lock":
                    payload = manager.release_lock(str(arguments["instance_id"]), str(arguments["holder"]), force=bool(arguments.get("force", False)))
                elif name == "instance_action":
                    payload = manager.run_action(str(arguments["instance_id"]), str(arguments["action"]), holder=str(arguments.get("holder") or "mcp"), force=bool(arguments.get("force", False)))
                else:
                    raise ValueError(f"Unknown tool: {name}")
                _write_message({"jsonrpc": "2.0", "id": request_id, "result": _tool_result(payload)})
                continue
            _write_message({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": f"Method not found: {method}"}})
        except Exception as error:  # noqa: BLE001
            _write_message({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32000, "message": str(error)}})


def main() -> None:
    """Run the MCP bridge."""

    parser = argparse.ArgumentParser(description="Run the local instance manager MCP bridge over stdio.")
    root_dir = Path(__file__).resolve().parent.parent
    parser.add_argument("--config", default=str(default_config_path(root_dir)))
    parser.add_argument("--state", default=str(root_dir / ".instance-manager" / "state.db"))
    args = parser.parse_args()

    manager = InstanceManager(config_path=args.config, state_path=args.state, root_dir=root_dir)
    event_loop(manager)


if __name__ == "__main__":
    main()
