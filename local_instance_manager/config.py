"""Configuration loading for the local instance manager."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path

from .compose import parse_compose_volume_sources
from .git_metadata import find_repo_root


@dataclass(slots=True)
class InstanceDefinition:
    """Static definition of a managed Docker Compose-backed Odoo instance."""

    id: str
    name: str
    compose_file: str
    working_dir: str
    tags: list[str] = field(default_factory=list)
    repo_paths: dict[str, str] = field(default_factory=dict)
    service_name: str = "odoo"
    container_name: str | None = None


InstanceConfig = InstanceDefinition


@dataclass(slots=True)
class ManagerConfig:
    """Compatibility wrapper for callers that expect a config object."""

    instances: list[InstanceDefinition]


def _expand_value(value: str) -> str:
    return os.path.expandvars(value)


def _resolve_path(raw_value: str, base_dir: Path) -> str:
    expanded = Path(_expand_value(raw_value))
    if expanded.is_absolute():
        return str(expanded.resolve())
    return str((base_dir / expanded).resolve())


def _unique(values: list[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        ordered.append(value)
    return ordered


def _derive_repo_paths(item: dict, base_dir: Path, compose_file: str, working_dir: str) -> dict[str, str]:
    explicit_repo_paths = dict(item.get("repo_paths", {}))
    if explicit_repo_paths:
        return {
            key: _resolve_path(value, base_dir)
            for key, value in explicit_repo_paths.items()
        }

    repo_aliases = dict(item.get("repo_aliases", {}))
    derived_repo_paths: dict[str, str] = {}
    candidate_paths = [Path(working_dir), *parse_compose_volume_sources(Path(compose_file))]
    for candidate in candidate_paths:
        repo_root = find_repo_root(candidate)
        if repo_root is None:
            continue
        repo_name = repo_aliases.get(repo_root.name, repo_root.name)
        derived_repo_paths.setdefault(repo_name, str(repo_root.resolve()))
    return derived_repo_paths


def load_instances(config_path: str | Path) -> list[InstanceDefinition]:
    """Load instance definitions from JSON config."""

    path = Path(config_path).resolve()
    payload = json.loads(path.read_text(encoding="utf-8"))
    instances: list[InstanceDefinition] = []

    for item in payload.get("instances", []):
        compose_file = _resolve_path(item["compose_file"], path.parent)
        working_dir = _resolve_path(item.get("working_dir") or item.get("project_dir") or ".", path.parent)
        repo_paths = _derive_repo_paths(item, path.parent, compose_file, working_dir)
        tags = _unique([*list(item.get("tags", [])), *repo_paths.keys()])
        name = str(item["name"])
        instances.append(
            InstanceDefinition(
                id=str(item.get("id") or name),
                name=name,
                compose_file=compose_file,
                working_dir=working_dir,
                tags=tags,
                repo_paths=repo_paths,
                service_name=str(item.get("service_name") or "odoo"),
                container_name=item.get("container_name"),
            )
        )
    return instances


def load_config(config_path: str | Path) -> ManagerConfig:
    """Compatibility loader that returns a config object."""

    return ManagerConfig(instances=load_instances(config_path))


def default_config_path(root_dir: str | Path) -> Path:
    """Return the default config file path."""

    return (Path(root_dir).resolve() / "local_instance_manager" / "instances.json").resolve()
