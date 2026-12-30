"""Lanzador compatible de la vista Qt multicanal."""

from anotasig.adapters.inbound.qt.study_view import main

__all__ = ["main"]


if __name__ == "__main__":
    raise SystemExit(main())
