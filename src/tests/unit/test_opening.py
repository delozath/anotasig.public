"""Caso de uso genérico con dobles S03; sin importar Qt ni adaptadores."""

import os
from pathlib import Path
import subprocess
import sys

import pytest

from anotasig.domain import Channel, Study
from anotasig.application.opening import OpenStudy
from anotasig.ports import DecodeError, DecodeErrorKind


class RecordingDecoder:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def decode(self, source_file, metadata_input_port):
        self.calls.append((source_file, metadata_input_port))
        return self.result


@pytest.mark.parametrize("source,suffix", [
    ("./datos relativos/Señal elegida.CsV", ".csv"),
    ("../datos/Señal elegida.ACQ", ".acq"),
])
def test_registered_decoder_receives_exact_path_and_port_and_returns_original_study(source, suffix):
    study = Study(source_file=source, source_format="double", file_sha256="unchanged",
                  channels=(Channel((1.0, -2.0), 4),))
    selected = RecordingDecoder(study)
    other = RecordingDecoder(None)
    opener = OpenStudy({suffix: selected, ".other": other})
    port = object()

    assert opener.open(source, port) is study
    assert selected.calls == [(source, port)]
    assert other.calls == []


@pytest.mark.parametrize("kind", list(DecodeErrorKind))
def test_expected_error_and_cancellation_are_passed_through_unchanged(kind):
    source = "./señal con espacios.csv"
    error = DecodeError(kind, source, "test_operation", "Causa concreta")
    decoder = RecordingDecoder(error)

    assert OpenStudy({".csv": decoder}).open(source, object()) is error
    assert len(decoder.calls) == 1


@pytest.mark.parametrize("source", ["unknown.xyz", "sin extensión"])
def test_unregistered_suffix_is_typed_unavailability_without_decoder_call(source):
    decoder = RecordingDecoder(None)
    result = OpenStudy({".csv": decoder}).open(source, object())

    assert isinstance(result, DecodeError)
    assert result.kind is DecodeErrorKind.UNAVAILABLE
    assert (result.source_file, result.operation) == (source, "select_decoder")
    assert result.message
    assert decoder.calls == []


def test_programming_exception_is_not_hidden_and_nontext_path_is_rejected():
    class BrokenDecoder:
        def decode(self, source_file, metadata_input_port):
            raise RuntimeError("programming failure")

    opener = OpenStudy({".csv": BrokenDecoder()})
    with pytest.raises(RuntimeError, match="programming failure"):
        opener.open("source.csv", object())
    with pytest.raises(TypeError, match="cadena"):
        opener.open(Path("source.csv"), object())


def test_domain_ports_and_opening_import_and_execute_without_site_packages():
    environment = dict(os.environ, PYTHONPATH=str(Path(__file__).parents[2]),
                       PYTHONDONTWRITEBYTECODE="1")
    result = subprocess.run(
        [sys.executable, "-B", "-S", "-c",
         "import sys; from anotasig.application.opening import OpenStudy; "
         "from anotasig.ports import DecodeError; "
         "assert isinstance(OpenStudy({}).open('./señal.csv', object()), DecodeError); "
         "assert not any(m.startswith(('PyQt', 'anotasig.adapters')) for m in sys.modules); "
         "print('opening/domain/ports without Qt or concrete adapters: OK')"],
        env=environment, text=True, capture_output=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "opening/domain/ports without Qt or concrete adapters: OK"
    assert result.stderr == ""
