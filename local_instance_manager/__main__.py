"""CLI entrypoints for the local instance manager."""

from __future__ import annotations

import argparse
from pathlib import Path

from .config import default_config_path
from .manager import InstanceManager
from .mcp_stdio import event_loop
from .service import build_server


ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = default_config_path(ROOT_DIR)
DEFAULT_STATE = ROOT_DIR / ".instance-manager" / "state.db"


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI parser."""

    parser = argparse.ArgumentParser(description="Local Odoo instance manager")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG, help="Path to instances.json")
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE, help="Path to persistent SQLite state DB")
    subparsers = parser.add_subparsers(dest="command", required=True)

    serve_parser = subparsers.add_parser("serve", help="Run the local HTTP service")
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8765)

    subparsers.add_parser("mcp", help="Run the stdio MCP bridge")
    return parser


def main() -> None:
    """Dispatch CLI commands."""

    parser = build_parser()
    args = parser.parse_args()
    if args.command == "serve":
        server = build_server(host=args.host, port=args.port, config=str(args.config), state=str(args.state))
        print(f"Local Odoo Instance Manager running at http://{args.host}:{args.port}")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
        return

    manager = InstanceManager(config_path=args.config, state_path=args.state, root_dir=ROOT_DIR)
    event_loop(manager)


if __name__ == "__main__":
    main()
