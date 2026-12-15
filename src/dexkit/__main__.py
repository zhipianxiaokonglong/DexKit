"""Command line entry point for the DexKit service.

The launcher injects ``DOUNAI_PORT`` and starts the module with
``{venv_python} -m dexkit``; running it by hand defaults to the P0 mock adapter
on port 8104.

P0 only ships the deterministic mock adapter. A real desktop adapter (UACC)
arrives in P1 and must be selected explicitly, so an accidental launch can never
move the user's mouse.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import signal
import sys
import threading
from collections.abc import Sequence

from .adapters.base import Adapter
from .adapters.mock import MockAdapter
from .server import DexKitService, make_server

DEFAULT_PORT = 8104
LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}


def _build_adapter(choice: str, readonly: bool) -> Adapter:
    if choice == "mock":
        adapter: Adapter = MockAdapter()
    elif choice == "uacc":
        from .adapters.uacc import UaccAdapter

        adapter = UaccAdapter()
    else:  # pragma: no cover - argparse prevents this
        raise SystemExit(f"dexkit: unknown adapter {choice!r}")
    if readonly:
        from .readonly import ReadOnlyAdapter

        adapter = ReadOnlyAdapter(adapter)
    return adapter


def _default_port() -> int:
    raw = os.environ.get("DOUNAI_PORT", "").strip()
    if not raw:
        return DEFAULT_PORT
    try:
        port = int(raw)
    except ValueError:
        return DEFAULT_PORT
    return port if 1 <= port <= 65535 else DEFAULT_PORT


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dexkit",
        description="Dounai computer-use module (P0: deterministic mock adapter).",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Loopback host to bind.")
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="Port to bind. Defaults to DOUNAI_PORT, then 8104.",
    )
    parser.add_argument(
        "--adapter",
        default="mock",
        choices=["mock", "uacc"],
        help=(
            "Desktop adapter. Development default is 'mock'; 'uacc' launches the "
            "real local desktop helper."
        ),
    )
    parser.add_argument(
        "--readonly",
        action="store_true",
        default=os.environ.get("DEXKIT_READONLY", "").strip() in {"1", "true", "yes"},
        help="Refuse every control action; only screen.look and task.stop are allowed.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.host not in LOOPBACK_HOSTS:
        print("dexkit: refusing to bind a non-loopback host", file=sys.stderr)
        return 2
    port = args.port if args.port is not None else _default_port()
    if not 1 <= port <= 65535:
        print("dexkit: port must be between 1 and 65535", file=sys.stderr)
        return 2

    service = DexKitService(_build_adapter(args.adapter, args.readonly))
    server = make_server(service, host=args.host, port=port)

    def _stop(_signum: int, _frame: object) -> None:
        # shutdown() blocks until serve_forever() returns, so call it from a
        # helper thread to keep the signal handler itself non-blocking.
        threading.Thread(target=server.shutdown, daemon=True).start()

    for signame in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, signame, None)
        if sig is not None:
            with contextlib.suppress(OSError, ValueError):
                # pragma: no cover - non-main thread
                signal.signal(sig, _stop)

    print(
        f"dexkit: {args.adapter} adapter listening on http://{args.host}:{port}"
        + (" (read-only)" if args.readonly else ""),
        file=sys.stderr,
        flush=True,
    )
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:  # pragma: no cover - signal path is preferred
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
