"""Contrato HEA aprobado y persistencia observable, sin lector de señales."""

from pathlib import Path

import pytest

from anotasig.adapters import csv_metadata
from anotasig.adapters.csv_metadata import (
    CsvChannelDescriptor,
    CsvDimensions,
    CsvMetadata,
    CsvMetadataService,
    CsvSamplingRate,
    parse_hea,
    serialize_hea,
)
from anotasig.ports import (
    DecodeError,
    DecodeErrorKind,
    MetadataInputError,
    MetadataInputErrorKind,
    MetadataProvided,
    MetadataRequest,
)


DIMENSIONS = CsvDimensions(2, 3)
FIXTURE_HEA_TEXT = (
    "# anotasig-csv-hea 1\n"
    "anotasig 6 256 7680\n"
    + "".join(
        f"test_B.csv csv:{index} mV {name}\n"
        for index, name in enumerate(("I", "II", "III", "aVR", "aVL", "aVF"))
    )
)


class NoCapture:
    def request(self, request):
        raise AssertionError("No se debe solicitar captura si existe HEA.")


class Capture:
    def __init__(self, response):
        self.response = response
        self.requests = []

    def request(self, request):
        self.requests.append(request)
        return self.response


def assert_error(result, kind, source, operation):
    assert isinstance(result, DecodeError)
    assert result.kind is kind
    assert result.source_file == source
    assert result.operation == operation
    assert result.message


def test_generated_descriptor_header_round_trip():
    source = "./ruta histórica/test_B.csv"
    metadata = parse_hea(FIXTURE_HEA_TEXT, source,
                         CsvDimensions(6, 7680))
    assert isinstance(metadata, CsvMetadata)
    assert metadata.record_name == "anotasig"
    assert metadata.fs_hz == 256
    assert metadata.channels == tuple(
        CsvChannelDescriptor("test_B.csv", index, "mV", name)
        for index, name in enumerate(("I", "II", "III", "aVR", "aVL", "aVF"))
    )
    assert parse_hea(serialize_hea(metadata), source, metadata.dimensions) == metadata


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_minimal_unicode_comments_whitespace_and_optional_version(newline):
    text = newline.join((" \t# comentario", "", "\tregistro_ñ\t2 2.56e2\t3", "# fin", ""))
    metadata = parse_hea(text, "ñ con espacios.csv", DIMENSIONS)
    assert metadata == CsvMetadata("registro_ñ", DIMENSIONS, 256.0)
    assert parse_hea(serialize_hea(metadata), "ñ con espacios.csv", DIMENSIONS) == metadata


def test_complete_unicode_descriptors_preserved():
    text = "récord 2 .5 3\npretérito.csv csv:0 µV señal_α\n旧.csv csv:1 mV señal_β\n"
    metadata = parse_hea(text, "datos.csv", DIMENSIONS)
    assert isinstance(metadata, CsvMetadata)
    assert metadata.channels[0] == CsvChannelDescriptor("pretérito.csv", 0, "µV", "señal_α")
    assert metadata.channels[1].reference == "旧.csv"
    assert parse_hea(serialize_hea(metadata), "datos.csv", DIMENSIONS) == metadata


@pytest.mark.parametrize("frequency", ["256", "+256.0", ".5", "1.", "1e3", "2.5E-2"])
def test_explicit_decimal_frequencies(frequency):
    metadata = parse_hea(f"r 2 {frequency} 3\n", "s.csv", DIMENSIONS)
    assert isinstance(metadata, CsvMetadata)
    assert metadata.fs_hz == float(frequency)


@pytest.mark.parametrize("text", [
    "", "# sólo comentarios\n", "r 2 256\n", "r 2 256 3 extra\n",
    "\ufeffr 2 256 3\n", "# anotasig-csv-hea 2\nr 2 256 3\n",
    "# anotasig-csv-hea\nr 2 256 3\n", "r 2 256 3\r",
    "r 0 256 3\n", "r 21 256 3\n", "r 2 256 0\n",
    "r -2 256 3\n", "r 2.0 256 3\n", "r 2 256 3.0\n",
    "r 2 0 3\n", "r 2 -1 3\n", "r 2 NaN 3\n", "r 2 inf 3\n",
    "r 2 1e309 3\n", "r 2 25,6 3\n", "r 2 1_000 3\n",
    "r 1 256 3\n", "r 2 256 4\n",
    "r 2 256 3\nx csv:0 mV I\n",
    "r 2 256 3\nx csv:0 mV I\nx csv:0 mV II\n",
    "r 2 256 3\nx csv:1 mV I\nx csv:0 mV II\n",
    "r 2 256 3\nx csv:-1 mV I\nx csv:1 mV II\n",
    "r 2 256 3\nx csv:0 mV I extra\nx csv:1 mV II\n",
    "r 2 256 3\nx csv:0 mV I\nx csv:1 mV II\nx csv:2 mV III\n",
])
def test_invalid_hea_has_typed_cause(text):
    source = "./estudio ñ con espacios.csv"
    result = parse_hea(text, source, DIMENSIONS)
    assert_error(result, DecodeErrorKind.INVALID_DATA, source, "parse_csv_hea")


def test_existing_hea_uses_neighbor_not_historical_names(tmp_path):
    source = str(tmp_path) + "/./señal con espacios.csv"
    hea = Path(source).with_suffix(".hea")
    original = b"registro_historico 2 256 3\nantiguo.csv csv:0 mV I\nantiguo.csv csv:1 mV II\n"
    hea.write_bytes(original)
    metadata = CsvMetadataService().resolve(source, DIMENSIONS, NoCapture())
    assert isinstance(metadata, CsvMetadata)
    assert metadata.record_name == "registro_historico"
    assert metadata.channels[0].reference == "antiguo.csv"
    assert not Path(source).exists()  # No abre ni necesita el archivo de señales.
    assert not (tmp_path / "antiguo.csv").exists()
    assert hea.read_bytes() == original


def test_external_valid_fs_edit_accepted_invalid_edit_not_repaired(tmp_path):
    source = str(tmp_path / "s.csv")
    hea = Path(source).with_suffix(".hea")
    service = CsvMetadataService()
    for frequency in (256, 512):
        hea.write_text(f"r 2 {frequency} 3\n", encoding="utf-8")
        assert service.resolve(source, DIMENSIONS, NoCapture()).fs_hz == frequency
    invalid = b"r 2 512 4\n"
    hea.write_bytes(invalid)
    result = service.resolve(source, DIMENSIONS, NoCapture())
    assert_error(result, DecodeErrorKind.INVALID_DATA, source, "parse_csv_hea")
    assert hea.read_bytes() == invalid


def test_missing_hea_captures_only_fs_and_second_load_never_captures(tmp_path):
    source = str(tmp_path) + "/./captura ñ con espacios.csv"
    port = Capture(MetadataProvided(CsvSamplingRate(1000.25)))
    service = CsvMetadataService()
    metadata = service.resolve(source, DIMENSIONS, port)
    assert metadata == CsvMetadata("anotasig", DIMENSIONS, 1000.25)
    assert port.requests == [MetadataRequest(source, "capture_csv_sampling_rate", DIMENSIONS)]
    hea = Path(source).with_suffix(".hea")
    assert hea.read_bytes() == b"# anotasig-csv-hea 1\nanotasig 2 1000.25 3\n"
    assert service.resolve(source, DIMENSIONS, NoCapture()) == metadata
    assert list(tmp_path.iterdir()) == [hea]


@pytest.mark.parametrize(("response", "kind"), [
    (MetadataInputError(MetadataInputErrorKind.CANCELLED, "cancelado"), DecodeErrorKind.CANCELLED),
    (MetadataInputError(MetadataInputErrorKind.UNAVAILABLE, "sin interfaz"),
     DecodeErrorKind.UNAVAILABLE),
    *[(MetadataProvided(CsvSamplingRate(fs)), DecodeErrorKind.INVALID_DATA)
      for fs in (0, -1, float("nan"), float("inf"), -float("inf"))],
])
def test_capture_failure_never_creates_hea(tmp_path, response, kind):
    source = str(tmp_path / "s.csv")
    port = Capture(response)
    result = CsvMetadataService().resolve(source, DIMENSIONS, port)
    assert_error(result, kind, source, "capture_csv_sampling_rate")
    assert len(port.requests) == 1
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("dimensions", [
    CsvDimensions(0, 3), CsvDimensions(21, 3), CsvDimensions(2, 0),
])
def test_invalid_observed_dimensions_fail_before_io_or_capture(tmp_path, dimensions):
    source = str(tmp_path / "s.csv")
    result = CsvMetadataService().resolve(source, dimensions, NoCapture())
    assert_error(result, DecodeErrorKind.INVALID_DATA, source, "validate_csv_dimensions")
    assert not list(tmp_path.iterdir())


def test_unreadable_hea_is_unavailable_without_capture(tmp_path, monkeypatch):
    source = str(tmp_path / "s.csv")

    def fail_read(path):
        raise PermissionError("lectura denegada")

    monkeypatch.setattr(Path, "read_bytes", fail_read)
    result = CsvMetadataService().resolve(source, DIMENSIONS, NoCapture())
    assert_error(result, DecodeErrorKind.UNAVAILABLE, source, "read_csv_hea")


def test_invalid_utf8_existing_hea_preserved(tmp_path):
    source = str(tmp_path / "s.csv")
    hea = Path(source).with_suffix(".hea")
    hea.write_bytes(b"r 2 256 3\n\xff")
    result = CsvMetadataService().resolve(source, DIMENSIONS, NoCapture())
    assert_error(result, DecodeErrorKind.INVALID_DATA, source, "parse_csv_hea")
    assert hea.read_bytes() == b"r 2 256 3\n\xff"


def test_dangling_hea_symlink_is_not_absence(tmp_path):
    source = str(tmp_path / "s.csv")
    hea = Path(source).with_suffix(".hea")
    hea.symlink_to(tmp_path / "missing.hea")
    result = CsvMetadataService().resolve(source, DIMENSIONS, NoCapture())
    assert_error(result, DecodeErrorKind.UNAVAILABLE, source, "read_csv_hea")
    assert hea.is_symlink()


@pytest.mark.parametrize("failure", ["temporary", "write", "sync", "publish"])
def test_io_failure_never_leaves_partial_hea(tmp_path, monkeypatch, failure):
    source = str(tmp_path / "s.csv")

    def fail(*args, **kwargs):
        raise OSError("fallo de E/S inyectado")

    if failure == "temporary":
        monkeypatch.setattr(csv_metadata.tempfile, "mkstemp", fail)
    elif failure == "write":
        real_fdopen = csv_metadata.os.fdopen

        class PartialWrite:
            def __init__(self, descriptor, mode):
                self.stream = real_fdopen(descriptor, mode)

            def __enter__(self):
                return self

            def write(self, data):
                self.stream.write(data[:10])
                self.stream.flush()
                raise OSError("escritura interrumpida")

            def __exit__(self, *args):
                self.stream.close()

        monkeypatch.setattr(csv_metadata.os, "fdopen", PartialWrite)
    elif failure == "sync":
        monkeypatch.setattr(csv_metadata.os, "fsync", fail)
    else:
        monkeypatch.setattr(csv_metadata.os, "link", fail)
    port = Capture(MetadataProvided(CsvSamplingRate(256)))
    result = CsvMetadataService().resolve(source, DIMENSIONS, port)
    assert_error(result, DecodeErrorKind.UNAVAILABLE, source, "create_csv_hea")
    assert len(port.requests) == 1
    assert not list(tmp_path.iterdir())


def test_other_actor_creates_hea_during_capture_never_clobbered(tmp_path):
    source = str(tmp_path / "s.csv")
    hea = Path(source).with_suffix(".hea")
    other_bytes = b"otro 2 123 3\n"

    class ConcurrentCapture:
        def request(self, request):
            hea.write_bytes(other_bytes)
            return MetadataProvided(CsvSamplingRate(256))

    result = CsvMetadataService().resolve(source, DIMENSIONS, ConcurrentCapture())
    assert_error(result, DecodeErrorKind.UNAVAILABLE, source, "create_csv_hea")
    assert hea.read_bytes() == other_bytes
    assert list(tmp_path.iterdir()) == [hea]


@pytest.mark.parametrize("response", [
    None, MetadataProvided(256), MetadataProvided(CsvSamplingRate("256")),
])
def test_programmer_payload_type_errors_propagate(tmp_path, response):
    with pytest.raises(TypeError):
        CsvMetadataService().resolve(str(tmp_path / "s.csv"), DIMENSIONS, Capture(response))
    assert not list(tmp_path.iterdir())


def test_unexpected_provider_exception_is_not_hidden(tmp_path):
    class BrokenCapture:
        def request(self, request):
            raise RuntimeError("bug del proveedor")

    with pytest.raises(RuntimeError, match="bug del proveedor"):
        CsvMetadataService().resolve(str(tmp_path / "s.csv"), DIMENSIONS, BrokenCapture())


def test_public_argument_and_serializer_errors_are_explicit(tmp_path):
    with pytest.raises(TypeError):
        CsvMetadataService().resolve(tmp_path / "s.csv", DIMENSIONS, NoCapture())
    with pytest.raises(TypeError):
        parse_hea("r 2 256 3\n", "s.csv", CsvDimensions(True, 3))
    with pytest.raises(ValueError):
        serialize_hea(CsvMetadata("registro con espacios", DIMENSIONS, 256))
    with pytest.raises(ValueError):
        serialize_hea(CsvMetadata("r", DIMENSIONS, 0))
