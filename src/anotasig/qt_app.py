"""Lanzador compatible del adaptador Qt principal."""

from anotasig.adapters.inbound.qt.app import main

__all__ = ["main"]


if __name__ == "__main__":
    raise SystemExit(main())
