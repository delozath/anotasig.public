from __future__ import annotations

import builtins
import gc
import hashlib
from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest

from anotasig.adapters import acq_decoder
from anotasig.adapters.acq_decoder import AcqDecoder
from anotasig.domain import Study
from anotasig.ports import DecodeError, DecodeErrorKind


FIXTURE = Path(__file__).parents[1] / "data" / "test_A.acq"
FIXTURE_SHA256 = "7d697d38c1a6e2174d1da246e2728da9cb40e96a46fa1888109a20803663a763"
ORDERED_VALUES_AT_12345 = (
    90.13115605221519,
    89.30834033821202,
    -0.11260986328125,
    -0.02349853515625,
    68.47925505569678,
    69.49480412679426,
    -17.791748046875,
    -0.13824462890625,
)


class MetadataPortThatMustNotBeCalled:
    def __init__(self) -> None:
        self.call_count = 0

    def request(self, request: object) -> object:
        self.call_count += 1
        raise AssertionError("ACQ no debe solicitar metadatos externos")


def _study_summary(study: Study[float]) -> tuple[object, ...]:
    return (
        study.file_sha256,
        study.channel_count,
        study.sample_count,
        study.fs_hz,
        tuple(study.sample(channel_index, 12345) for channel_index in range(8)),
    )


def test_real_fixture_and_contradictory_hea_have_identical_signal_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    decoder = AcqDecoder()
    metadata_port = MetadataPortThatMustNotBeCalled()
    source_file = str(FIXTURE)

    assert not FIXTURE.with_suffix(".hea").exists()
    without_hea = decoder.decode(source_file, metadata_port)

    assert isinstance(without_hea, Study)
    assert without_hea.source_file == source_file
    assert without_hea.source_format == "ACQ"
    assert without_hea.file_sha256 == FIXTURE_SHA256
    assert without_hea.channel_count == 8
    assert tuple(channel.name for channel in without_hea.channels) == (
        "SpO2_1", "SpO2_2", "PPG_1", "PPG_2",
        "FFC_1", "FFC_2", "BP", "ECG",
    )
    assert without_hea.sample_count == 907_853
    assert without_hea.fs_hz == 1000.0
    assert without_hea.sample(0, 0) == 90.13115605221519
    assert without_hea.sample(0, 453_926) == 125.73628485957278
    assert without_hea.sample(0, 907_852) == 90.11956709849683
    assert tuple(
        without_hea.sample(channel_index, 12_345) for channel_index in range(8)
    ) == ORDERED_VALUES_AT_12345
    without_hea_summary = _study_summary(without_hea)
    del without_hea
    gc.collect()

    copied_acq = tmp_path / "contradictory.acq"
    shutil.copyfile(FIXTURE, copied_acq)
    copied_acq.with_suffix(".hea").write_text(
        "contradictory 1 1 1\ncontradictory 1 1 1\n", encoding="utf-8"
    )
    copied_acq.with_suffix(".yaml").write_text(
        "study_sha256: contradictory\n", encoding="utf-8"
    )

    real_open = builtins.open
    opened_paths: list[str] = []

    def tracked_open(file: object, *args: object, **kwargs: object) -> object:
        path = str(file)
        opened_paths.append(path)
        if path.endswith((".hea", ".yaml")):
            raise AssertionError("AcqDecoder intentó consultar un sidecar")
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", tracked_open)
    with_hea = decoder.decode(str(copied_acq), metadata_port)

    assert isinstance(with_hea, Study)
    assert with_hea.source_file == str(copied_acq)
    assert _study_summary(with_hea) == without_hea_summary
    assert opened_paths == [str(copied_acq)]
    assert metadata_port.call_count == 0


def test_changed_acq_bytes_change_identity(tmp_path: Path) -> None:
    changed_acq = tmp_path / "changed.acq"
    shutil.copyfile(FIXTURE, changed_acq)
    with changed_acq.open("ab") as stream:
        stream.write(b"\x00")
    with changed_acq.open("rb") as stream:
        changed_sha256 = hashlib.file_digest(stream, "sha256").hexdigest()

    result = AcqDecoder().decode(
        str(changed_acq), MetadataPortThatMustNotBeCalled()
    )

    assert isinstance(result, Study)
    assert result.file_sha256 == changed_sha256
    assert result.file_sha256 != FIXTURE_SHA256
    assert result.channel_count == 8
    assert result.sample_count == 907_853
    assert result.fs_hz == 1000.0


@pytest.mark.parametrize("source_kind", ["missing", "directory"])
def test_unavailable_source_returns_typed_error(
    tmp_path: Path, source_kind: str
) -> None:
    source = tmp_path / "source.acq"
    if source_kind == "directory":
        source.mkdir()
    metadata_port = MetadataPortThatMustNotBeCalled()

    result = AcqDecoder().decode(str(source), metadata_port)

    assert result == DecodeError(
        kind=DecodeErrorKind.UNAVAILABLE,
        source_file=str(source),
        operation="read_acq_source",
        message="No se pudo leer la fuente ACQ.",
    )
    assert metadata_port.call_count == 0


def test_permission_failure_returns_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_file = "restricted.acq"
    metadata_port = MetadataPortThatMustNotBeCalled()

    def deny_open(file: object, *args: object, **kwargs: object) -> object:
        raise PermissionError("permission denied by test double")

    monkeypatch.setattr(builtins, "open", deny_open)

    result = AcqDecoder().decode(source_file, metadata_port)

    assert result == DecodeError(
        kind=DecodeErrorKind.UNAVAILABLE,
        source_file=source_file,
        operation="read_acq_source",
        message="No se pudo leer la fuente ACQ.",
    )
    assert metadata_port.call_count == 0


def test_malformed_source_returns_invalid_data(tmp_path: Path) -> None:
    source = tmp_path / "malformed.acq"
    source.write_bytes(b"not-an-acq-file")

    result = AcqDecoder().decode(
        str(source), MetadataPortThatMustNotBeCalled()
    )

    assert result == DecodeError(
        kind=DecodeErrorKind.INVALID_DATA,
        source_file=str(source),
        operation="decode_acq",
        message="La fuente ACQ no contiene un estudio válido.",
    )


@pytest.mark.parametrize(
    "datafile",
    [
        SimpleNamespace(
            graph_header=SimpleNamespace(file_revision=0), channels=[]
        ),
        SimpleNamespace(
            graph_header=SimpleNamespace(file_revision=108), channels=[]
        ),
        SimpleNamespace(
            graph_header=SimpleNamespace(file_revision=108),
            channels=[
                SimpleNamespace(data=(), samples_per_second=1000.0),
            ],
        ),
        SimpleNamespace(
            graph_header=SimpleNamespace(file_revision=108),
            channels=[
                SimpleNamespace(data=(1.0, 2.0), samples_per_second=1000.0),
                SimpleNamespace(data=(1.0,), samples_per_second=1000.0),
            ],
        ),
        SimpleNamespace(
            graph_header=SimpleNamespace(file_revision=108),
            channels=[
                SimpleNamespace(data=(1.0,), samples_per_second=1000.0),
                SimpleNamespace(data=(2.0,), samples_per_second=500.0),
            ],
        ),
    ],
)
def test_invalid_internal_metadata_or_invariants_return_invalid_data(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    datafile: SimpleNamespace,
) -> None:
    source = tmp_path / "source.acq"
    source.write_bytes(b"reader-double-input")
    monkeypatch.setattr(acq_decoder.bioread, "read_file", lambda stream: datafile)

    result = AcqDecoder().decode(
        str(source), MetadataPortThatMustNotBeCalled()
    )

    assert isinstance(result, DecodeError)
    assert result.kind is DecodeErrorKind.INVALID_DATA
    assert result.source_file == str(source)
    assert result.operation in {"validate_acq_metadata", "validate_acq_study"}


def test_unexpected_reader_failure_propagates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source.acq"
    source.write_bytes(b"reader-double-input")

    def fail_unexpectedly(stream: object) -> object:
        raise RuntimeError("unexpected reader failure")

    monkeypatch.setattr(acq_decoder.bioread, "read_file", fail_unexpectedly)

    with pytest.raises(RuntimeError, match="unexpected reader failure"):
        AcqDecoder().decode(str(source), MetadataPortThatMustNotBeCalled())


def test_source_file_must_be_text() -> None:
    with pytest.raises(TypeError, match="source_file"):
        AcqDecoder().decode(123, MetadataPortThatMustNotBeCalled())  # type: ignore[arg-type]
