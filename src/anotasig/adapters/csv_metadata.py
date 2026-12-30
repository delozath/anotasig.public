"""HEA propio para CSV, inspirado en WFDB sin compatibilidad completa.

El consumidor CSV aporta dimensiones observadas; este módulo nunca abre señales.
ACQ obtiene sus metadatos internos y no debe invocar este servicio.
"""

from dataclasses import dataclass
from math import isfinite
import os
from pathlib import Path
import re
import tempfile

from anotasig.ports import (
    DecodeError,
    DecodeErrorKind,
    MetadataInputError,
    MetadataInputErrorKind,
    MetadataInputPort,
    MetadataProvided,
    MetadataRequest,
)


@dataclass(frozen=True, slots=True)
class CsvDimensions:
    """Dimensiones ya observadas por el consumidor CSV, sin muestras."""

    channel_count: int
    sample_count: int


@dataclass(frozen=True, slots=True)
class CsvSamplingRate:
    """Único dato solicitado por captura cuando falta el HEA."""

    fs_hz: float


@dataclass(frozen=True, slots=True)
class CsvChannelDescriptor:
    """Descriptores históricos; no redirigen lecturas ni convierten unidades."""

    reference: str
    column_index: int
    unit: str
    name: str


@dataclass(frozen=True, slots=True)
class CsvMetadata:
    """Valores del HEA; ausencia de canales significa sin descriptores."""

    record_name: str
    dimensions: CsvDimensions
    fs_hz: float
    channels: tuple[CsvChannelDescriptor, ...] = ()


_DECIMAL_INTEGER = re.compile(r"[0-9]+\Z")
_FREQUENCY = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z")


def _dimensions_problem(dimensions: CsvDimensions) -> str | None:
    if not isinstance(dimensions, CsvDimensions):
        raise TypeError("dimensions debe ser CsvDimensions.")
    for value in (dimensions.channel_count, dimensions.sample_count):
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError("Los recuentos deben ser enteros.")
    if not 1 <= dimensions.channel_count <= 20:
        return "El número de canales debe estar entre 1 y 20."
    if dimensions.sample_count <= 0:
        return "El número de muestras debe ser positivo."
    return None


def _frequency_problem(fs_hz: float) -> str | None:
    if isinstance(fs_hz, bool) or not isinstance(fs_hz, (int, float)):
        raise TypeError("fs_hz debe ser int o float.")
    if fs_hz <= 0 or (isinstance(fs_hz, float) and not isfinite(fs_hz)):
        return "fs_hz debe ser positiva y finita."
    return None


def _token_problem(token: str, *, first: bool = False) -> str | None:
    if not isinstance(token, str):
        raise TypeError("Los descriptores deben ser cadenas.")
    if not token or any(character.isspace() for character in token):
        return "Cada descriptor debe ser un token no vacío sin espacios."
    if first and token.startswith("#"):
        return "El primer token de datos no puede iniciar un comentario."
    return None


def _metadata_problem(metadata: CsvMetadata) -> str | None:
    if not isinstance(metadata, CsvMetadata):
        raise TypeError("metadata debe ser CsvMetadata.")
    problem = (
        _dimensions_problem(metadata.dimensions)
        or _frequency_problem(metadata.fs_hz)
        or _token_problem(metadata.record_name, first=True)
    )
    if problem:
        return problem
    if not isinstance(metadata.channels, tuple):
        raise TypeError("channels debe ser una tupla de CsvChannelDescriptor.")
    if metadata.channels and len(metadata.channels) != metadata.dimensions.channel_count:
        return "El bloque descriptivo debe contener una fila por canal."
    for index, channel in enumerate(metadata.channels):
        if not isinstance(channel, CsvChannelDescriptor):
            raise TypeError("channels debe contener CsvChannelDescriptor.")
        if isinstance(channel.column_index, bool) or not isinstance(channel.column_index, int):
            raise TypeError("column_index debe ser entero.")
        if channel.column_index != index:
            return "Los índices descriptivos deben ser consecutivos desde cero."
        problem = (
            _token_problem(channel.reference, first=True)
            or _token_problem(channel.unit)
            or _token_problem(channel.name)
        )
        if problem:
            return problem
    return None


def _error(
    source_file: str,
    operation: str,
    message: str,
    kind: DecodeErrorKind = DecodeErrorKind.INVALID_DATA,
) -> DecodeError:
    return DecodeError(kind, source_file, operation, message)


def parse_hea(
    text: str, source_file: str, observed: CsvDimensions
) -> CsvMetadata | DecodeError:
    """Interpreta texto HEA y contrasta dimensiones; no realiza E/S.

    Datos malformados producen DecodeError; tipos de argumentos incorrectos
    son errores del programador y producen TypeError.
    """
    if not isinstance(source_file, str) or not isinstance(text, str):
        raise TypeError("source_file y text deben ser cadenas.")
    problem = _dimensions_problem(observed)
    if problem:
        return _error(source_file, "validate_csv_dimensions", problem)
    if text.startswith("\ufeff"):
        return _error(source_file, "parse_csv_hea", "UTF-8 con BOM no admitido.")
    text = text.replace("\r\n", "\n")
    if "\r" in text:
        return _error(source_file, "parse_csv_hea", "Se requieren finales LF o CRLF.")
    rows = []
    for line in text.split("\n"):
        line = line.strip(" \t")
        if not line:
            continue
        if line.startswith("#"):
            comment = line[1:].strip(" \t").split()
            if (comment and comment[0] == "anotasig-csv-hea"
                    and comment != ["anotasig-csv-hea", "1"]):
                return _error(source_file, "parse_csv_hea",
                              "Marca o versión HEA no admitida.")
            continue
        rows.append(re.split(r"[ \t]+", line))
    try:
        if not rows or len(rows[0]) != 4:
            raise ValueError("Se requiere una línea de registro de cuatro campos.")
        record, channel_text, frequency_text, sample_text = rows[0]
        if (not _DECIMAL_INTEGER.fullmatch(channel_text)
                or not _DECIMAL_INTEGER.fullmatch(sample_text)):
            raise ValueError("Canales y muestras requieren enteros decimales.")
        if not _FREQUENCY.fullmatch(frequency_text):
            raise ValueError("fs_hz requiere un decimal con punto y exponente opcional.")
        # Conserva enteros sin convertirlos a float ni imponer un máximo ajeno.
        fs_hz = (int(frequency_text) if _DECIMAL_INTEGER.fullmatch(frequency_text)
                 else float(frequency_text))
        channels = []
        for row in rows[1:]:
            if len(row) != 4:
                raise ValueError("Cada fila descriptiva requiere cuatro tokens.")
            reference, column, unit, name = row
            if not column.startswith("csv:") or not _DECIMAL_INTEGER.fullmatch(column[4:]):
                raise ValueError("Cada índice debe tener formato csv:<entero base cero>.")
            channels.append(CsvChannelDescriptor(reference, int(column[4:]), unit, name))
        metadata = CsvMetadata(record, CsvDimensions(int(channel_text), int(sample_text)),
                               fs_hz, tuple(channels))
        problem = _metadata_problem(metadata)
        if problem:
            raise ValueError(problem)
        if metadata.dimensions != observed:
            raise ValueError(
                f"Dimensiones HEA {metadata.dimensions} distintas de las observadas {observed}."
            )
    except ValueError as error:
        return _error(source_file, "parse_csv_hea", str(error))
    return metadata


def serialize_hea(metadata: CsvMetadata) -> str:
    """Serializa valores/descriptores con versión 1 y LF, sin comentarios libres.

    La entrada programática debe cumplir el contrato: TypeError para tipos y
    ValueError para valores inválidos. No se reescribe ningún archivo existente.
    """
    problem = _metadata_problem(metadata)
    if problem:
        raise ValueError(problem)
    dimensions = metadata.dimensions
    rows = [
        "# anotasig-csv-hea 1",
        f"{metadata.record_name} {dimensions.channel_count} "
        f"{metadata.fs_hz} {dimensions.sample_count}",
    ]
    rows.extend(f"{channel.reference} csv:{channel.column_index} {channel.unit} {channel.name}"
                for channel in metadata.channels)
    return "\n".join(rows) + "\n"


def _create_hea(path: Path, text: str) -> None:
    """Publica sólo bytes completos mediante enlace exclusivo en el mismo dir."""
    descriptor, temporary = tempfile.mkstemp(
        prefix=".anotasig-hea-", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(descriptor, "wb") as stream:
            data = text.encode("utf-8")
            if stream.write(data) != len(data):
                raise OSError("Escritura HEA incompleta.")
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path)  # EEXIST nunca reemplaza el archivo de otro actor.
    finally:
        os.unlink(temporary)


class CsvMetadataService:
    """Política exclusiva del consumidor CSV, sin dispatcher de formatos."""

    def resolve(
        self,
        source_file: str,
        observed: CsvDimensions,
        metadata_input_port: MetadataInputPort[CsvDimensions, CsvSamplingRate],
    ) -> CsvMetadata | DecodeError:
        """Lee el vecino .hea o captura fs y confirma sólo tras crearlo completo."""
        if not isinstance(source_file, str):
            raise TypeError("source_file debe ser una cadena.")
        problem = _dimensions_problem(observed)
        if problem:
            return _error(source_file, "validate_csv_dimensions", problem)
        hea_path = Path(source_file).with_suffix(".hea")
        try:
            data = hea_path.read_bytes()
        except FileNotFoundError:
            # Un enlace roto es un HEA existente ilegible, no ausencia de HEA.
            try:
                hea_path.lstat()
            except FileNotFoundError:
                pass
            except OSError as error:
                return _error(source_file, "read_csv_hea", str(error), DecodeErrorKind.UNAVAILABLE)
            else:
                return _error(source_file, "read_csv_hea", "HEA existente no legible.",
                              DecodeErrorKind.UNAVAILABLE)
        except OSError as error:
            return _error(source_file, "read_csv_hea", str(error), DecodeErrorKind.UNAVAILABLE)
        else:
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError as error:
                return _error(source_file, "parse_csv_hea", str(error))
            return parse_hea(text, source_file, observed)

        request = MetadataRequest(source_file, "capture_csv_sampling_rate", observed)
        response = metadata_input_port.request(request)
        if isinstance(response, MetadataInputError):
            if response.kind is MetadataInputErrorKind.CANCELLED:
                kind = DecodeErrorKind.CANCELLED
            elif response.kind is MetadataInputErrorKind.UNAVAILABLE:
                kind = DecodeErrorKind.UNAVAILABLE
            else:
                raise TypeError("Categoría de error de captura no admitida por S03.")
            return _error(source_file, request.operation, response.message, kind)
        if (not isinstance(response, MetadataProvided)
                or not isinstance(response.payload, CsvSamplingRate)):
            raise TypeError(
                "La captura debe devolver MetadataProvided[CsvSamplingRate] o MetadataInputError."
            )
        problem = _frequency_problem(response.payload.fs_hz)
        if problem:
            return _error(source_file, request.operation, problem)
        metadata = CsvMetadata("anotasig", observed, response.payload.fs_hz)
        try:
            _create_hea(hea_path, serialize_hea(metadata))
        except OSError as error:
            return _error(source_file, "create_csv_hea", str(error), DecodeErrorKind.UNAVAILABLE)
        return metadata
