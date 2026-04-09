"""HTTP service CLI for the local instance manager."""

from __future__ import annotations

import argparse
from pathlib import Path

from .api import create_server
from .config import default_config_path
from .manager import InstanceManager


def build_server(host: str = "127.0.0.1", port: int = 8765, config: str | None = None, state: str | None = None):
    """Build a configured HTTP server."""

    root_dir = Path(__file__).resolve().parent.parent
    default_state = root_dir / ".instance-manager" / "state.db"
    manager = InstanceManager(
        config_path=config or default_config_path(root_dir),
        state_path=state or default_state,
        root_dir=root_dir,
    )
    return create_server(host, port, manager)


def main() -> None:
    """Run the local instance manager HTTP service."""

    parser = argparse.ArgumentParser(description="Run the local Odoo instance manager HTTP service.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--config", default=None)
    parser.add_argument("--state", default=None, help="Path to persistent SQLite state DB")
    args = parser.parse_args()

    server = build_server(host=args.host, port=args.port, config=args.config, state=args.state)
    print(f"Local Odoo Instance Manager running at http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
