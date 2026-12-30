# Anotasig

**Idioma / Language:** [Español](#español) · [English](#english)

**Índice (español)**

- [Descripción](#descripción)
- [Requisitos](#requisitos)
- [Instalación](#instalación)
- [Ejecución](#ejecución)
- [Abrir y anotar señales](#abrir-y-anotar-señales)
- [Navegar y elegir canales](#navegar-y-elegir-canales)
- [Archivos y guardado](#archivos-y-guardado)
- [Tutorial en PDF](#tutorial-en-pdf)
- [Pruebas](#pruebas)

**Contents (English)**

- [Overview](#overview)
- [Requirements](#requirements)
- [Installation](#installation)
- [Running the application](#running-the-application)
- [Open and annotate signals](#open-and-annotate-signals)
- [Navigate and choose channels](#navigate-and-choose-channels)
- [Files and saving](#files-and-saving)
- [PDF tutorial](#pdf-tutorial)
- [Tests](#tests)

---

## Español

### Descripción

Anotasig es una aplicación de escritorio para anotar señales multicanal en
formato CSV o ACQ. Cada cambio confirmado se guarda de inmediato en un archivo
YAML. El proyecto está en fase alfa.

### Requisitos

- Ubuntu 24.04 o 26.04, x86_64
- Python 3.12

Windows y macOS no se han validado.

### Instalación

Desde la raíz del repositorio:

```bash
bash scripts/setup_ubuntu.sh
```

El script crea el entorno `.venvs/anotasig` e instala en él las dependencias de
Python. Si faltan paquetes de Ubuntu, muestra el comando necesario y se detiene.
Según tu caso, usa una de estas opciones:

| Situación | Comando |
| --- | --- |
| Tienes sudo y quieres que el script instale los paquetes, previa confirmación | `bash scripts/setup_ubuntu.sh --install-system` |
| No tienes sudo | `bash scripts/setup_ubuntu_local.sh` |
| No tienes sudo y faltan bibliotecas de Qt | `bash scripts/setup_ubuntu_local.sh --local-qt` |

Al terminar, el script muestra el comando para abrir la aplicación. Si usaste
`--local-qt`, abre Anotasig con ese comando, porque incluye la ruta de las
bibliotecas.

Dos variables de entorno permiten cambiar los valores predeterminados:

- `ANOTASIG_VENV_PATH`: ruta del entorno, absoluta o relativa a la raíz del
  repositorio. Úsala también al ejecutar la aplicación.
- `ANOTASIG_PYTHON`: ejecutable de Python 3.12 que se usará en la instalación.

### Ejecución

```bash
bash scripts/run_anotasig.sh
bash scripts/run_anotasig.sh "/ruta/con espacios/señal.csv"
```

No hace falta activar el entorno.

### Abrir y anotar señales

Elige **Estudio → Abrir señales…** y selecciona un archivo:

- **CSV:** sin encabezados y con 1 a 20 columnas, una por canal. La frecuencia de
  muestreo se lee del archivo `.hea` asociado. Si no existe, la aplicación pide
  la frecuencia y crea el `.hea` junto al CSV.
- **ACQ:** la frecuencia se lee de los metadatos internos del archivo.

Después, crea un tipo con **Anotaciones → Crear un tipo de anotación…**. Hay tres
geometrías:

| Geometría | Qué marca |
| --- | --- |
| **Fiducial de amplitud** | Una muestra, con un punto sobre la señal |
| **Evento temporal puntual** | Un instante, con una línea vertical en el canal |
| **Intervalo** | Un tramo de un canal, con inicio incluido y fin excluido |

Para anotar:

- **Puntos:** selecciona el tipo y haz clic en un canal. Arrastra la marca para
  moverla.
- **Intervalos:** escribe los límites o márcalos con el ratón y pulsa
  **Confirmar**. **Esc** descarta los cambios pendientes.
- **Borrar:** selecciona una marca guardada y pulsa **Supr**. No hay función de
  deshacer.
- **Aplicar a todos los canales…:** crea copias independientes de un evento o
  intervalo en los demás canales, incluidos los ocultos. No está disponible para
  fiduciales de amplitud.
- **Copiar límites de otro intervalo…:** copia el inicio y el fin de otro
  intervalo al que tienes seleccionado.

### Navegar y elegir canales

- **Ctrl + rueda** o los botones **+** y **−** cambian el zoom. **Todo** muestra
  la señal completa.
- La rueda sin **Ctrl** desplaza los canales en vertical.
- Las flechas avanzan o retroceden en el tiempo. **Avance:** define el paso, del
  10 al 100 % del tramo visible; el valor inicial es 20 %.
- **Navegar** permite desplazar la señal arrastrándola. Para volver a anotar,
  selecciona un tipo.
- **Vista → Seleccionar canales…** define los canales visibles. Ocultar un canal
  no elimina sus datos ni sus anotaciones.

### Archivos y guardado

| Archivo | Contenido |
| --- | --- |
| `señal.csv` o `señal.acq` | Señal original; Anotasig no la modifica |
| `señal.hea` | Metadatos de muestreo del CSV |
| `señal.yaml` | Tipos, anotaciones y canales visibles |

- **Otro archivo de anotaciones:** cárgalo con **Estudio → Cargar otro archivo de
  anotaciones…**. Los cambios posteriores se guardan en él. Al reabrir la señal,
  se carga de nuevo el YAML predeterminado.
- **Plantillas:** el menú **Estudio** permite exportar e importar tipos sin
  anotaciones. Solo se pueden importar para una señal que aún no tenga YAML.
- **Identidad de la señal:** cada YAML está vinculado al contenido exacto de la
  señal mediante SHA-256. Si modificas o conviertes el archivo de señal, sus
  anotaciones dejarán de corresponderle.
- **Valores faltantes en CSV:** los valores vacíos o no finitos se sustituyen, al
  cargar, por el máximo finito del canal. Si un canal no tiene ningún valor
  finito, el archivo se rechaza.

### Tutorial en PDF

El [tutorial de usuario](docs/tutorial/anotasig-tutorial.pdf) explica cada
operación con capturas de pantalla. Está en inglés. También está disponible su
[fuente en LaTeX](docs/tutorial/anotasig-tutorial.tex).

### Pruebas

Instala las dependencias de desarrollo y ejecuta pytest:

```bash
.venvs/anotasig/bin/python -m pip install -r requirements-dev.txt
.venvs/anotasig/bin/python -m pytest
```

El archivo `test_A.acq` no se distribuye en este repositorio, por lo que las
pruebas que dependen de él fallarán.

[Volver al índice](#anotasig)

---

## English

### Overview

Anotasig is a desktop application for annotating multichannel signals in CSV or
ACQ format. Every confirmed change is saved immediately to a YAML file. The
project is in alpha.

The interface is in Spanish. This guide quotes its labels as they appear on
screen, with a translation where needed.

### Requirements

- Ubuntu 24.04 or 26.04, x86_64
- Python 3.12

Windows and macOS have not been validated.

### Installation

From the repository root:

```bash
bash scripts/setup_ubuntu.sh
```

The script creates the `.venvs/anotasig` environment and installs the Python
dependencies in it. If Ubuntu packages are missing, it prints the command you
need and stops. Choose the option that fits your case:

| Situation | Command |
| --- | --- |
| You have sudo and want the script to install the packages after you confirm | `bash scripts/setup_ubuntu.sh --install-system` |
| You do not have sudo | `bash scripts/setup_ubuntu_local.sh` |
| You do not have sudo and Qt libraries are missing | `bash scripts/setup_ubuntu_local.sh --local-qt` |

When it finishes, the script prints the command that opens the application. If
you used `--local-qt`, open Anotasig with that command, because it includes the
path to the libraries.

Two environment variables override the defaults:

- `ANOTASIG_VENV_PATH`: environment path, absolute or relative to the repository
  root. Set it when running the application too.
- `ANOTASIG_PYTHON`: Python 3.12 executable to use during installation.

### Running the application

```bash
bash scripts/run_anotasig.sh
bash scripts/run_anotasig.sh "/path/with spaces/signal.csv"
```

You do not need to activate the environment.

### Open and annotate signals

Choose **Estudio → Abrir señales…** (Study → Open signals) and select a file:

- **CSV:** no headers, with 1 to 20 columns, one per channel. The sampling rate is
  read from the associated `.hea` file. If there is none, the application asks for
  the rate and creates the `.hea` beside the CSV.
- **ACQ:** the sampling rate is read from the file's internal metadata.

Then create a type with **Anotaciones → Crear un tipo de anotación…**
(Annotations → Create an annotation type). There are three geometries:

| Geometry | What it marks |
| --- | --- |
| **Fiducial de amplitud** (amplitude fiducial) | One sample, shown as a point on the signal |
| **Evento temporal puntual** (point event) | One instant, shown as a vertical line in the channel |
| **Intervalo** (interval) | A span of one channel, with an inclusive start and an exclusive end |

To annotate:

- **Points:** select the type and click a channel. Drag the mark to move it.
- **Intervals:** type the bounds or mark them with the mouse, then press
  **Confirmar** (Confirm). **Esc** discards pending changes.
- **Delete:** select a saved mark and press **Delete**. There is no undo.
- **Aplicar a todos los canales…** (Apply to all channels): creates independent
  copies of an event or interval on the other channels, including hidden ones. It
  is not available for amplitude fiducials.
- **Copiar límites de otro intervalo…** (Copy bounds from another interval):
  copies the start and end of another interval to the selected one.

### Navigate and choose channels

- **Ctrl + wheel** or the **+** and **−** buttons change the zoom. **Todo** (All)
  shows the whole signal.
- The wheel without **Ctrl** scrolls vertically through the channels.
- The arrows move backward or forward in time. **Avance:** (Step) sets the
  distance, from 10 to 100% of the visible span; the initial value is 20%.
- **Navegar** (Navigate) lets you pan by dragging the signal. Select a type to
  resume annotating.
- **Vista → Seleccionar canales…** (View → Select channels) sets the visible
  channels. Hiding a channel does not delete its data or annotations.

### Files and saving

| File | Contents |
| --- | --- |
| `signal.csv` or `signal.acq` | Original signal; Anotasig does not modify it |
| `signal.hea` | Sampling metadata for the CSV |
| `signal.yaml` | Types, annotations and visible channels |

- **Another annotation file:** load it with **Estudio → Cargar otro archivo de
  anotaciones…** (Study → Load another annotation file). Later changes are saved
  there. Reopening the signal loads the default YAML again.
- **Templates:** the **Estudio** menu can export and import types without
  annotations. You can only import them for a signal that has no YAML yet.
- **Signal identity:** each YAML is tied to the exact contents of the signal
  through SHA-256. If you modify or convert the signal file, its annotations will
  no longer match it.
- **Missing CSV values:** empty or nonfinite values are replaced on loading with
  the channel's finite maximum. If a channel has no finite values, the file is
  rejected.

### PDF tutorial

The [user tutorial](docs/tutorial/anotasig-tutorial.pdf) explains each operation
with screenshots. Its [LaTeX source](docs/tutorial/anotasig-tutorial.tex) is also
available.

### Tests

Install the development dependencies and run pytest:

```bash
.venvs/anotasig/bin/python -m pip install -r requirements-dev.txt
.venvs/anotasig/bin/python -m pytest
```

The `test_A.acq` file is not distributed in this repository, so the tests that
depend on it will fail.

[Back to contents](#anotasig)
