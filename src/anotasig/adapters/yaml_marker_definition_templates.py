"""YAML v1 estricto para plantillas que contienen sólo definiciones."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile

from anotasig.adapters.yaml_annotation_storage import (
    _YamlParseError,
    _YamlSchemaError,
    _definitions,
    _exact_keys,
    _format_number,
    _integer,
    _parse,
    _path,
    _quoted,
)
from anotasig.ports.marker_definition_templates import (
    MARKER_DEFINITION_TEMPLATE_VERSION,
    MarkerDefinitionTemplate,
    MarkerDefinitionTemplateLoadResult,
    MarkerDefinitionTemplateSaveResult,
    MarkerDefinitionTemplateStorageError,
    MarkerDefinitionTemplateStorageErrorKind,
)


_TOP_LEVEL_KEYS = {"template_version", "definitions"}


def _error(
    kind: MarkerDefinitionTemplateStorageErrorKind,
    path: str,
    operation: str,
    error: object,
) -> MarkerDefinitionTemplateStorageError:
    return MarkerDefinitionTemplateStorageError(kind, path, operation, str(error))


def _template(values: dict[str, object]) -> MarkerDefinitionTemplate:
    _exact_keys(values, _TOP_LEVEL_KEYS, context="plantilla")
    version = _integer(values["template_version"], name="template_version")
    if version != MARKER_DEFINITION_TEMPLATE_VERSION:
        raise _YamlSchemaError(f"template_version desconocida: {version}.")
    try:
        return MarkerDefinitionTemplate(
            definitions=_definitions(values["definitions"]),
            template_version=version,
        )
    except _YamlSchemaError:
        raise
    except (TypeError, ValueError) as error:
        raise _YamlSchemaError(f"Plantilla inválida: {error}") from error


def _serialize(template: MarkerDefinitionTemplate) -> bytes:
    lines = [f"template_version: {template.template_version}"]
    if template.definitions:
        lines.append("definitions:")
        for definition in template.definitions:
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
    return ("\n".join(lines) + "\n").encode("utf-8")


class YamlMarkerDefinitionTemplateStorage:
    """Lee y reemplaza atómicamente el esquema cerrado de plantilla."""

    def load(self, path: str) -> MarkerDefinitionTemplateLoadResult:
        path = _path(path)
        try:
            data = Path(path).read_bytes()
        except FileNotFoundError as error:
            return _error(
                MarkerDefinitionTemplateStorageErrorKind.NOT_FOUND,
                path,
                "read_template_yaml",
                error,
            )
        except OSError as error:
            return _error(
                MarkerDefinitionTemplateStorageErrorKind.READ_FAILED,
                path,
                "read_template_yaml",
                error,
            )
        try:
            values, previous_sampling_rate = _parse(data.decode("utf-8"))
            if previous_sampling_rate is not None:
                raise _YamlSchemaError(
                    "Una plantilla no admite previous_sampling_rate."
                )
        except (UnicodeDecodeError, _YamlParseError) as error:
            return _error(
                MarkerDefinitionTemplateStorageErrorKind.INVALID_YAML,
                path,
                "parse_template_yaml",
                error,
            )
        except _YamlSchemaError as error:
            return _error(
                MarkerDefinitionTemplateStorageErrorKind.INVALID_SCHEMA,
                path,
                "validate_template_schema",
                error,
            )
        try:
            return _template(values)
        except _YamlSchemaError as error:
            return _error(
                MarkerDefinitionTemplateStorageErrorKind.INVALID_SCHEMA,
                path,
                "validate_template_schema",
                error,
            )

    def save(
        self, path: str, template: MarkerDefinitionTemplate
    ) -> MarkerDefinitionTemplateSaveResult:
        path = _path(path)
        if not isinstance(template, MarkerDefinitionTemplate):
            raise TypeError("template debe ser MarkerDefinitionTemplate.")
        try:
            serialized = _serialize(template)
        except (TypeError, ValueError, UnicodeEncodeError) as error:
            return _error(
                MarkerDefinitionTemplateStorageErrorKind.INVALID_SCHEMA,
                path,
                "serialize_template_yaml",
                error,
            )

        target = Path(path)
        descriptor: int | None = None
        temporary: str | None = None
        try:
            descriptor, temporary = tempfile.mkstemp(
                prefix=f".{target.name}.", suffix=".tmp", dir=target.parent
            )
            with os.fdopen(descriptor, "wb") as stream:
                descriptor = None
                stream.write(serialized)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
            temporary = None
        except OSError as error:
            return _error(
                MarkerDefinitionTemplateStorageErrorKind.WRITE_FAILED,
                path,
                "write_template_yaml_atomically",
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
