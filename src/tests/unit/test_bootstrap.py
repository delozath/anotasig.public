"""Verificación del punto de entrada mediante procesos reales."""

import os
from pathlib import Path
import subprocess
import sys


PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _run_cli(*arguments: str) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(PROJECT_ROOT / "src")
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [sys.executable, "-m", "anotasig", *arguments],
        cwd=PROJECT_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )


def test_bootstrap_starts() -> None:
    result = _run_cli()

    assert result.returncode == 0
    assert result.stdout == "Anotasig: inicialización S01 completada.\n"
    assert result.stderr == ""


def test_help_exits_successfully() -> None:
    result = _run_cli("--help")

    assert result.returncode == 0
    assert "anotasig" in result.stdout
    assert "--help" in result.stdout
    assert result.stderr == ""


def test_unknown_argument_reports_usage_error() -> None:
    result = _run_cli("--desconocido")

    assert result.returncode == 2
    assert result.stdout == ""
    assert "anotasig" in result.stderr
    assert "--desconocido" in result.stderr
