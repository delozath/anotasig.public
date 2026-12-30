"""CSV de canales por columna, sin cabeceras ni transformaciones de amplitud."""

from dataclasses import dataclass
from hashlib import sha256
from math import isfinite
from pathlib import Path
import re

from anotasig.adapters.csv_metadata import (
    CsvDimensions,
    CsvMetadataService,
    CsvSamplingRate,
)
from anotasig.domain import Channel, Study
from anotasig.ports import DecodeError, DecodeErrorKind, MetadataInputPort


_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z")
_NON_FINITE_TOKENS = frozenset((
    "nan", "+nan", "-nan",
    "inf", "+inf", "-inf",
    "infinity", "+infinity", "-infinity",
))


@dataclass(frozen=True, slots=True)
class _ParsedColumn:
    samples: tuple[float, ...]
    replaced_sample_indices: tuple[int, ...]


def _invalid(source_file: str, operation: str, message: str) -> DecodeError:
    return DecodeError(DecodeErrorKind.INVALID_DATA, source_file, operation, message)


def _parse_columns(data: bytes, source_file: str) -> list[_ParsedColumn] | DecodeError:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        return _invalid(source_file, "parse_csv", str(error))
    if text.startswith("\ufeff"):
        return _invalid(source_file, "parse_csv", "UTF-8 con BOM no admitido.")
    text = text.replace("\r\n", "\n")
    if "\r" in text:
        return _invalid(source_file, "parse_csv", "Se requieren finales LF o CRLF.")
    if not text:
        return _invalid(source_file, "validate_csv_dimensions", "Se requiere al menos una muestra.")
    rows = text.split("\n")
    if rows[-1] == "":
        rows.pop()  # Un único salto final termina la última fila, no añade otra.
    columns: list[list[float | None]] = []
    for row_index, row in enumerate(rows, start=1):
        fields = row.split(",")
        if not columns:
            if not 1 <= len(fields) <= 20:
                return _invalid(source_file, "validate_csv_dimensions",
                                "Se requieren de 1 a 20 columnas/canales.")
            columns = [[] for _ in fields]
        elif len(fields) != len(columns):
            return _invalid(source_file, "validate_csv_dimensions",
                            f"Ancho desigual en fila {row_index}: "
                            f"{len(fields)} columnas; se esperaban {len(columns)}.")
        for column_index, field in enumerate(fields):
            token = field.strip(" \t")
            if not token or token.lower() in _NON_FINITE_TOKENS:
                columns[column_index].append(None)
                continue
            if not _NUMBER.fullmatch(token):
                return _invalid(source_file, "parse_csv",
                                f"Decimal ASCII inválido en fila {row_index}, "
                                f"columna {column_index + 1}.")
            value = float(token)
            if not isfinite(value):
                columns[column_index].append(None)
                continue
            columns[column_index].append(value)
    parsed: list[_ParsedColumn] = []
    for column_index, column in enumerate(columns):
        finite_values = tuple(value for value in column if value is not None)
        if not finite_values:
            return _invalid(
                source_file,
                "parse_csv",
                f"El canal {column_index + 1} no contiene valores finitos.",
            )
        replacement = max(finite_values)
        replaced_indices = tuple(
            sample_index for sample_index, value in enumerate(column)
            if value is None
        )
        parsed.append(_ParsedColumn(
            tuple(replacement if value is None else value for value in column),
            replaced_indices,
        ))
    return parsed


class CsvDecoder:
    """Entrega Study S02 con fs explícita S04 y errores previstos del puerto S03."""

    def decode(
        self,
        source_file: str,
        metadata_input_port: MetadataInputPort[CsvDimensions, CsvSamplingRate],
    ) -> Study[float] | DecodeError:
        """Valida señales antes de HEA; hashea exactamente los bytes interpretados.

        La ruta textual se conserva sin normalizar. Sólo fallos conocidos de E/S,
        datos y validación producen DecodeError; errores de programación se propagan.
        """
        if not isinstance(source_file, str):
            raise TypeError("source_file debe ser una cadena.")
        try:
            data = Path(source_file).read_bytes()
        except OSError as error:
            return DecodeError(DecodeErrorKind.UNAVAILABLE, source_file,
                               "read_csv", str(error))
        columns = _parse_columns(data, source_file)
        if isinstance(columns, DecodeError):
            return columns
        observed = CsvDimensions(len(columns), len(columns[0].samples))
        metadata = CsvMetadataService().resolve(source_file, observed, metadata_input_port)
        if isinstance(metadata, DecodeError):
            return metadata
        try:
            return Study(
                source_file=source_file,
                source_format="csv",
                file_sha256=sha256(data).hexdigest(),
                channels=(
                    Channel(
                        column.samples,
                        metadata.fs_hz,
                        name=(metadata.channels[index].name if metadata.channels else None),
                        replaced_sample_indices=column.replaced_sample_indices,
                    )
                    for index, column in enumerate(columns)
                ),
            )
        except ValueError as error:
            return _invalid(source_file, "build_csv_study", str(error))
