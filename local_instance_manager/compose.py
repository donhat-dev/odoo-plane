"""Helpers for inspecting Docker Compose manifests."""

from __future__ import annotations

import re
from pathlib import Path


_RELATIVE_PREFIXES = ("./", "../", ".\\", "..\\")


def _is_path_like(source: str) -> bool:
    return (
        source.startswith(_RELATIVE_PREFIXES)
        or source.startswith("/")
        or bool(re.match(r"^[A-Za-z]:[\\/]", source))
    )


def _split_volume_spec(spec: str) -> str | None:
    value = spec.strip().strip("'\"")
    if not value:
        return None

    if len(value) > 2 and value[1] == ":" and value[2] in ("\\", "/"):
        separator = value.find(":", 3)
        if separator == -1:
            return None
        source = value[:separator]
    else:
        separator = value.find(":")
        if separator == -1:
            return None
        source = value[:separator]

    if not _is_path_like(source):
        return None
    return source


def parse_compose_volume_sources(compose_file: Path) -> list[Path]:
    """Extract source paths from volume entries in a compose file."""

    sources: list[Path] = []
    lines = compose_file.read_text(encoding="utf-8").splitlines()
    active_indent: int | None = None

    for raw_line in lines:
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        indent = len(raw_line) - len(raw_line.lstrip(" "))
        if stripped == "volumes:":
            active_indent = indent
            continue

        if active_indent is None:
            continue

        if indent <= active_indent and not stripped.startswith("-"):
            active_indent = None
            continue

        if not stripped.startswith("- "):
            continue

        raw_source = _split_volume_spec(stripped[2:])
        if not raw_source:
            continue

        source_path = Path(raw_source)
        if not source_path.is_absolute():
            source_path = (compose_file.parent / source_path).resolve()
        else:
            source_path = source_path.resolve()
        sources.append(source_path)

    unique_paths: list[Path] = []
    seen: set[Path] = set()
    for path in sources:
        if path in seen:
            continue
        seen.add(path)
        unique_paths.append(path)
    return unique_paths

