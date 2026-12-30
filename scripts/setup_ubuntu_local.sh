#!/usr/bin/env bash
set -Eeuo pipefail

usage_local() {
    cat <<'HELP'
Uso: setup_ubuntu_local.sh [--local-qt] [--help]

Prepara Anotasig en Ubuntu 24.04/26.04 x86_64 con una cuenta sin sudo.
Instala las versiones declaradas en requirements-qt.txt y requirements-acq.txt.
El entorno predeterminado es <repositorio>/.venvs/anotasig.
ANOTASIG_VENV_PATH admite una ruta absoluta o relativa al repositorio.
ANOTASIG_PYTHON permite seleccionar otro ejecutable de Python 3.12.

Si falta pip, se inicializa dentro del venv con ensurepip o get-pip.py de PyPA.
--local-qt descarga bibliotecas de Qt desde los índices APT de Ubuntu y las
extrae dentro del venv. Úsalo si falta una biblioteca nativa al abrir la app.
La comprobación de dependencias Python se hace con pip check.
HELP
}

qt_packages=(
    libgl1 libegl1 libglib2.0-0t64 libfontconfig1 libfreetype6 libdbus-1-3
    libx11-6 libx11-xcb1 libxkbcommon0 libxkbcommon-x11-0
    libxcb1 libxcb-cursor0 libxcb-icccm4 libxcb-util1 libxcb-image0
    libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 libxcb-render0
    libxcb-shape0 libxcb-shm0 libxcb-sync1 libxcb-xfixes0 libxcb-xkb1
    libwayland-client0 libwayland-cursor0
)

collect_missing_packages() {
    missing_packages=()
    local package package_status
    for package in "$@"; do
        package_status=$(dpkg-query -W -f='${Status}' "$package" 2>/dev/null) || package_status=''
        [[ "$package_status" = 'install ok installed' ]] || missing_packages+=("$package")
    done
}

fail() {
    printf 'Error: %s\nEstado: %s\nEntorno: %s\n' "$1" "$phase" "$venv_path" >&2
    printf 'Consulte: bash %q --help\n' "$entry_script" >&2
    exit 1
}

validate_venv() {
    [[ -f "$venv_path/pyvenv.cfg" && -x "$venv_python" ]] || return 1
    "$venv_python" -I -B -c '
import sys
from pathlib import Path
valid = (sys.version_info[:2] == (3, 12)
         and sys.prefix != sys.base_prefix
         and Path(sys.prefix).resolve() == Path(sys.argv[1]).resolve())
raise SystemExit(0 if valid else 1)
' "$venv_path"
}

prepare_installation() {
    entry_script=$(readlink -f -- "$1")
    project_root=$(cd -- "$(dirname -- "$entry_script")/.." && pwd -P)
    venv_path=${ANOTASIG_VENV_PATH:-"$project_root/.venvs/anotasig"}
    [[ "$venv_path" = /* ]] || venv_path="$project_root/$venv_path"
    venv_python="$venv_path/bin/python"
    base_python=${ANOTASIG_PYTHON:-python3.12}
    qt_lib_path="$venv_path/share/anotasig/qt-libs"
    phase='Comprobación previa.'
    trap 'fail "Revise el error anterior. Puede reintentar tras corregirlo."' ERR

    [[ -r /etc/os-release ]] || fail 'No se puede identificar Ubuntu.'
    . /etc/os-release
    [[ "${ID:-}" = ubuntu ]] || fail 'Sólo se admite Ubuntu 24.04 y 26.04.'
    case "${VERSION_ID:-}" in
        24.04|26.04) ;;
        *) fail 'Sólo se admite Ubuntu 24.04 y 26.04.' ;;
    esac
    [[ $(uname -m) = x86_64 ]] || fail 'Sólo se admite arquitectura x86_64.'
    requirements=(requirements-qt.txt requirements-acq.txt)
    local requirement
    for requirement in "${requirements[@]}"; do
        [[ -r "$project_root/$requirement" ]] || fail "Falta $requirement en el checkout."
    done

    existing_venv=false
    if [[ -e "$venv_path" || -L "$venv_path" ]]; then
        validate_venv || fail 'La ruta existente no contiene un venv Python 3.12 válido. Seleccione otra con ANOTASIG_VENV_PATH.'
        existing_venv=true
    fi
}

install_python_dependencies() {
    if ! "$existing_venv"; then
        command -v "$base_python" >/dev/null 2>&1 \
            || fail 'Se requiere Python 3.12 disponible en la cuenta. Indique el ejecutable con ANOTASIG_PYTHON o un venv con ANOTASIG_VENV_PATH.'
        "$base_python" -I -B -c 'import sys, venv; raise SystemExit(sys.version_info[:2] != (3, 12))' \
            || fail 'El ejecutable seleccionado debe ser Python 3.12 con el módulo venv.'
        phase='Creación del entorno Python.'
        "$base_python" -I -B -m venv --without-pip -- "$venv_path"
        validate_venv || fail 'El entorno creado no pasó la validación.'
    fi

    phase='Preparación de pip en el entorno.'
    work_dir=$(mktemp -d "$venv_path/.anotasig-setup.XXXXXXXX")
    trap 'rm -rf -- "$work_dir"' EXIT

    if ! "$venv_python" -I -B -m pip --version >/dev/null 2>&1 \
        && ! "$venv_python" -I -B -m ensurepip --default-pip >/dev/null 2>&1; then
        printf 'Inicializando pip con el instalador de PyPA.\n'
        "$venv_python" -I -B - "$work_dir/get-pip.py" <<'PY'
import shutil
import sys
from urllib.request import urlopen

with urlopen("https://bootstrap.pypa.io/get-pip.py", timeout=30) as response:
    with open(sys.argv[1], "wb") as installer:
        shutil.copyfileobj(response, installer)
PY
        "$venv_python" -I -B "$work_dir/get-pip.py" \
            --isolated --disable-pip-version-check --no-setuptools --no-wheel
    fi

    phase='Preparación de los requisitos para instalar las versiones declaradas.'
    "$venv_python" -I -B - "$project_root" "$work_dir" "${requirements[@]}" <<'PY'
from pathlib import Path
import re
import sys
import tokenize

checkout = Path(sys.argv[1])
destination = Path(sys.argv[2])

# pip une las líneas continuadas antes de interpretar las opciones de hash.
continuation = re.compile(r"(?m)^(?![ \t]*#)(.*)\\\n")
require_hashes = re.compile(r"(?m)^[ \t]*--require-hashes[ \t]*(?:#.*)?$")
quoted = r"""(?:"[^"\n]*"|'[^'\n]*')"""
hash_option = re.compile(
    rf"(?P<literal>{quoted})|(?<!\S)--hash(?:=|[ \t]+)(?:{quoted}|[^\s]+)"
)

for name in sys.argv[3:]:
    with tokenize.open(checkout / name) as requirements_file:
        content = requirements_file.read()
        encoding = requirements_file.encoding

    content = continuation.sub(r"\1", content + "\n")
    content = require_hashes.sub("", content)
    content = hash_option.sub(lambda match: match.group("literal") or "", content)
    (destination / name).write_text(content, encoding=encoding)
PY

    phase='Instalación de dependencias Python en el venv.'
    "$venv_python" -I -B -m pip --isolated --disable-pip-version-check install \
        -r "$work_dir/requirements-qt.txt" -r "$work_dir/requirements-acq.txt"

    phase='Comprobación de versiones y dependencias instaladas.'
    "$venv_python" -I -B -m pip --isolated --disable-pip-version-check check
}

install_local_qt_libraries() {
    [[ -d "$qt_lib_path" ]] && return 0

    phase='Resolución de bibliotecas nativas mediante una simulación de APT.'
    collect_missing_packages "${qt_packages[@]}"
    if ((${#missing_packages[@]} == 0)); then
        printf 'APT ya tiene instaladas las bibliotecas solicitadas.\n'
        return 0
    fi

    local apt_plan specs archive lib_dir
    local -a packages_to_download archives
    apt_plan=$(LC_ALL=C apt-get --simulate --no-install-recommends --no-remove install -- "${missing_packages[@]}") \
        || fail 'APT no pudo resolver las bibliotecas con los índices disponibles en el equipo.'

    # Una línea con versión anterior entre corchetes corresponde a una actualización.
    specs=$(awk '
        /^Inst / && $3 ~ /^\[/ { needs_upgrade = 1 }
        /^Inst / && $3 ~ /^\(/ {
            version = substr($3, 2)
            sub(/\)$/, "", version)
            print $2 "=" version
        }
        END { if (needs_upgrade) exit 1 }
    ' <<< "$apt_plan") \
        || fail 'La resolución de APT requiere actualizar paquetes ya instalados en el sistema.'
    [[ -n "$specs" ]] || fail 'APT no seleccionó archivos para los paquetes faltantes.'
    mapfile -t packages_to_download <<< "$specs"

    phase='Descarga y extracción de las bibliotecas de Qt dentro del venv.'
    mkdir -p -- "$work_dir/debs" "$work_dir/deb-root" "$work_dir/qt-libs"
    (
        cd -- "$work_dir/debs"
        apt-get download -- "${packages_to_download[@]}"
    )

    archives=("$work_dir"/debs/*.deb)
    for archive in "${archives[@]}"; do
        dpkg-deb --extract "$archive" "$work_dir/deb-root"
    done
    for lib_dir in lib/x86_64-linux-gnu usr/lib/x86_64-linux-gnu; do
        if [[ -d "$work_dir/deb-root/$lib_dir" ]]; then
            cp -a -- "$work_dir/deb-root/$lib_dir/." "$work_dir/qt-libs"
        fi
    done
    [[ -n $(find "$work_dir/qt-libs" -type f -print -quit) ]] \
        || fail 'Los paquetes descargados no contienen las bibliotecas esperadas.'
    mkdir -p -- "$(dirname -- "$qt_lib_path")"
    mv -T -- "$work_dir/qt-libs" "$qt_lib_path"
}

print_launch_command() {
    printf 'Entorno preparado: %s\nPara abrir Anotasig:\n ' "$venv_path"
    if [[ -d "$qt_lib_path" ]]; then
        printf 'LD_LIBRARY_PATH=%q ' "$qt_lib_path${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    fi
    printf 'ANOTASIG_VENV_PATH=%q bash %q\n' "$venv_path" "$project_root/scripts/run_anotasig.sh"
}

if [[ "${BASH_SOURCE[0]}" = "$0" ]]; then
    local_qt=false
    for argument in "$@"; do
        case "$argument" in
            --help|-h) usage_local; exit 0 ;;
            --local-qt) local_qt=true ;;
            *) printf 'Opción desconocida: %s\n' "$argument" >&2; usage_local >&2; exit 2 ;;
        esac
    done

    prepare_installation "$0"
    install_python_dependencies
    if "$local_qt"; then
        install_local_qt_libraries
    fi
    print_launch_command
fi
