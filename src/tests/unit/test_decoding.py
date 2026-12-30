"""Conformidad sintética del puerto; los dobles no abren archivos."""

from typing import TypeVar

from anotasig.domain import Channel, Study
from anotasig.ports import (
    DecodeError,
    DecodeErrorKind,
    Decoder,
    MetadataInputError,
    MetadataInputErrorKind,
    MetadataInputPort,
    MetadataProvided,
    MetadataRequest,
)


Sample = TypeVar("Sample")
Query = TypeVar("Query")
Metadata = TypeVar("Metadata")
SOURCE_FILE = "/datos sintéticos/estudio üñí.signal"


def _consume(
    decoder: Decoder[Sample, Query, Metadata],
    source_file: str,
    metadata_input_port: MetadataInputPort[Query, Metadata],
) -> Study[Sample] | DecodeError:
    return decoder.decode(source_file, metadata_input_port)


def _build_study(
    source_file: str, samples: tuple[tuple[Sample, ...], ...], fs_hz: float
) -> Study[Sample] | DecodeError:
    try:
        return Study(
            source_file=source_file,
            source_format="synthetic",
            file_sha256="a" * 64,
            channels=[Channel(values, fs_hz=fs_hz) for values in samples],
        )
    except ValueError as error:
        return DecodeError(
            kind=DecodeErrorKind.INVALID_DATA,
            source_file=source_file,
            operation="decode",
            message=str(error),
        )


class _FixedSyntheticDecoder:
    def __init__(self, samples: tuple[tuple[object, ...], ...], fs_hz: float = 4):
        self.samples = samples
        self.fs_hz = fs_hz
        self.received_paths: list[str] = []

    def decode(
        self, source_file: str, metadata_input_port: MetadataInputPort[int, float]
    ) -> Study[object] | DecodeError:
        self.received_paths.append(source_file)
        return _build_study(source_file, self.samples, self.fs_hz)


class _CapturingSyntheticDecoder:
    def __init__(self, samples: tuple[tuple[object, ...], ...]):
        self.samples = samples
        self.received_paths: list[str] = []

    def decode(
        self, source_file: str, metadata_input_port: MetadataInputPort[int, float]
    ) -> Study[object] | DecodeError:
        self.received_paths.append(source_file)
        request = MetadataRequest(
            source_file=source_file,
            operation="capture_metadata",
            payload=len(self.samples),
        )
        response = metadata_input_port.request(request)
        if isinstance(response, MetadataInputError):
            kind = {
                MetadataInputErrorKind.CANCELLED: DecodeErrorKind.CANCELLED,
                MetadataInputErrorKind.UNAVAILABLE: DecodeErrorKind.UNAVAILABLE,
            }[response.kind]
            return DecodeError(
                kind=kind,
                source_file=source_file,
                operation=request.operation,
                message=response.message,
            )
        return _build_study(source_file, self.samples, response.payload)


class _RecordingMetadataInput:
    def __init__(self, response: MetadataProvided[float] | MetadataInputError):
        self.response = response
        self.requests: list[MetadataRequest[int]] = []

    def request(
        self, request: MetadataRequest[int]
    ) -> MetadataProvided[float] | MetadataInputError:
        self.requests.append(request)
        return self.response


class _UnusedMetadataInput:
    def request(
        self, request: MetadataRequest[int]
    ) -> MetadataProvided[float] | MetadataInputError:
        raise AssertionError("Este doble no necesita capturar metadatos.")


def _check_interchangeable_decoders(channel_count: int) -> None:
    originals = tuple(
        (float(channel), channel + 0.25, -channel - 0.5)
        for channel in range(channel_count)
    )
    captured = _RecordingMetadataInput(MetadataProvided[float](4))
    fixed_decoder = _FixedSyntheticDecoder(originals)
    capturing_decoder = _CapturingSyntheticDecoder(originals)
    adapters: tuple[tuple[Decoder[object, int, float], MetadataInputPort[int, float]], ...] = (
        (fixed_decoder, _UnusedMetadataInput()),
        (capturing_decoder, captured),
    )
    for decoder, metadata_input in adapters:
        result = _consume(decoder, SOURCE_FILE, metadata_input)

        assert isinstance(result, Study)
        assert result.source_file == SOURCE_FILE
        assert result.source_format == "synthetic"
        assert result.file_sha256 == "a" * 64
        assert result.channel_count == channel_count
        assert result.sample_count == 3
        assert result.fs_hz == 4
        assert tuple(result.time(index) for index in range(3)) == (0, 0.25, 0.5)
        for channel_index, values in enumerate(originals):
            channel = result.channel(channel_index)
            assert channel.sample_count == result.sample_count
            assert channel.fs_hz == result.fs_hz
            for sample_index, original in enumerate(values):
                assert result.sample(channel_index, sample_index) is original

    assert fixed_decoder.received_paths == [SOURCE_FILE]
    assert capturing_decoder.received_paths == [SOURCE_FILE]
    assert captured.requests == [
        MetadataRequest(SOURCE_FILE, "capture_metadata", channel_count)
    ]


def test_one_channel_with_interchangeable_decoders():
    _check_interchangeable_decoders(1)


def test_six_channels_with_interchangeable_decoders():
    _check_interchangeable_decoders(6)


def test_twenty_channels_with_interchangeable_decoders():
    _check_interchangeable_decoders(20)


def _check_metadata_failure(
    input_kind: MetadataInputErrorKind, decode_kind: DecodeErrorKind
) -> None:
    metadata_input = _RecordingMetadataInput(
        MetadataInputError(input_kind, "Captura sintética interrumpida.")
    )
    decoder = _CapturingSyntheticDecoder(((1, 2),))

    result = _consume(decoder, SOURCE_FILE, metadata_input)

    assert isinstance(result, DecodeError)
    assert result.kind is decode_kind
    assert result.source_file == SOURCE_FILE
    assert result.operation == "capture_metadata"
    assert result.message == "Captura sintética interrumpida."
    assert decoder.received_paths == [SOURCE_FILE]
    assert metadata_input.requests == [MetadataRequest(SOURCE_FILE, "capture_metadata", 1)]


def test_cancelled_metadata_is_a_typed_decode_failure():
    _check_metadata_failure(MetadataInputErrorKind.CANCELLED, DecodeErrorKind.CANCELLED)


def test_unavailable_metadata_is_a_typed_decode_failure():
    _check_metadata_failure(MetadataInputErrorKind.UNAVAILABLE, DecodeErrorKind.UNAVAILABLE)


def test_invalid_study_is_rejected_by_the_model_and_returned_as_data():
    decoder = _FixedSyntheticDecoder(((1, 2), (3,)))

    result = _consume(decoder, SOURCE_FILE, _UnusedMetadataInput())

    assert isinstance(result, DecodeError)
    assert result.kind is DecodeErrorKind.INVALID_DATA
    assert result.source_file == SOURCE_FILE
    assert result.operation == "decode"
    assert result.message == "Todos los canales deben compartir N."


def test_programming_type_errors_are_not_wrapped_as_decode_failures():
    import pytest

    decoder = _FixedSyntheticDecoder(((1, 2),), fs_hz="bug")  # type: ignore[arg-type]

    with pytest.raises(TypeError):
        _consume(decoder, SOURCE_FILE, _UnusedMetadataInput())
