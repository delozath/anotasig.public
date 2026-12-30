"""Puerto de plantillas reutilizables que contienen sólo definiciones."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Protocol, TypeAlias

from anotasig.domain import AnnotationState, MarkerDefinition


MARKER_DEFINITION_TEMPLATE_VERSION = 1


@dataclass(frozen=True, slots=True)
class MarkerDefinitionTemplate:
    """Catálogo sin identidad de estudio, límites ni anotaciones."""

    definitions: tuple[MarkerDefinition, ...]
    template_version: int = MARKER_DEFINITION_TEMPLATE_VERSION

    def __post_init__(self) -> None:
        if isinstance(self.template_version, bool) or not isinstance(
            self.template_version, int
        ):
            raise TypeError("template_version debe ser un entero.")
        if self.template_version != MARKER_DEFINITION_TEMPLATE_VERSION:
            raise ValueError(
                f"template_version desconocida: {self.template_version}."
            )
        if not isinstance(self.definitions, tuple):
            raise TypeError("definitions debe ser una tupla.")
        # Reutiliza las invariantes de catálogo del dominio sin introducir marcas.
        AnnotationState(
            channel_count=1,
            sample_count=1,
            definitions=self.definitions,
        )


class MarkerDefinitionTemplateStorageErrorKind(Enum):
    NOT_FOUND = "not_found"
    READ_FAILED = "read_failed"
    INVALID_YAML = "invalid_yaml"
    INVALID_SCHEMA = "invalid_schema"
    INVALID_DESTINATION = "invalid_destination"
    WRITE_FAILED = "write_failed"


@dataclass(frozen=True, slots=True)
class MarkerDefinitionTemplateStorageError:
    kind: MarkerDefinitionTemplateStorageErrorKind
    path: str
    operation: str
    message: str


MarkerDefinitionTemplateLoadResult: TypeAlias = (
    MarkerDefinitionTemplate | MarkerDefinitionTemplateStorageError
)
MarkerDefinitionTemplateSaveResult: TypeAlias = (
    MarkerDefinitionTemplateStorageError | None
)


class MarkerDefinitionTemplateStorage(Protocol):
    """Almacenamiento sustituible del esquema YAML de plantilla."""

    def load(self, path: str) -> MarkerDefinitionTemplateLoadResult:
        ...

    def save(
        self, path: str, template: MarkerDefinitionTemplate
    ) -> MarkerDefinitionTemplateSaveResult:
        ...
