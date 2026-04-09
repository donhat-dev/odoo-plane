"""Runtime helpers for Docker Compose-backed instances."""

from __future__ import annotations

import json
import subprocess


class DockerComposeRunner:
    """Small wrapper around docker compose subprocess calls."""

    def inspect(self, definition) -> dict[str, object]:  # noqa: ANN001
        result = subprocess.run(
            [
                "docker",
                "compose",
                "-f",
                definition.compose_file,
                "ps",
                "--format",
                "json",
            ],
            cwd=definition.working_dir,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            return {
                "state": "unknown",
                "containers": [],
                "inspect_error": (result.stderr or result.stdout or "").strip(),
            }

        content = (result.stdout or "").strip()
        if not content:
            return {"state": "stopped", "containers": [], "inspect_error": ""}

        if content.startswith("["):
            rows = json.loads(content)
        else:
            rows = [json.loads(line) for line in content.splitlines() if line.strip()]
        states = [str(row.get("State") or row.get("Status") or "").lower() for row in rows]
        if any("running" in state for state in states):
            state = "idle"
        elif any(state for state in states):
            state = states[0]
        else:
            state = "stopped"
        return {"state": state, "containers": rows, "inspect_error": ""}

    def action(self, definition, action: str):  # noqa: ANN001
        command = ["docker", "compose", "-f", definition.compose_file]
        if action == "up":
            command.extend(["up", "-d"])
        elif action == "down":
            command.append("down")
        elif action == "restart":
            command.append("restart")
        else:
            raise ValueError(f"Unsupported action: {action}")

        result = subprocess.run(
            command,
            cwd=definition.working_dir,
            capture_output=True,
            text=True,
            check=False,
        )
        return type(
            "ComposeActionResult",
            (),
            {
                "ok": result.returncode == 0,
                "command": command,
                "returncode": result.returncode,
                "stdout": (result.stdout or "").strip(),
                "stderr": (result.stderr or "").strip(),
            },
        )()
