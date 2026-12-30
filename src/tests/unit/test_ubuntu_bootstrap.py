"""Contrato G17 para una ejecución futura expresamente autorizada.

Estas pruebas invocan los scripts con intérpretes/dpkg/sudo simulados. No deben
ejecutarse mientras siga vigente la prohibición humana de ejecutar los scripts.
No descargan dependencias ni invocan sudo real; sólo escriben bajo tmp_path.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[3]
OS_RELEASE = Path('/etc/os-release')
SUPPORTED = OS_RELEASE.exists() and any(
    line == 'ID=ubuntu' for line in OS_RELEASE.read_text().splitlines()
) and any(
    line in ('VERSION_ID="24.04"', 'VERSION_ID="26.04"')
    for line in OS_RELEASE.read_text().splitlines()
)

FAKE_PYTHON = '''#!/usr/bin/python3
import json
import os
from pathlib import Path
import shutil
import sys

args = sys.argv[1:]
with open(os.environ['G17_LOG'], 'a') as stream:
    stream.write(json.dumps({'args': args, 'cwd': os.getcwd(),
                             'pythonpath': os.environ.get('PYTHONPATH')}) + '\\n')
if 'venv' in args and '-m' in args:
    target = Path(args[-1])
    (target / 'bin').mkdir(parents=True)
    (target / 'pyvenv.cfg').write_text('version = 3.12.16\\n')
    shutil.copy2(__file__, target / 'bin' / 'python')
if '-c' in args and os.environ.get('G17_BAD_PYTHON'):
    sys.exit(1)
if 'pip' in args and os.environ.get('G17_FAIL_PIP'):
    sys.exit(1)
if args[-1:] == ['-'] and os.environ.get('G17_FAIL_SMOKE'):
    sys.exit(1)
if 'anotasig.qt_app' in args:
    sys.exit(int(os.environ.get('G17_EXIT', '0')))
'''


def executable(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    path.chmod(0o755)


@pytest.fixture
def sandbox(tmp_path):
    checkout = tmp_path / 'checkout con espacios'
    (checkout / 'scripts').mkdir(parents=True)
    for name in ('setup_ubuntu.sh', 'run_anotasig.sh'):
        shutil.copy2(ROOT / 'scripts' / name, checkout / 'scripts' / name)
    for name in ('requirements-qt.txt', 'requirements-acq.txt'):
        (checkout / name).write_text('# entrada simulada; pip no es real\n')
    fake_bin = tmp_path / 'fake-bin'
    executable(fake_bin / 'python3.12', FAKE_PYTHON)
    executable(fake_bin / 'dpkg-query', '''#!/bin/sh
if [ "$3" = "${G17_MISSING_PACKAGE:-}" ]; then exit 1; fi
printf 'install ok installed'
''')
    executable(fake_bin / 'sudo', '''#!/bin/sh
printf 'sudo inesperado\\n' >> "$G17_LOG"
exit 99
''')
    executable(fake_bin / 'uname', '#!/bin/sh\nprintf "%s\\n" "${G17_ARCH:-x86_64}"\n')
    env = os.environ.copy()
    env.update(
        PATH=f'{fake_bin}:/usr/bin:/bin',
        ANOTASIG_VENV_PATH=str(tmp_path / 'entorno con espacios'),
        G17_LOG=str(tmp_path / 'calls.jsonl'),
    )
    for name in ('G17_BAD_PYTHON', 'G17_FAIL_PIP', 'G17_FAIL_SMOKE',
                 'G17_EXIT', 'G17_MISSING_PACKAGE', 'G17_ARCH'):
        env.pop(name, None)
    return checkout, tmp_path, env


def invoke(sandbox, script, *args):
    checkout, cwd, env = sandbox
    return subprocess.run(
        ['bash', str(checkout / 'scripts' / script), *args],
        cwd=cwd, env=env, input='', text=True, capture_output=True, timeout=15,
    )


def calls(sandbox):
    path = Path(sandbox[2]['G17_LOG'])
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def make_venv(sandbox):
    path = Path(sandbox[2]['ANOTASIG_VENV_PATH'])
    executable(path / 'bin' / 'python', FAKE_PYTHON)
    (path / 'pyvenv.cfg').write_text('version = 3.12.16\n')
    return path


@pytest.mark.parametrize('name', ['setup_ubuntu.sh', 'run_anotasig.sh'])
def test_bash_syntax_without_execution(name):
    result = subprocess.run(['bash', '-n', str(ROOT / 'scripts' / name)], capture_output=True)
    assert result.returncode == 0, result.stderr


def test_help_never_touches_environment(sandbox):
    result = invoke(sandbox, 'setup_ubuntu.sh', '--help')
    assert result.returncode == 0
    assert '24.04/26.04' in result.stdout
    assert not Path(sandbox[2]['ANOTASIG_VENV_PATH']).exists()
    assert calls(sandbox) == []


def test_unknown_option_has_usage_error(sandbox):
    assert invoke(sandbox, 'setup_ubuntu.sh', '--unknown').returncode == 2
    assert calls(sandbox) == []


def test_launcher_missing_environment_leaves_it_absent(sandbox):
    result = invoke(sandbox, 'run_anotasig.sh')
    assert result.returncode != 0
    assert 'setup_ubuntu.sh' in result.stderr
    assert not Path(sandbox[2]['ANOTASIG_VENV_PATH']).exists()


@pytest.mark.parametrize('args', [[], ['señal con espacios.csv'], ['ñ.acq', '--literal', 'a b']])
def test_launcher_preserves_arguments_cwd_environment_and_exit(sandbox, args):
    make_venv(sandbox)
    sandbox[2].update(G17_EXIT='23', PYTHONPATH='/entrada/ajena')
    result = invoke(sandbox, 'run_anotasig.sh', *args)
    assert result.returncode == 23
    launched = calls(sandbox)[-1]
    assert launched['args'] == ['-B', '-m', 'anotasig.qt_app', *args]
    assert launched['cwd'] == str(sandbox[1])
    assert launched['pythonpath'] == str(sandbox[0] / 'src')
    assert sandbox[2]['PYTHONPATH'] == '/entrada/ajena'


@pytest.mark.skipif(not SUPPORTED, reason='contrato de plataforma Ubuntu 24.04/26.04')
def test_setup_creation_and_second_run_preserve_environment_and_pins(sandbox):
    result = invoke(sandbox, 'setup_ubuntu.sh')
    assert result.returncode == 0, result.stderr
    marker = Path(sandbox[2]['ANOTASIG_VENV_PATH']) / 'preservar.txt'
    marker.write_text('conservar')
    result = invoke(sandbox, 'setup_ubuntu.sh')
    assert result.returncode == 0, result.stderr
    recorded = calls(sandbox)
    assert sum('venv' in item['args'] for item in recorded) == 1
    assert marker.read_text() == 'conservar'
    installs = [item['args'] for item in recorded if 'install' in item['args']]
    assert len(installs) == 2
    for args in installs:
        assert '--require-hashes' in args
        requirements = [args[i + 1] for i, value in enumerate(args) if value == '-r']
        assert requirements == [str(sandbox[0] / 'requirements-qt.txt'),
                                str(sandbox[0] / 'requirements-acq.txt')]
        assert '--upgrade' not in args


@pytest.mark.skipif(not SUPPORTED, reason='contrato de plataforma Ubuntu 24.04/26.04')
@pytest.mark.parametrize('options', [[], ['--install-system']])
def test_missing_packages_never_sudo_without_interactive_consent(sandbox, options):
    sandbox[2]['G17_MISSING_PACKAGE'] = 'libgl1'
    result = invoke(sandbox, 'setup_ubuntu.sh', *options)
    assert result.returncode != 0
    assert 'sudo apt-get install' in result.stderr
    assert 'libgl1' in result.stderr
    assert not Path(sandbox[2]['ANOTASIG_VENV_PATH']).exists()
    assert 'sudo inesperado' not in Path(sandbox[2]['G17_LOG']).read_text()


@pytest.mark.skipif(not SUPPORTED, reason='contrato de plataforma Ubuntu 24.04/26.04')
def test_broken_environment_is_preserved_before_any_installation(sandbox):
    path = Path(sandbox[2]['ANOTASIG_VENV_PATH'])
    path.mkdir()
    marker = path / 'no-borrar'
    marker.write_text('original')
    result = invoke(sandbox, 'setup_ubuntu.sh')
    assert result.returncode != 0
    assert marker.read_text() == 'original'
    assert calls(sandbox) == []


def test_launcher_rejects_incompatible_python_without_starting_app(sandbox):
    make_venv(sandbox)
    sandbox[2]['G17_BAD_PYTHON'] = '1'
    assert invoke(sandbox, 'run_anotasig.sh').returncode != 0
    assert not any('anotasig.qt_app' in item['args'] for item in calls(sandbox))


@pytest.mark.skipif(not SUPPORTED, reason='contrato de plataforma Ubuntu 24.04/26.04')
def test_setup_rejects_incompatible_existing_python_before_installation(sandbox):
    path = make_venv(sandbox)
    marker = path / 'conservar'
    marker.write_text('original')
    sandbox[2]['G17_BAD_PYTHON'] = '1'
    result = invoke(sandbox, 'setup_ubuntu.sh')
    assert result.returncode != 0
    assert marker.read_text() == 'original'
    assert not any('pip' in item['args'] for item in calls(sandbox))


@pytest.mark.skipif(not SUPPORTED, reason='contrato de plataforma Ubuntu 24.04/26.04')
def test_setup_rejects_other_architecture_before_python_or_installation(sandbox):
    sandbox[2]['G17_ARCH'] = 'aarch64'
    result = invoke(sandbox, 'setup_ubuntu.sh')
    assert result.returncode != 0
    assert 'x86_64' in result.stderr
    assert calls(sandbox) == []


@pytest.mark.skipif(not SUPPORTED, reason='contrato de plataforma Ubuntu 24.04/26.04')
@pytest.mark.parametrize('failure', ['G17_FAIL_PIP', 'G17_FAIL_SMOKE'])
def test_installation_or_smoke_failure_is_nonzero_and_keeps_venv(sandbox, failure):
    sandbox[2][failure] = '1'
    result = invoke(sandbox, 'setup_ubuntu.sh')
    assert result.returncode != 0
    assert (Path(sandbox[2]['ANOTASIG_VENV_PATH']) / 'pyvenv.cfg').exists()
    assert 'Entorno preparado:' not in result.stdout


@pytest.mark.skipif(not SUPPORTED, reason='contrato de plataforma Ubuntu 24.04/26.04')
@pytest.mark.parametrize('override', [None, '.venvs/otro entorno'])
def test_default_and_relative_venv_are_resolved_from_repository(sandbox, override):
    if override is None:
        sandbox[2].pop('ANOTASIG_VENV_PATH')
        expected = sandbox[0] / '.venvs' / 'anotasig'
    else:
        sandbox[2]['ANOTASIG_VENV_PATH'] = override
        expected = sandbox[0] / override
    result = invoke(sandbox, 'setup_ubuntu.sh')
    assert result.returncode == 0, result.stderr
    assert (expected / 'bin' / 'python').exists()
