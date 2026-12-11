"""python -m gateway --config configs/gateway.yaml"""

from __future__ import annotations

from gateway.app import main

if __name__ == "__main__":
    raise SystemExit(main())
