"""Adapter boundary for DexKit.

An adapter turns the semantic tools into real desktop actions. DexKit itself
owns validation, allowlisting and the HTTP surface; adapters own the vendor or
OS-specific mechanics.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class Adapter(Protocol):
    """Minimal adapter contract.

    ``observe`` and ``act`` are intentionally split so read-only mode can be
    implemented by refusing every ``act`` call without touching the adapter.
    Adapters must return JSON-serializable dictionaries and must not raise
    arbitrary exceptions across this boundary in normal operation; the service
    still treats unexpected exceptions as a safe ``adapter_error``.
    """

    name: str

    def health(self) -> dict[str, Any]:
        """Return a small JSON-serializable health snapshot."""

    def observe(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Run an observation-only tool (currently ``screen.look``)."""

    def act(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Run a control tool. ``name`` is one of the allowlisted tools."""

    def cancel(self, reason: str | None = None) -> dict[str, Any]:
        """Stop the current task and release any held input."""
