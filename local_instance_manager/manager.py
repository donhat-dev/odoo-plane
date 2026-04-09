"""Core manager for local Odoo instance discovery, metadata, and locking."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Callable

from .compose import parse_compose_volume_sources
from .config import InstanceDefinition, default_config_path, load_instances
from .docker_runtime import DockerComposeRunner
from .git_metadata import find_repo_root, read_git_commit
from .state_store import SqliteStateStore


class InstanceManager:
    """Source of truth for local instance discovery, metadata, locks, and thin lifecycle actions."""

    def __init__(
        self,
        config_path: str | Path | None = None,
        state_path: str | Path | None = None,
        compose_runner: object | None = None,
        commit_resolver: Callable[[str], str | None] | None = None,
        root_dir: str | Path | None = None,
    ) -> None:
        self.root_dir = Path(root_dir or Path(__file__).resolve().parent.parent).resolve()
        self.config_path = Path(config_path or default_config_path(self.root_dir)).resolve()
        self.state_path = Path(state_path or self.root_dir / ".instance-manager" / "state.db").resolve()
        self.compose_runner = compose_runner or DockerComposeRunner()
        self.commit_resolver = commit_resolver or self._default_commit_resolver
        self.state_store = SqliteStateStore(self.state_path)

    def list_instances(self) -> list[dict]:
        return [self._build_snapshot(instance) for instance in self._load_instances()]

    def get_instance(self, instance_id: str) -> dict:
        return self._build_snapshot(self._find_instance(instance_id))

    def match_instances(self, tag: str, commit: str | None = None) -> list[dict]:
        matches: list[dict] = []
        for snapshot in self.list_instances():
            if tag not in snapshot["tags"] and tag not in snapshot["metadata"]["commit"]:
                continue
            if commit and snapshot["metadata"]["commit"].get(tag) != commit:
                continue
            matches.append(snapshot)
        return matches

    def acquire_lock(self, instance_id: str, holder: str, operation: str = "inspect") -> dict:
        if not holder:
            raise ValueError("holder is required")
        self.state_store.acquire_lock(instance_id, holder, operation)
        return self.get_instance(instance_id)

    def release_lock(self, instance_id: str, holder: str, force: bool = False) -> dict:
        if not holder:
            raise ValueError("holder is required")
        self.state_store.release_lock(instance_id, holder, force=force)
        return self.get_instance(instance_id)

    def run_action(self, instance_id: str, action: str, holder: str = "manual-ui", force: bool = False) -> dict:
        claimed_here = self.state_store.claim_action(instance_id, holder, action, force=force)
        definition = self._find_instance(instance_id)
        result = None
        try:
            result = self.compose_runner.action(definition, action)
        finally:
            if claimed_here:
                self.state_store.release_lock(instance_id, holder, force=True)
        return {
            "ok": bool(getattr(result, "ok", False)),
            "action": action,
            "command": getattr(result, "command", []),
            "returncode": getattr(result, "returncode", 0),
            "stdout": getattr(result, "stdout", ""),
            "stderr": getattr(result, "stderr", ""),
            "instance": self.get_instance(instance_id),
        }

    def _load_instances(self) -> list[InstanceDefinition]:
        if self.config_path.exists():
            return load_instances(self.config_path)
        return [self._autodiscover_default_instance()]

    def _find_instance(self, instance_id: str) -> InstanceDefinition:
        for instance in self._load_instances():
            if instance.id == instance_id or instance.name == instance_id:
                return instance
        raise KeyError(f"Unknown instance: {instance_id}")

    def _autodiscover_default_instance(self) -> InstanceDefinition:
        compose_file = (self.root_dir / "docker-compose.yml").resolve()
        repo_paths: dict[str, str] = {self.root_dir.name: str(self.root_dir)}
        for source in parse_compose_volume_sources(compose_file):
            repo_root = find_repo_root(source)
            if repo_root is None:
                continue
            repo_paths.setdefault(repo_root.name, str(repo_root))
        tags = list(repo_paths.keys())
        return InstanceDefinition(
            id=self.root_dir.name,
            name=self.root_dir.name,
            compose_file=str(compose_file),
            working_dir=str(self.root_dir),
            tags=tags,
            repo_paths=repo_paths,
        )

    def _build_snapshot(self, instance: InstanceDefinition) -> dict:
        runtime = self.compose_runner.inspect(instance)
        lock_state = self.state_store.get_lock_state(instance.id)
        metadata = self._build_metadata(instance)
        state_label = str(lock_state.operation or runtime.get("state") or "unknown")
        return {
            "id": instance.id,
            "name": instance.name,
            "tags": list(instance.tags),
            "metadata": metadata,
            "state": state_label,
            "lock": lock_state.lock,
            "holder": lock_state.holder,
            "queue": list(lock_state.queue),
            "runtime": runtime,
            "runtime_status": runtime.get("state", "unknown"),
            "compose": {
                "file": instance.compose_file,
                "working_dir": instance.working_dir,
                "service_name": instance.service_name,
                "container_name": instance.container_name,
            },
            "compose_file": instance.compose_file,
            "project_dir": instance.working_dir,
        }

    def _build_metadata(self, instance: InstanceDefinition) -> dict:
        commits: dict[str, str | None] = {}
        repo_roots: dict[str, str] = {}
        hash_input: list[str] = []
        for tag, repo_path in instance.repo_paths.items():
            resolved = str(Path(repo_path).resolve())
            repo_roots[tag] = resolved
            commit = self.commit_resolver(resolved)
            commits[tag] = commit
            hash_input.append(f"{tag}:{commit or 'none'}:{resolved}")
        instance_hash = hashlib.sha1("|".join(sorted(hash_input)).encode("utf-8")).hexdigest()[:12]
        return {
            "commit": commits,
            "repo_paths": repo_roots,
            "instance_hash": instance_hash,
        }

    def _default_commit_resolver(self, repo_path: str) -> str | None:
        repo_root = find_repo_root(Path(repo_path)) or Path(repo_path)
        if not repo_root.exists():
            return None
        return read_git_commit(repo_root)
