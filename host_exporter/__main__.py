"""Console entry point: python -m host_exporter --port 9105."""

from __future__ import annotations

import argparse
import sys

from . import DEFAULT_HOST, DEFAULT_INTERVAL_S, DEFAULT_PORT, __version__, render_once, serve


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m host_exporter",
        description="Prometheus exporter for the AgenticGate-MoE host (agx_host_* / agx_gpu_*).",
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"TCP port to serve (default {DEFAULT_PORT})")
    parser.add_argument("--host", default=DEFAULT_HOST, help=f"bind address (default {DEFAULT_HOST}, 127.0.0.1 to restrict)")
    parser.add_argument(
        "--interval",
        type=float,
        default=DEFAULT_INTERVAL_S,
        help=f"minimum seconds between samples (default {DEFAULT_INTERVAL_S})",
    )
    parser.add_argument("--once", action="store_true", help="print one exposition to stdout and exit")
    parser.add_argument("--version", action="version", version=f"host_exporter {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.once:
        sys.stdout.write(render_once(args.interval))
        return 0
    serve(port=args.port, host=args.host, interval_s=args.interval)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
