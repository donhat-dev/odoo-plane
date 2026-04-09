"""Tests for the local instance manager."""

from __future__ import annotations

import json
import os
import shutil
import threading
import unittest
import urllib.request
from pathlib import Path
from uuid import uuid4

from local_instance_manager.api import create_server
from local_instance_manager.config import load_instances
from local_instance_manager.manager import InstanceManager


WORKSPACE_TMP = Path(__file__).resolve().parents[1] / ".tmp_test_local_instance_manager"


def make_case_dir() -> Path:
    WORKSPACE_TMP.mkdir(exist_ok=True)
    case_dir = WORKSPACE_TMP / f"case_{uuid4().hex}"
    case_dir.mkdir()
    return case_dir


class FakeComposeRunner:
    def __init__(self):
        self.actions = []

    def inspect(self, definition):
        return {
            "state": "idle",
            "containers": [{"Service": "odoo", "State": "running"}],
            "inspect_error": "",
        }

    def action(self, definition, action):
        self.actions.append((definition.name, action))
        return type(
            "ActionResult",
            (),
            {
                "ok": True,
                "command": ["docker", "compose", action],
                "returncode": 0,
                "stdout": f"{action} ok",
                "stderr": "",
            },
        )()


class ConfigLoaderTests(unittest.TestCase):
    def test_load_instances_resolves_env_and_relative_paths(self):
        case_dir = make_case_dir()
        self.addCleanup(lambda: shutil.rmtree(case_dir, ignore_errors=True))
        config_path = case_dir / "instances.json"
        repo_dir = case_dir / "repo"
        repo_dir.mkdir()
        external_dir = case_dir / "external"
        external_dir.mkdir()
        os.environ["LIM_EXTERNAL_REPO"] = str(external_dir)
        config_path.write_text(
            json.dumps(
                {
                    "instances": [
                        {
                            "name": "demo",
                            "compose_file": "./docker-compose.yml",
                            "working_dir": ".",
                            "tags": ["demo", "demo"],
                            "repo_paths": {
                                "demo": "./repo",
                                "external": "${LIM_EXTERNAL_REPO}",
                            },
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        instances = load_instances(str(config_path))
        self.assertEqual(len(instances), 1)
        self.assertEqual(instances[0].tags, ["demo", "external"])
        self.assertTrue(instances[0].compose_file.endswith("docker-compose.yml"))
        self.assertEqual(instances[0].repo_paths["external"], str(external_dir.resolve()))


class InstanceManagerTests(unittest.TestCase):
    def make_manager(self):
        root = make_case_dir()
        self.addCleanup(lambda: shutil.rmtree(root, ignore_errors=True))
        config_path = root / "instances.json"
        state_path = root / "state.db"
        config_path.write_text(
            json.dumps(
                {
                    "instances": [
                        {
                            "name": "demo",
                            "compose_file": "./docker-compose.yml",
                            "working_dir": ".",
                            "tags": ["workflow_automation", "hrm-odoo"],
                            "repo_paths": {
                                "workflow_automation": ".",
                                "hrm-odoo": "./hrm",
                            },
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        (root / "hrm").mkdir()
        commits = {
            str(root.resolve()): "abcd",
            str((root / "hrm").resolve()): "efgh",
        }
        runner = FakeComposeRunner()
        manager = InstanceManager(
            config_path=str(config_path),
            state_path=str(state_path),
            compose_runner=runner,
            commit_resolver=lambda path: commits.get(str(Path(path).resolve())),
        )
        return manager, runner

    def test_list_instances_contains_metadata_and_lock(self):
        manager, _runner = self.make_manager()
        payload = manager.list_instances()[0]
        self.assertEqual(payload["state"], "idle")
        self.assertEqual(payload["metadata"]["commit"]["workflow_automation"], "abcd")
        self.assertEqual(payload["lock"], "free")

    def test_fifo_lock_behaviour(self):
        manager, _runner = self.make_manager()
        first = manager.acquire_lock("demo", "agent-a")
        second = manager.acquire_lock("demo", "agent-b")
        self.assertEqual(first["holder"], "agent-a")
        self.assertEqual(second["queue"], ["agent-b"])
        released = manager.release_lock("demo", "agent-a")
        self.assertEqual(released["holder"], "agent-b")
        self.assertEqual(released["lock"], "hold")

    def test_fifo_lock_behaviour_across_manager_instances(self):
        manager, runner = self.make_manager()
        second_manager = InstanceManager(
            config_path=manager.config_path,
            state_path=manager.state_path,
            compose_runner=runner,
            commit_resolver=manager.commit_resolver,
        )
        manager.acquire_lock("demo", "agent-a", operation="upgrade")
        queued = second_manager.acquire_lock("demo", "agent-b", operation="inspect")
        self.assertEqual(queued["holder"], "agent-a")
        self.assertEqual(queued["queue"], ["agent-b"])
        promoted = manager.release_lock("demo", "agent-a")
        self.assertEqual(promoted["holder"], "agent-b")
        self.assertEqual(promoted["state"], "inspect")

    def test_match_instances_prefers_exact_commit(self):
        manager, _runner = self.make_manager()
        matches = manager.match_instances("workflow_automation", "abcd")
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["name"], "demo")

    def test_run_action_delegates_to_compose_runner(self):
        manager, runner = self.make_manager()
        result = manager.run_action("demo", "restart")
        self.assertTrue(result["ok"])
        self.assertEqual(runner.actions, [("demo", "restart")])
        self.assertEqual(result["instance"]["lock"], "free")

    def test_run_action_respects_existing_lock_owner(self):
        manager, _runner = self.make_manager()
        manager.acquire_lock("demo", "agent-a", operation="upgrade")
        with self.assertRaisesRegex(RuntimeError, "lock-held-by-other"):
            manager.run_action("demo", "restart", holder="agent-b")


class ApiTests(unittest.TestCase):
    def setUp(self):
        root = make_case_dir()
        self.addCleanup(lambda: shutil.rmtree(root, ignore_errors=True))
        config_path = root / "instances.json"
        state_path = root / "state.db"
        config_path.write_text(
            json.dumps(
                {
                    "instances": [
                        {
                            "name": "demo",
                            "compose_file": "./docker-compose.yml",
                            "working_dir": ".",
                            "tags": ["workflow_automation"],
                            "repo_paths": {"workflow_automation": "."},
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        manager = InstanceManager(
            config_path=str(config_path),
            state_path=str(state_path),
            compose_runner=FakeComposeRunner(),
            commit_resolver=lambda _path: "abcd",
        )
        self.server = create_server("127.0.0.1", 0, manager)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def test_health_endpoint(self):
        with urllib.request.urlopen(f"{self.base_url}/api/health") as response:
            payload = json.load(response)
        self.assertEqual(payload["status"], "ok")

    def test_instances_endpoint(self):
        with urllib.request.urlopen(f"{self.base_url}/api/instances") as response:
            payload = json.load(response)
        self.assertEqual(len(payload["instances"]), 1)
        self.assertEqual(payload["instances"][0]["metadata"]["commit"]["workflow_automation"], "abcd")

    def test_match_endpoint(self):
        with urllib.request.urlopen(f"{self.base_url}/api/match?tag=workflow_automation&commit=abcd") as response:
            payload = json.load(response)
        self.assertEqual(len(payload["matches"]), 1)
        self.assertEqual(payload["matches"][0]["name"], "demo")


if __name__ == "__main__":
    unittest.main()
