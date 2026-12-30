"""Contrato CSV S05 e integración real con dominio/puertos/metadatos S02–S04."""

from hashlib import sha256
from math import copysign
from pathlib import Path

import pytest

from anotasig.adapters import csv_decoder, csv_metadata
from anotasig.adapters.csv_decoder import CsvDecoder
from anotasig.adapters.csv_metadata import CsvDimensions, CsvSamplingRate
from anotasig.domain import Study
from anotasig.ports import (
    DecodeError,
    DecodeErrorKind,
    Decoder,
    MetadataInputError,
    MetadataInputErrorKind,
    MetadataProvided,
    MetadataRequest,
)


class RecordingPort:
    def __init__(self, response=None):
        self.response = response
        self.requests = []

    def request(self, request):
        self.requests.append(request)
        assert self.response is not None, "Captura inesperada."
        return self.response


def _write_hea(source, channels, samples, fs=256):
    source.with_suffix(".hea").write_text(
        f"# anotasig-csv-hea 1\nhistórico {channels} {fs} {samples}\n", encoding="utf-8"
    )


def _study(result):
    assert isinstance(result, Study), result
    return result


def _error(result, source, kind, operation):
    assert isinstance(result, DecodeError), result
    assert result.source_file == source
    assert result.kind is kind
    assert result.operation == operation
    assert result.message
    return result


@pytest.mark.parametrize("channels", [1, 6, 20])
@pytest.mark.parametrize("samples", [1, 4])
def test_dimensions_order_amplitudes_and_times(tmp_path, channels, samples):
    source = tmp_path / "señal con espacios.csv"
    rows = [[(row * 100 + column) / 8 - 7.5 for column in range(channels)]
            for row in range(samples)]
    raw = "\n".join(",".join(str(value) for value in row) for row in rows).encode("utf-8")
    source.write_bytes(raw)
    _write_hea(source, channels, samples, fs=8)
    port = RecordingPort()
    decoder: Decoder[float, CsvDimensions, CsvSamplingRate] = CsvDecoder()
    study = _study(decoder.decode(str(source), port))
    assert (study.channel_count, study.sample_count, study.fs_hz) == (channels, samples, 8)
    assert study.source_file == str(source)
    assert study.source_format == "csv"
    assert study.file_sha256 == sha256(raw).hexdigest()
    assert not port.requests
    for column in range(channels):
        assert study.channel(column).name is None
        assert study.channel(column).samples == tuple(row[column] for row in rows)
        assert study.channel(column).fs_hz == 8
        for row in range(samples):
            assert study.sample(column, row) == rows[row][column]
            assert isinstance(study.sample(column, row), float)
            assert study.time(row) == row / 8


@pytest.mark.parametrize("raw", [
    b"1,2\n3,4\n5,6\n",
    b"1,2\r\n3,4\r\n5,6\r\n",
    b"1,2\n3,4\r\n5,6\n",
    b"1,2\r\n3,4\n5,6\r\n",
    b"1,2\n3,4\n5,6",
    b"1,2\r\n3,4\r\n5,6",
])
def test_approved_line_endings_and_last_row(tmp_path, raw):
    source = tmp_path / "lines.csv"
    source.write_bytes(raw)
    _write_hea(source, 2, 3)
    study = _study(CsvDecoder().decode(str(source), RecordingPort()))
    assert tuple(channel.samples for channel in study.channels) == ((1., 3., 5.), (2., 4., 6.))


def test_ascii_number_forms_margins_and_signed_zero(tmp_path):
    source = tmp_path / "numbers.csv"
    source.write_bytes(b" \t+1. \t, -.5 , +2e-3,1E+2,-0.0,0001\n"
                       b".1,1,1.25e2,-2E-2,+0,-.0\n")
    _write_hea(source, 6, 2)
    study = _study(CsvDecoder().decode(str(source), RecordingPort()))
    assert tuple(channel.samples for channel in study.channels) == (
        (1., .1), (-.5, 1.), (.002, 125.), (100., -.02), (-0., 0.), (1., -0.)
    )
    assert copysign(1, study.sample(4, 0)) == -1
    assert copysign(1, study.sample(5, 1)) == -1


@pytest.mark.parametrize("raw", [
    b"", b"\n", b"\r\n", b" \t",
    b"1,", b",1", b"1,,2", b"1, \t", b"1,2\n3", b"1\n2,3",
    b",".join([b"1"] * 21), b"1,2\n" + b",".join([b"1"] * 21),
    b"\xff", b"\xef\xbb\xbf1", b"1\r2", b"1\n2\r", b"1\r\r\n2",
    b'"1"', b'"1,2"', b"channel", b"# comment\n1", b"1 # comment",
    b"1;2", b"1\t2", b"1 2", b"1|2", b"1:2", b"1,2;3",
    b"1_000", b"0x10", b"0o10", b"0b10", b"1+2j", b"True", b"None",
    b"1e", b"1e+", b"--1", b"+-1", b".", b"+", b"1..2",
    b"1 e2", b"+ 1", b"1 .0", b"1. 0", b"1\x00", b"\v1", b"1\f",
    b"NaN", b"nan", b"+NaN", b"Inf", b"-inf", b"infinity", b"+Infinity",
    b"1e309", b"-1e9999",
    "١".encode(), "１".encode(), "−1".encode(), "1\u00a0".encode(),
    "1\u20282".encode(), "\ufeff1".encode(),
])
def test_invalid_csv_precedes_all_metadata_activity(tmp_path, monkeypatch, raw):
    source = tmp_path / "invalid.csv"
    source.write_bytes(raw)
    port = RecordingPort()

    def unexpected_resolve(*args, **kwargs):
        pytest.fail("S04 no debe consultarse para CSV inválido.")

    monkeypatch.setattr(csv_decoder.CsvMetadataService, "resolve", unexpected_resolve)
    result = CsvDecoder().decode(str(source), port)
    assert isinstance(result, DecodeError)
    assert result.kind is DecodeErrorKind.INVALID_DATA
    assert result.source_file == str(source)
    assert result.operation in {"parse_csv", "validate_csv_dimensions"}
    assert result.message
    assert not port.requests
    assert not source.with_suffix(".hea").exists()


def test_empty_nonfinite_and_overflow_cells_use_each_channel_finite_maximum(tmp_path):
    source = tmp_path / "faltantes.csv"
    raw = (
        b"1,,NaN,4\n"
        b"3,2,5,inf\n"
        b"-1,-Infinity,1,1e309\n"
    )
    source.write_bytes(raw)
    _write_hea(source, 4, 3, fs=8)

    study = _study(CsvDecoder().decode(str(source), RecordingPort()))

    assert tuple(channel.samples for channel in study.channels) == (
        (1.0, 3.0, -1.0),
        (2.0, 2.0, 2.0),
        (5.0, 5.0, 1.0),
        (4.0, 4.0, 4.0),
    )
    assert tuple(channel.replaced_sample_indices for channel in study.channels) == (
        (), (0, 2), (0,), (1, 2),
    )
    assert study.file_sha256 == sha256(raw).hexdigest()


def test_blank_single_channel_rows_are_missing_samples_not_removed(tmp_path):
    source = tmp_path / "filas-faltantes.csv"
    source.write_bytes(b"1\n\n \t\n2\n")
    _write_hea(source, 1, 4)

    study = _study(CsvDecoder().decode(str(source), RecordingPort()))

    assert study.channel(0).samples == (1.0, 2.0, 2.0, 2.0)
    assert study.channel(0).replaced_sample_indices == (1, 2)


@pytest.mark.parametrize("raw", [
    b"NaN\nInf\n",
    b"1,\n2,-Infinity\n",
])
def test_channel_without_finite_value_rejects_file_before_metadata(tmp_path, monkeypatch, raw):
    source = tmp_path / "sin-maximo.csv"
    source.write_bytes(raw)

    def unexpected_resolve(*_args, **_kwargs):
        pytest.fail("S04 no debe consultarse sin un máximo finito por canal.")

    monkeypatch.setattr(csv_decoder.CsvMetadataService, "resolve", unexpected_resolve)
    result = CsvDecoder().decode(str(source), RecordingPort())

    error = _error(result, str(source), DecodeErrorKind.INVALID_DATA, "parse_csv")
    assert "no contiene valores finitos" in error.message
    assert not source.with_suffix(".hea").exists()


def test_existing_hea_historical_descriptors_do_not_transform_or_redirect(tmp_path):
    source = tmp_path / "actual.csv"
    source.write_bytes(b"-2.5,10\n3,-4\n")
    hea = ("registro_antiguo 2 2.5 2\n"
           "inexistente.csv csv:0 mV ECG\n"
           "otro_inexistente.csv csv:1 V EMG\n")
    source.with_suffix(".hea").write_text(hea, encoding="utf-8")
    port = RecordingPort()
    study = _study(CsvDecoder().decode(str(source), port))
    assert tuple(channel.samples for channel in study.channels) == ((-2.5, 3.), (10., -4.))
    assert tuple(channel.name for channel in study.channels) == ("ECG", "EMG")
    assert study.fs_hz == 2.5
    assert study.time(1) == .4
    assert not port.requests
    assert source.with_suffix(".hea").read_text(encoding="utf-8") == hea


@pytest.mark.parametrize("hea", [
    b"old 1 256 2\n", b"old 2 256 3\n", b"old 2 0 2\n", b"old 2 -1 2\n",
    b"old 2 nan 2\n", b"old 2 1e999 2\n", b"old 2 unknown 2\n", b"",
    b"# anotasig-csv-hea 2\nold 2 256 2\n", b"\xff",
    b"old 2 256 2\nx csv:0 mV only_one\n",
])
def test_invalid_existing_hea_is_not_repaired_or_recaptured(tmp_path, hea):
    source = tmp_path / "valid.csv"
    source.write_bytes(b"1,2\n3,4\n")
    hea_path = source.with_suffix(".hea")
    hea_path.write_bytes(hea)
    port = RecordingPort()
    _error(CsvDecoder().decode(str(source), port), str(source),
           DecodeErrorKind.INVALID_DATA, "parse_csv_hea")
    assert not port.requests
    assert hea_path.read_bytes() == hea


def test_external_valid_fs_edit_and_yaml_do_not_change_identity(tmp_path):
    source = tmp_path / "identity.csv"
    raw = b"1,2\n3,4\n"
    source.write_bytes(raw)
    _write_hea(source, 2, 2, 256)
    decoder = CsvDecoder()
    first = _study(decoder.decode(str(source), RecordingPort()))
    _write_hea(source, 2, 2, 128)
    second = _study(decoder.decode(str(source), RecordingPort()))
    yaml_path = source.with_suffix(".yaml")
    yaml_path.write_text("anotaciones: []\n", encoding="utf-8")
    third = _study(decoder.decode(str(source), RecordingPort()))
    yaml_path.write_text("cualquier: cambio\n", encoding="utf-8")
    fourth = _study(decoder.decode(str(source), RecordingPort()))
    assert first.fs_hz == 256
    assert (second.fs_hz, third.fs_hz, fourth.fs_hz) == (128, 128, 128)
    assert {study.file_sha256 for study in (first, second, third, fourth)} == {
        sha256(raw).hexdigest()
    }
    changed = raw.replace(b"\n", b"\r\n")
    source.write_bytes(changed)
    fifth = _study(decoder.decode(str(source), RecordingPort()))
    assert fifth.file_sha256 == sha256(changed).hexdigest() != first.file_sha256
    assert fifth.channels == second.channels


@pytest.mark.parametrize("fs", [256, 2.5])
def test_missing_hea_capture_persists_before_success_and_second_load_skips_capture(tmp_path, fs):
    source = tmp_path / "captura.csv"
    source.write_bytes(b"1,2\n3,4\n")
    port = RecordingPort(MetadataProvided(CsvSamplingRate(fs)))
    first = _study(CsvDecoder().decode(str(source), port))
    assert port.requests == [
        MetadataRequest(str(source), "capture_csv_sampling_rate", CsvDimensions(2, 2))
    ]
    assert source.with_suffix(".hea").read_text(encoding="utf-8") == (
        f"# anotasig-csv-hea 1\nanotasig 2 {fs} 2\n"
    )
    second_port = RecordingPort()
    second = _study(CsvDecoder().decode(str(source), second_port))
    assert first == second
    assert not second_port.requests


@pytest.mark.parametrize("response, kind", [
    (MetadataInputError(MetadataInputErrorKind.CANCELLED, "Usuario canceló."),
     DecodeErrorKind.CANCELLED),
    (MetadataInputError(MetadataInputErrorKind.UNAVAILABLE, "Captura no disponible."),
     DecodeErrorKind.UNAVAILABLE),
    (MetadataProvided(CsvSamplingRate(0)), DecodeErrorKind.INVALID_DATA),
    (MetadataProvided(CsvSamplingRate(-1)), DecodeErrorKind.INVALID_DATA),
    (MetadataProvided(CsvSamplingRate(float("nan"))), DecodeErrorKind.INVALID_DATA),
    (MetadataProvided(CsvSamplingRate(float("inf"))), DecodeErrorKind.INVALID_DATA),
])
def test_capture_errors_stop_without_hea_or_study(tmp_path, response, kind):
    source = tmp_path / "capture.csv"
    source.write_bytes(b"1\n")
    port = RecordingPort(response)
    _error(CsvDecoder().decode(str(source), port), str(source), kind,
           "capture_csv_sampling_rate")
    assert len(port.requests) == 1
    assert not source.with_suffix(".hea").exists()


def test_exact_relative_unicode_source_is_preserved_for_capture_study_and_error(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    source = "./señal México con espacios.csv"
    Path(source).write_bytes(b"1\n2\n")
    port = RecordingPort(MetadataProvided(CsvSamplingRate(4)))
    study = _study(CsvDecoder().decode(source, port))
    assert study.source_file == source
    assert port.requests[0].source_file == source
    Path(source).with_suffix(".hea").write_text("histórico 1 0 2\n", encoding="utf-8")
    _error(CsvDecoder().decode(source, RecordingPort()), source,
           DecodeErrorKind.INVALID_DATA, "parse_csv_hea")
    Path(source).unlink()
    _error(CsvDecoder().decode(source, RecordingPort()), source,
           DecodeErrorKind.UNAVAILABLE, "read_csv")


@pytest.mark.parametrize("failure", [PermissionError("Sin permiso."), OSError("Error de lectura.")])
def test_known_source_read_failure_is_unavailable(tmp_path, monkeypatch, failure):
    source = str(tmp_path / "source.csv")

    def failed_read(path):
        raise failure

    monkeypatch.setattr(Path, "read_bytes", failed_read)
    _error(CsvDecoder().decode(source, RecordingPort()), source,
           DecodeErrorKind.UNAVAILABLE, "read_csv")


def test_directory_source_is_unavailable(tmp_path):
    _error(CsvDecoder().decode(str(tmp_path), RecordingPort()), str(tmp_path),
           DecodeErrorKind.UNAVAILABLE, "read_csv")


def test_unreadable_existing_hea_is_unavailable_without_capture(tmp_path, monkeypatch):
    source = tmp_path / "source.csv"
    source.write_bytes(b"1\n")
    _write_hea(source, 1, 1)
    read_bytes = Path.read_bytes

    def failed_hea_read(path):
        if path.suffix == ".hea":
            raise PermissionError("HEA sin permiso.")
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", failed_hea_read)
    port = RecordingPort()
    _error(CsvDecoder().decode(str(source), port), str(source),
           DecodeErrorKind.UNAVAILABLE, "read_csv_hea")
    assert not port.requests


@pytest.mark.parametrize("operation", ["temporary", "publish"])
def test_hea_creation_failure_never_confirms_study(tmp_path, monkeypatch, operation):
    source = tmp_path / "source.csv"
    source.write_bytes(b"1\n")

    def failed_write(*args, **kwargs):
        raise PermissionError("HEA no escribible.")

    if operation == "temporary":
        monkeypatch.setattr(csv_metadata.tempfile, "mkstemp", failed_write)
    else:
        monkeypatch.setattr(csv_metadata.os, "link", failed_write)
    port = RecordingPort(MetadataProvided(CsvSamplingRate(256)))
    _error(CsvDecoder().decode(str(source), port), str(source),
           DecodeErrorKind.UNAVAILABLE, "create_csv_hea")
    assert len(port.requests) == 1
    assert not source.with_suffix(".hea").exists()
    assert list(tmp_path.iterdir()) == [source]


def test_metadata_error_passes_through_without_rewrapping(tmp_path, monkeypatch):
    source = tmp_path / "source.csv"
    source.write_bytes(b"1\n")
    expected = DecodeError(DecodeErrorKind.CANCELLED, str(source), "custom", "Causa original.")
    monkeypatch.setattr(csv_decoder.CsvMetadataService, "resolve", lambda *args: expected)
    assert CsvDecoder().decode(str(source), RecordingPort()) is expected


@pytest.mark.parametrize("failure", [RuntimeError("bug"), ValueError("bug"), OSError("bug")])
def test_unexpected_capture_exceptions_propagate(tmp_path, failure):
    source = tmp_path / "source.csv"
    source.write_bytes(b"1\n")

    class BrokenPort:
        def request(self, request):
            raise failure

    with pytest.raises(type(failure), match="bug"):
        CsvDecoder().decode(str(source), BrokenPort())
    assert not source.with_suffix(".hea").exists()


@pytest.mark.parametrize("response", [
    MetadataProvided("256"), MetadataProvided(CsvSamplingRate(True)),
    MetadataProvided(CsvSamplingRate("256")), "wrong response",
])
def test_wrong_programmatic_metadata_types_propagate(tmp_path, response):
    source = tmp_path / "source.csv"
    source.write_bytes(b"1\n")
    with pytest.raises(TypeError):
        CsvDecoder().decode(str(source), RecordingPort(response))
    assert not source.with_suffix(".hea").exists()


def test_source_type_and_unexpected_io_bug_are_not_hidden(tmp_path, monkeypatch):
    source = tmp_path / "source.csv"
    with pytest.raises(TypeError):
        CsvDecoder().decode(source, RecordingPort())

    def broken_read(path):
        raise RuntimeError("bug de lectura")

    monkeypatch.setattr(Path, "read_bytes", broken_read)
    with pytest.raises(RuntimeError, match="bug de lectura"):
        CsvDecoder().decode(str(source), RecordingPort())


def test_sha_uses_exactly_the_single_read_that_was_decoded(tmp_path, monkeypatch):
    source = tmp_path / "race.csv"
    original = b"1,2\n3,4\n"
    replacement = b"9,8\n7,6\n"
    source.write_bytes(original)
    _write_hea(source, 2, 2)
    read_bytes = Path.read_bytes
    source_reads = []

    def replace_after_read(path):
        raw = read_bytes(path)
        if path == source:
            source_reads.append(path)
            source.write_bytes(replacement)
        return raw

    monkeypatch.setattr(Path, "read_bytes", replace_after_read)
    study = _study(CsvDecoder().decode(str(source), RecordingPort()))
    assert len(source_reads) == 1
    assert tuple(channel.samples for channel in study.channels) == ((1., 3.), (2., 4.))
    assert study.file_sha256 == sha256(original).hexdigest()
    assert read_bytes(source) == replacement
    assert study.file_sha256 != sha256(replacement).hexdigest()


def test_real_fixture_all_values_order_times_and_expected_sha(tmp_path):
    raw = Path("src/tests/data/test_B.csv").read_bytes()
    source = tmp_path / "test_B.csv"
    source.write_bytes(raw)
    source.with_suffix(".hea").write_text(
        "# anotasig-csv-hea 1\n"
        "anotasig 6 256 7680\n"
        + "".join(
            f"test_B.csv csv:{index} mV {name}\n"
            for index, name in enumerate(
                ("I", "II", "III", "aVR", "aVL", "aVF")
            )
        ),
        encoding="utf-8",
    )
    expected_rows = [tuple(float(field) for field in line.split(","))
                     for line in raw.decode("ascii").splitlines()]
    port = RecordingPort()
    study = _study(CsvDecoder().decode(str(source), port))
    assert (study.channel_count, study.sample_count, study.fs_hz) == (6, 7680, 256)
    assert study.file_sha256 == "4f682e59433829d3e021e42215187d28edc3d2abdb0411821b18c4c218cb0ced"
    assert study.file_sha256 == sha256(raw).hexdigest()
    assert not port.requests
    assert len(expected_rows) == 7680
    assert all(len(row) == 6 for row in expected_rows)
    for column in range(6):
        assert study.channel(column).samples == tuple(row[column] for row in expected_rows)
    for row in range(7680):
        assert study.time(row) == row / 256
