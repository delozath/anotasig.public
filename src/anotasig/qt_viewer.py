"""Lanzador compatible del visor Qt de un canal."""

from anotasig.adapters.inbound.qt.viewer import main

__all__ = ["main"]


if __name__ == "__main__":
    raise SystemExit(main())
