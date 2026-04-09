# Local Instance Manager

Thin local control plane for Docker Compose based Odoo instances.

## Run the HTTP service

```bash
python -m local_instance_manager serve
```

Open `http://127.0.0.1:8765`.

## Run the MCP bridge

```bash
python -m local_instance_manager mcp
```

## Config

Default config lives in `local_instance_manager/instances.json`.

The service is intentionally thin:
- manual `up/down/restart` for users,
- metadata + lock state for agents,
- repo-specific execution remains agent-owned.

Lock state is stored in a local SQLite database so multiple manager processes can
serialize `acquire/release/action` writers through SQLite transactions instead of
relying on in-process memory or JSON file races.
