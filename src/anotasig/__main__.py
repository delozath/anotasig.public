"""Punto de entrada informativo de S01."""

import argparse


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="anotasig",
        description="Bootstrap local de Anotasig (S01).",
    )
    parser.parse_args()
    print("Anotasig: inicialización S01 completada.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
