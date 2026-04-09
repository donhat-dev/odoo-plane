# Local Instance Manager

## Goal

Provide a thin local control plane for Odoo Docker Compose instances so agents and users can share the same runtime context across repos and IDE sessions.

## What V1 includes

- Dedicated local Python service as the source of truth
- JSON API for instance discovery, metadata, locks, match/reuse checks, and manual lifecycle actions
- Minimal static UI for manual `up`, `down`, and `restart`
- Minimal MCP stdio bridge backed by the same manager logic
- SQLite-backed lock + FIFO queue state
- Auto-discovery fallback for the current repo's `docker-compose.yml`

## What V1 intentionally does not include

- Rich UI/extension polish
- Heavy orchestration beyond Docker Compose
- Remote environment management
- Direct ownership of module upgrade/test/migration flows

## Run the HTTP service

```bash
python -m local_instance_manager serve
```

Or:

```bash
python -m local_instance_manager.service --host 127.0.0.1 --port 8765
```

Both entrypoints use the same default state file:

```text
.instance-manager/state.db
```

Then open:

```text
http://127.0.0.1:8765
```

## Run the MCP bridge

```bash
python -m local_instance_manager mcp
```

Or:

```bash
python -m local_instance_manager.mcp_stdio
```

## HTTP API

### Health

```text
GET /api/health
```

### List instances

```text
GET /api/instances
```

### Get one instance

```text
GET /api/instances/{id}
```

### Match reusable instances

```text
GET /api/match?tag=workflow_automation&commit=abcd1234
```

### Acquire lock

```text
POST /api/instances/{id}/lock/acquire
Content-Type: application/json

{
  "holder": "hrm-agent-123",
  "operation": "upgrade"
}
```

### Release lock

```text
POST /api/instances/{id}/lock/release
Content-Type: application/json

{
  "holder": "hrm-agent-123"
}
```

### Manual lifecycle action

```text
POST /api/instances/{id}/actions/restart
Content-Type: application/json

{
  "holder": "manual-ui"
}
```

Lifecycle actions pass through the same lock authority. If the caller does not
already hold the instance lock, the manager claims a temporary action lock
before running `docker compose`, then releases it after the command finishes.

## Config shape

If `local_instance_manager/instances.json` exists, the service uses it instead of auto-discovering only the current repo.

```json
{
  "instances": [
    {
      "id": "workflow-stack",
      "name": "odoo_18_local_dev",
      "compose_file": "../docker-compose.yml",
      "working_dir": "..",
      "tags": ["workflow_automation", "hrm-odoo", "18EE", "queue"],
      "repo_paths": {
        "workflow_automation": "..",
        "hrm-odoo": "C:/Users/ODOO/Documents/GitHub/hrm-odoo",
        "18EE": "C:/Users/ODOO/Documents/GitHub/18EE-NS",
        "queue": "C:/Users/ODOO/Documents/GitHub/queue"
      }
    }
  ]
}
```
