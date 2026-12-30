"""Subconjunto YAML 1.2 seguro y almacenamiento atómico de anotaciones."""

from __future__ import annotations

import json
from hashlib import sha256
from math import isfinite
import os
from pathlib import Path
import re
import tempfile
from typing import TypeAlias

from anotasig.domain import (
    AnnotationState,
    FiducialAnnotation,
    IntervalAnnotation,
    MarkerDefinition,
    MarkerKind,
)
from anotasig.ports.annotation_storage import (
    SCHEMA_VERSION,
    AnnotationDocument,
    AnnotationLoadResult,
    AnnotationSaveResult,
    AnnotationStorageError,
    AnnotationStorageErrorKind,
)


_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?\Z")
_KEY = re.compile(r"[a-z][a-z0-9_]*\Z")
_PREVIOUS_RATE_COMMENT = re.compile(r"# previous_sampling_rate: (.+)\Z")
_PHYSICAL_LINE_END = re.compile(r"\r\n?|\n")
_TOP_LEVEL_KEYS = {
    "schema_version",
    "study_sha256",
    "sampling_rate",
    "n_channels",
    "n_samples",
    "visible_channel_indices",
    "definitions",
    "annotations",
}
_DEFINITION_KEYS = {"type_id", "kind", "label", "numeric_value"}
_V2_FIDUCIAL_KEYS = {"type_id", "channel_index", "sample_indexes"}
_V2_INTERVAL_KEYS = {"type_id", "channel_index", "sample_ranges"}
_V2_RANGE_KEYS = {"start_index", "end_exclusive"}

_Scalar: TypeAlias = str | int | float


class _YamlParseError(ValueError):
    pass


class _YamlSchemaError(ValueError):
    pass


def _path(path: object) -> str:
    if not isinstance(path, str):
        raise TypeError("path debe ser una cadena.")
    if path == "":
        raise ValueError("path no puede estar vacío.")
    return path


def _number(token: str, *, line_number: int) -> int | float:
    if _NUMBER.fullmatch(token) is None:
        raise _YamlParseError(
            f"Línea {line_number}: se esperaba un número JSON finito."
        )
    if "." not in token and "e" not in token.lower():
        return int(token)
    value = float(token)
    if not isfinite(value):
        raise _YamlParseError(f"Línea {line_number}: número no finito.")
    return value


def _scalar(token: str, *, line_number: int) -> _Scalar:
    if token.startswith('"'):
        try:
            value = json.loads(token)
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise _YamlParseError(
                f"Línea {line_number}: cadena JSON inválida."
            ) from error
        if not isinstance(value, str):
            raise _YamlParseError(
                f"Línea {line_number}: sólo se admiten cadenas o números."
            )
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as error:
            raise _YamlParseError(
                f"Línea {line_number}: cadena fuera de Unicode UTF-8."
            ) from error
        return value
    return _number(token, line_number=line_number)


def _mapping_entry(content: str, *, line_number: int) -> tuple[str, str]:
    key, separator, remainder = content.partition(":")
    if separator == "" or _KEY.fullmatch(key) is None:
        raise _YamlParseError(f"Línea {line_number}: mapping inválido.")
    return key, remainder.strip(" ")


def _sequence(
    lines: list[str], start: int
) -> tuple[list[dict[str, object]], int]:
    """Leer listas de mappings y las dos listas anidadas aprobadas por v2."""

    items: list[dict[str, object]] = []
    current: dict[str, object] | None = None
    nested_key: str | None = None
    index = start
    while index < len(lines):
        raw = lines[index]
        line_number = index + 1
        if "\t" in raw:
            raise _YamlParseError(f"Línea {line_number}: tabuladores no admitidos.")
        if raw.strip(" ") == "" or raw.lstrip(" ").startswith("#"):
            index += 1
            continue
        indentation = len(raw) - len(raw.lstrip(" "))
        if indentation == 0:
            break
        content = raw[indentation:]
        if indentation == 2 and content.startswith("- "):
            if current is not None:
                items.append(current)
            current = {}
            nested_key = None
            key, token = _mapping_entry(content[2:], line_number=line_number)
        elif indentation == 4 and current is not None:
            key, token = _mapping_entry(content, line_number=line_number)
            nested_key = None
        elif (
            indentation == 6
            and current is not None
            and nested_key in {"sample_indexes", "sample_ranges"}
            and content.startswith("- ")
        ):
            nested = current[nested_key]
            if not isinstance(nested, list):
                raise _YamlParseError(
                    f"Línea {line_number}: lista anidada inválida."
                )
            token = content[2:]
            if nested_key == "sample_indexes":
                if token == "":
                    raise _YamlParseError(
                        f"Línea {line_number}: índice ausente."
                    )
                nested.append(_scalar(token, line_number=line_number))
            else:
                key, token = _mapping_entry(token, line_number=line_number)
                if token == "":
                    raise _YamlParseError(
                        f"Línea {line_number}: valor de rango ausente."
                    )
                nested.append({key: _scalar(token, line_number=line_number)})
            index += 1
            continue
        elif (
            indentation == 8
            and current is not None
            and nested_key == "sample_ranges"
        ):
            nested = current[nested_key]
            if not isinstance(nested, list) or not nested:
                raise _YamlParseError(
                    f"Línea {line_number}: rango anidado inválido."
                )
            last_range = nested[-1]
            if not isinstance(last_range, dict):
                raise _YamlParseError(
                    f"Línea {line_number}: rango anidado inválido."
                )
            key, token = _mapping_entry(content, line_number=line_number)
            if token == "":
                raise _YamlParseError(
                    f"Línea {line_number}: valor de rango ausente."
                )
            if key in last_range:
                raise _YamlParseError(
                    f"Línea {line_number}: clave duplicada {key!r}."
                )
            last_range[key] = _scalar(token, line_number=line_number)
            index += 1
            continue
        else:
            raise _YamlParseError(
                f"Línea {line_number}: indentación o elemento de lista inválido."
            )
        if key in current:
            raise _YamlParseError(
                f"Línea {line_number}: clave duplicada {key!r}."
            )
        if token == "":
            if key not in {"sample_indexes", "sample_ranges"}:
                raise _YamlParseError(
                    f"Línea {line_number}: valor escalar ausente."
                )
            current[key] = []
            nested_key = key
        else:
            current[key] = _scalar(token, line_number=line_number)
        index += 1
    if current is not None:
        items.append(current)
    if not items:
        raise _YamlParseError(
            f"Línea {start}: una lista vacía debe escribirse como []."
        )
    return items, index


def _scalar_sequence(lines: list[str], start: int) -> tuple[list[_Scalar], int]:
    values: list[_Scalar] = []
    index = start
    while index < len(lines):
        raw = lines[index]
        line_number = index + 1
        if raw.strip(" ") == "":
            index += 1
            continue
        if not raw.startswith(" "):
            break
        if not raw.startswith("  - ") or raw.startswith("   "):
            raise _YamlParseError(
                f"Línea {line_number}: elemento escalar con indentación inválida."
            )
        token = raw[4:]
        if token == "":
            raise _YamlParseError(
                f"Línea {line_number}: valor de lista ausente."
            )
        values.append(_scalar(token, line_number=line_number))
        index += 1
    if not values:
        raise _YamlParseError(
            f"Línea {start}: una lista vacía debe escribirse como []."
        )
    return values, index


def _parse(text: str) -> tuple[dict[str, object], int | float | None]:
    if text.startswith("\ufeff"):
        raise _YamlParseError("No se admite BOM UTF-8.")
    lines = _PHYSICAL_LINE_END.split(text)
    values: dict[str, object] = {}
    previous_sampling_rate: int | float | None = None
    previous_comment_seen = False
    last_data_key: str | None = None
    index = 0
    while index < len(lines):
        raw = lines[index]
        line_number = index + 1
        if "\t" in raw:
            raise _YamlParseError(f"Línea {line_number}: tabuladores no admitidos.")
        if raw.strip(" ") == "":
            index += 1
            continue
        if raw.startswith("#"):
            match = _PREVIOUS_RATE_COMMENT.fullmatch(raw)
            if match is not None:
                if previous_comment_seen:
                    raise _YamlParseError(
                        f"Línea {line_number}: comentario de frecuencia duplicado."
                    )
                if last_data_key != "sampling_rate":
                    raise _YamlSchemaError(
                        "previous_sampling_rate debe estar junto a sampling_rate."
                    )
                previous_sampling_rate = _number(
                    match.group(1), line_number=line_number
                )
                previous_comment_seen = True
            elif raw.startswith("# previous_sampling_rate:"):
                raise _YamlParseError(
                    f"Línea {line_number}: comentario de frecuencia inválido."
                )
            index += 1
            continue
        if raw.startswith(" "):
            raise _YamlParseError(
                f"Línea {line_number}: contenido superior con indentación."
            )
        key, token = _mapping_entry(raw, line_number=line_number)
        if key in values:
            raise _YamlParseError(f"Línea {line_number}: clave duplicada {key!r}.")
        if key in {"definitions", "annotations"}:
            if token == "[]":
                values[key] = []
                index += 1
            elif token == "":
                values[key], index = _sequence(lines, index + 1)
            else:
                raise _YamlParseError(
                    f"Línea {line_number}: {key} debe ser lista en bloque o []."
                )
        elif key == "visible_channel_indices":
            if token == "[]":
                values[key] = []
                index += 1
            elif token == "":
                values[key], index = _scalar_sequence(lines, index + 1)
            else:
                raise _YamlParseError(
                    f"Línea {line_number}: {key} debe ser lista en bloque o []."
                )
        else:
            if token == "":
                raise _YamlParseError(f"Línea {line_number}: valor ausente.")
            values[key] = _scalar(token, line_number=line_number)
            index += 1
        last_data_key = key
    return values, previous_sampling_rate


def _exact_keys(
    mapping: dict[str, object], expected: set[str], *, context: str
) -> None:
    actual = set(mapping)
    if actual != expected:
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        raise _YamlSchemaError(
            f"{context}: claves incompatibles; faltantes={missing}, extras={extra}."
        )


def _integer(value: object, *, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _YamlSchemaError(f"{name} debe ser un entero.")
    return value


def _text(value: object, *, name: str) -> str:
    if not isinstance(value, str):
        raise _YamlSchemaError(f"{name} debe ser una cadena JSON entrecomillada.")
    return value


def _definitions(raw: object) -> tuple[MarkerDefinition, ...]:
    if not isinstance(raw, list):
        raise _YamlSchemaError("definitions debe ser una lista.")
    result: list[MarkerDefinition] = []
    for position, item in enumerate(raw):
        if not isinstance(item, dict):
            raise _YamlSchemaError(f"definitions[{position}] debe ser mapping.")
        _exact_keys(item, _DEFINITION_KEYS, context=f"definitions[{position}]")
        try:
            kind = MarkerKind(_text(item["kind"], name="kind"))
            result.append(
                MarkerDefinition(
                    _text(item["type_id"], name="type_id"),
                    kind,
                    _text(item["label"], name="label"),
                    item["numeric_value"],
                )
            )
        except _YamlSchemaError:
            raise
        except (TypeError, ValueError) as error:
            raise _YamlSchemaError(
                f"definitions[{position}] no es válida: {error}"
            ) from error
    return tuple(result)


def _internal_annotation_id(
    *, type_id: str, channel_index: int, geometry: str, position: int
) -> str:
    payload = f"v2\0{type_id}\0{channel_index}\0{geometry}\0{position}".encode(
        "utf-8"
    )
    return f"a-v2-{sha256(payload).hexdigest()}"


def _annotations_v2(
    raw: object,
    definitions: tuple[MarkerDefinition, ...],
) -> tuple[FiducialAnnotation | IntervalAnnotation, ...]:
    if not isinstance(raw, list):
        raise _YamlSchemaError("annotations debe ser una lista.")
    definitions_by_id = {
        definition.type_id: definition for definition in definitions
    }
    seen_groups: set[tuple[str, int]] = set()
    result: list[FiducialAnnotation | IntervalAnnotation] = []
    for group_position, item in enumerate(raw):
        context = f"annotations[{group_position}]"
        if not isinstance(item, dict):
            raise _YamlSchemaError(f"{context} debe ser mapping.")
        type_id = _text(item.get("type_id"), name="type_id")
        channel_index = _integer(
            item.get("channel_index"), name="channel_index"
        )
        definition = definitions_by_id.get(type_id)
        if definition is None:
            raise _YamlSchemaError(
                f"{context} referencia una definición inexistente: {type_id!r}."
            )
        group = (type_id, channel_index)
        if group in seen_groups:
            raise _YamlSchemaError(
                f"{context} duplica el grupo de tipo/canal {group!r}."
            )
        seen_groups.add(group)
        if definition.kind in (MarkerKind.FIDUCIAL, MarkerKind.POINT_EVENT):
            _exact_keys(item, _V2_FIDUCIAL_KEYS, context=context)
            sample_indexes = item["sample_indexes"]
            if not isinstance(sample_indexes, list) or not sample_indexes:
                raise _YamlSchemaError(
                    f"{context}.sample_indexes debe ser una lista no vacía."
                )
            for position, sample_index in enumerate(sample_indexes):
                result.append(
                    FiducialAnnotation(
                        _internal_annotation_id(
                            type_id=type_id,
                            channel_index=channel_index,
                            geometry=definition.kind.value,
                            position=position,
                        ),
                        type_id,
                        channel_index,
                        _integer(sample_index, name="sample_index"),
                    )
                )
        else:
            _exact_keys(item, _V2_INTERVAL_KEYS, context=context)
            sample_ranges = item["sample_ranges"]
            if not isinstance(sample_ranges, list) or not sample_ranges:
                raise _YamlSchemaError(
                    f"{context}.sample_ranges debe ser una lista no vacía."
                )
            for position, sample_range in enumerate(sample_ranges):
                if not isinstance(sample_range, dict):
                    raise _YamlSchemaError(
                        f"{context}.sample_ranges[{position}] debe ser mapping."
                    )
                _exact_keys(
                    sample_range,
                    _V2_RANGE_KEYS,
                    context=f"{context}.sample_ranges[{position}]",
                )
                result.append(
                    IntervalAnnotation(
                        _internal_annotation_id(
                            type_id=type_id,
                            channel_index=channel_index,
                            geometry="interval",
                            position=position,
                        ),
                        type_id,
                        channel_index,
                        _integer(sample_range["start_index"], name="start_index"),
                        _integer(
                            sample_range["end_exclusive"],
                            name="end_exclusive",
                        ),
                    )
                )
    return tuple(result)


def _document(
    values: dict[str, object], previous_sampling_rate: int | float | None
) -> AnnotationDocument:
    _exact_keys(values, _TOP_LEVEL_KEYS, context="documento")
    version = _integer(values["schema_version"], name="schema_version")
    if version != SCHEMA_VERSION:
        raise _YamlSchemaError(f"schema_version desconocida: {version}.")
    channel_count = _integer(values["n_channels"], name="n_channels")
    sample_count = _integer(values["n_samples"], name="n_samples")
    definitions = _definitions(values["definitions"])
    visible_raw = values["visible_channel_indices"]
    if not isinstance(visible_raw, list):
        raise _YamlSchemaError("visible_channel_indices debe ser una lista.")
    visible_channel_indices = tuple(
        _integer(value, name="visible_channel_indices") for value in visible_raw
    )
    try:
        annotations = _annotations_v2(values["annotations"], definitions)
        state = AnnotationState(
            channel_count=channel_count,
            sample_count=sample_count,
            definitions=definitions,
            annotations=annotations,
        )
        return AnnotationDocument(
            study_sha256=_text(values["study_sha256"], name="study_sha256"),
            sampling_rate=values["sampling_rate"],
            state=state,
            previous_sampling_rate=previous_sampling_rate,
            schema_version=SCHEMA_VERSION,
            visible_channel_indices=visible_channel_indices,
        )
    except _YamlSchemaError:
        raise
    except (TypeError, ValueError) as error:
        raise _YamlSchemaError(f"Documento inválido: {error}") from error


def _format_number(value: int | float) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("El valor serializado debe ser int o float.")
    if isinstance(value, float) and not isfinite(value):
        raise ValueError("El valor serializado debe ser finito.")
    return str(value) if isinstance(value, int) else repr(value)


def _quoted(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _serialize(document: AnnotationDocument) -> bytes:
    lines = [
        f"schema_version: {document.schema_version}",
        f"study_sha256: {_quoted(document.study_sha256)}",
        f"sampling_rate: {_format_number(document.sampling_rate)}",
    ]
    if document.previous_sampling_rate is not None:
        lines.append(
            "# previous_sampling_rate: "
            f"{_format_number(document.previous_sampling_rate)}"
        )
    lines.extend(
        (
            f"n_channels: {document.n_channels}",
            f"n_samples: {document.n_samples}",
        )
    )
    lines.append("visible_channel_indices:")
    lines.extend(
        f"  - {channel_index}"
        for channel_index in document.visible_channel_indices
    )
    if document.state.definitions:
        lines.append("definitions:")
        for definition in document.state.definitions:
            lines.extend(
                (
                    f"  - type_id: {_quoted(definition.type_id)}",
                    f"    kind: {_quoted(definition.kind.value)}",
                    f"    label: {_quoted(definition.label)}",
                    "    numeric_value: "
                    f"{_format_number(definition.numeric_value)}",
                )
            )
    else:
        lines.append("definitions: []")
    if document.state.annotations:
        lines.append("annotations:")
        grouped: dict[
            tuple[str, int],
            list[FiducialAnnotation | IntervalAnnotation],
        ] = {}
        for annotation in document.state.annotations:
            grouped.setdefault(
                (annotation.type_id, annotation.channel_index), []
            ).append(annotation)
        for (type_id, channel_index), annotations in grouped.items():
            lines.extend(
                (
                    f"  - type_id: {_quoted(type_id)}",
                    f"    channel_index: {channel_index}",
                )
            )
            if isinstance(annotations[0], FiducialAnnotation):
                lines.append("    sample_indexes:")
                for annotation in annotations:
                    if not isinstance(annotation, FiducialAnnotation):
                        raise ValueError(
                            "Un grupo tipo/canal no puede mezclar geometrías."
                        )
                    lines.append(f"      - {annotation.sample_index}")
            else:
                lines.append("    sample_ranges:")
                for annotation in annotations:
                    if not isinstance(annotation, IntervalAnnotation):
                        raise ValueError(
                            "Un grupo tipo/canal no puede mezclar geometrías."
                        )
                    lines.extend(
                        (
                            f"      - start_index: {annotation.start_index}",
                            f"        end_exclusive: {annotation.end_exclusive}",
                        )
                    )
    else:
        lines.append("annotations: []")
    return ("\n".join(lines) + "\n").encode("utf-8")


def _error(
    kind: AnnotationStorageErrorKind,
    path: str,
    operation: str,
    error: object,
) -> AnnotationStorageError:
    return AnnotationStorageError(kind, path, operation, str(error))


def _publish(
    path: str, serialized: bytes, *, replace_existing: bool
) -> AnnotationSaveResult:
    """Publica bytes completos por reemplazo o creación exclusiva."""

    target = Path(path)
    descriptor: int | None = None
    temporary: str | None = None
    operation = (
        "write_yaml_atomically"
        if replace_existing
        else "create_yaml_exclusively"
    )
    try:
        descriptor, temporary = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".tmp", dir=target.parent
        )
        with os.fdopen(descriptor, "wb") as stream:
            descriptor = None
            stream.write(serialized)
            stream.flush()
            os.fsync(stream.fileno())
        if replace_existing:
            os.replace(temporary, target)
            temporary = None
        else:
            os.link(temporary, target)
    except FileExistsError as error:
        return _error(
            AnnotationStorageErrorKind.ALREADY_EXISTS,
            path,
            operation,
            error,
        )
    except OSError as error:
        return _error(
            AnnotationStorageErrorKind.WRITE_FAILED,
            path,
            operation,
            error,
        )
    finally:
        if descriptor is not None:
            try:
                os.close(descriptor)
            except OSError:
                pass
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            except OSError:
                pass
    return None


class YamlAnnotationStorage:
    """Lee exclusivamente el esquema v2 y publica mediante reemplazo atómico."""

    def load(self, path: str) -> AnnotationLoadResult:
        path = _path(path)
        try:
            data = Path(path).read_bytes()
        except FileNotFoundError as error:
            return _error(
                AnnotationStorageErrorKind.NOT_FOUND, path, "read_yaml", error
            )
        except OSError as error:
            return _error(
                AnnotationStorageErrorKind.READ_FAILED, path, "read_yaml", error
            )
        try:
            text = data.decode("utf-8")
            values, previous_sampling_rate = _parse(text)
        except (UnicodeDecodeError, _YamlParseError) as error:
            return _error(
                AnnotationStorageErrorKind.INVALID_YAML,
                path,
                "parse_yaml",
                error,
            )
        except _YamlSchemaError as error:
            return _error(
                AnnotationStorageErrorKind.INVALID_SCHEMA,
                path,
                "validate_yaml_schema",
                error,
            )
        try:
            return _document(values, previous_sampling_rate)
        except _YamlSchemaError as error:
            return _error(
                AnnotationStorageErrorKind.INVALID_SCHEMA,
                path,
                "validate_yaml_schema",
                error,
            )

    def save(
        self, path: str, document: AnnotationDocument
    ) -> AnnotationSaveResult:
        path = _path(path)
        if not isinstance(document, AnnotationDocument):
            raise TypeError("document debe ser AnnotationDocument.")
        try:
            serialized = _serialize(document)
        except (TypeError, ValueError, UnicodeEncodeError) as error:
            return _error(
                AnnotationStorageErrorKind.INVALID_SCHEMA,
                path,
                "serialize_yaml",
                error,
            )

        return _publish(path, serialized, replace_existing=True)

    def create(
        self, path: str, document: AnnotationDocument
    ) -> AnnotationSaveResult:
        path = _path(path)
        if not isinstance(document, AnnotationDocument):
            raise TypeError("document debe ser AnnotationDocument.")
        try:
            serialized = _serialize(document)
        except (TypeError, ValueError, UnicodeEncodeError) as error:
            return _error(
                AnnotationStorageErrorKind.INVALID_SCHEMA,
                path,
                "serialize_yaml",
                error,
            )
        return _publish(path, serialized, replace_existing=False)
