"""Portal-Adapter für ImmoRadar (Klassen A–D, siehe base.py)."""

from .base import BlockedError, PortalAdapter, TransportError, build_adapters

__all__ = ["PortalAdapter", "BlockedError", "TransportError", "build_adapters"]
