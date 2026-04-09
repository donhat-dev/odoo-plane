"""Thin local control plane for Odoo Docker Compose instances."""

from .api import create_server
from .manager import InstanceManager

__all__ = ["InstanceManager", "create_server"]
