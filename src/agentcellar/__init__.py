"""AgentCellar: a local-first library of agents and skills for Claude Code."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("agentcellar")
except PackageNotFoundError:  # running from a source tree that is not installed
    __version__ = "0.0.0"

__all__ = ["__version__"]
