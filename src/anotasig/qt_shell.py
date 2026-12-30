"""Lanzador compatible del shell Qt."""

from anotasig.adapters.inbound.qt.shell import main

__all__ = ["main"]


if __name__ == "__main__":
    raise SystemExit(main())
