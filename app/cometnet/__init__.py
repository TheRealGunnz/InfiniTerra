"""CometNet P2P metadata network — compatible with Comet's cometnet protocol."""

from .node import CometNetNode, get_node, start_node

__all__ = ["CometNetNode", "get_node", "start_node"]
