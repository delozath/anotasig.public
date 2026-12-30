#!/usr/bin/env bash
# Lanzar la GUI sin activar el entorno ni cambiar el directorio del usuario.
set -euo pipefail

script_file=$(readlink -f -- "${BASH_SOURCE[0]}")
project_root=$(cd -- "$(dirname -- "$script_file")/.." && pwd -P)
venv_path=${ANOTASIG_VENV_PATH:-"$project_root/.venvs/anotasig"}
[[ "$venv_path" = /* ]] || venv_path="$project_root/$venv_path"
venv_python="$venv_path/bin/python"

if [[ ! -f "$venv_path/pyvenv.cfg" || ! -x "$venv_python" ]] || ! "$venv_python" -I -B -c '
import sys
from pathlib import Path
valid = (sys.version_info[:2] == (3, 12)
         and sys.prefix != sys.base_prefix
         and Path(sys.prefix).resolve() == Path(sys.argv[1]).resolve())
raise SystemExit(0 if valid else 1)
' "$venv_path"; then
    printf 'Falta un entorno Python 3.12 válido en %s. No se ha modificado.\n' "$venv_path" >&2
    printf 'Prepare primero: ANOTASIG_VENV_PATH=%q %q\n' \
        "$venv_path" "$project_root/scripts/setup_ubuntu.sh" >&2
    exit 1
fi

# Sólo cambia el entorno del proceso hijo. Conserva cwd y argumentos literales.
unset PYTHONHOME
export PYTHONPATH="$project_root/src"
export PYTHONDONTWRITEBYTECODE=1
exec "$venv_python" -B -m anotasig.qt_app "$@"
