"""
Plugin system for AI Orchestrator.

This package provides a minimal plugin API plus a registry/loader that
lets optional features (like StarkyGUI) register slash-commands, natural
intents, and help text without touching core orchestrator logic.

Plugins are plain Python modules that expose a factory function:

    def get_plugin(env) -> Plugin:
        ...

Where `env` is a small dict of utilities provided by the host (paths and
helpers like run_cmd/spawn_cmd). See base.Plugin for the full protocol.
"""

from .registry import PluginRegistry, get_plugin_registry

__all__ = ["PluginRegistry", "get_plugin_registry"]
