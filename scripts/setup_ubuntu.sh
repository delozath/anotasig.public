#!/usr/bin/env bash
set -Eeuo pipefail

usage() {
    cat <<'HELP'
Uso: setup_ubuntu.sh [--install-system] [--help]

Prepara Anotasig en Ubuntu 24.04/26.04 x86_64 con Python 3.12.
Ejecuta este script con tu usuario. Coloca setup_ubuntu_local.sh a su lado.
El entorno predeterminado es <repositorio>/.venvs/anotasig.
ANOTASIG_VENV_PATH admite una ruta absoluta o relativa al repositorio.
ANOTASIG_PYTHON permite seleccionar otro ejecutable de Python 3.12.

--install-system permite instalar los paquetes de Ubuntu que falten mediante
sudo, tras una confirmación desde la terminal. Sin esa opción se muestra el
comando correspondiente. Las dependencias de Python se instalan en el venv.
HELP
}

install_system=false
for argument in "$@"; do
    case "$argument" in
        --help|-h) usage; exit 0 ;;
        --install-system) install_system=true ;;
        *) printf 'Opción desconocida: %s\n' "$argument" >&2; usage >&2; exit 2 ;;
    esac
done

script_file=$(readlink -f -- "${BASH_SOURCE[0]}")
local_setup="$(dirname -- "$script_file")/setup_ubuntu_local.sh"
if [[ ! -r "$local_setup" ]]; then
    printf 'Coloque setup_ubuntu_local.sh junto a %s.\n' "$script_file" >&2
    exit 1
fi
. "$local_setup"

prepare_installation "$0"
system_packages=("${qt_packages[@]}")
if ! "$existing_venv"; then
    if command -v "$base_python" >/dev/null 2>&1; then
        "$base_python" -I -B -c 'import sys; raise SystemExit(sys.version_info[:2] != (3, 12))' \
            || fail 'El ejecutable seleccionado debe ser Python 3.12.'
    elif [[ "$VERSION_ID" != 24.04 || "$base_python" != python3.12 ]]; then
        fail 'Proporcione Python 3.12 con ANOTASIG_PYTHON o un venv con ANOTASIG_VENV_PATH.'
    fi
    if [[ "$VERSION_ID" = 24.04 && "$base_python" = python3.12 ]] \
        && ! "$base_python" -I -B -c 'import venv, ensurepip' >/dev/null 2>&1; then
        system_packages+=(python3.12 python3.12-venv)
    fi
fi

collect_missing_packages "${system_packages[@]}"

if ((${#missing_packages[@]})); then
    apt_command=(sudo apt-get install --no-install-recommends -- "${missing_packages[@]}")
    printf 'Faltan paquetes de Ubuntu. Comando propuesto:\n' >&2
    printf ' %q' "${apt_command[@]}" >&2
    printf '\n' >&2
    "$install_system" || fail 'Repita con --install-system o use setup_ubuntu_local.sh para una cuenta sin sudo.'
    [[ -t 0 ]] || fail '--install-system requiere confirmación en una terminal interactiva.'
    read -r -p '¿Ejecutar el comando? [s/N] ' confirmation || fail 'No se recibió confirmación.'
    case "$confirmation" in
        s|S|si|sí) ;;
        *) fail 'Instalación cancelada por el usuario.' ;;
    esac
    phase='Instalación de paquetes de Ubuntu.'
    "${apt_command[@]}"
fi

install_python_dependencies
print_launch_command
