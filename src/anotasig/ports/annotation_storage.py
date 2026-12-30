"""Puerto de documentos de anotación completos, independiente de YAML y GUI."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from math import isfinite
import re
from typing import Protocol, TypeAlias

from anotasig.domain import AnnotationState


SCHEMA_VERSION = 2
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


def _require_sampling_rate(name: str, value: object) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} debe ser int o float y no booleano.")
    if value <= 0 or (isinstance(value, float) and not isfinite(value)):
        raise ValueError(f"{name} debe ser positiva y finita.")
    return value


@dataclass(frozen=True, slots=True)
class AnnotationDocument:
    """Estado G01 y metadatos de identidad que forman un documento v2."""

    study_sha256: str
    sampling_rate: int | float
    state: AnnotationState
    previous_sampling_rate: int | float | None = None
    schema_version: int = SCHEMA_VERSION
    visible_channel_indices: tuple[int, ...] | None = None

    def __post_init__(self) -> None:
        if isinstance(self.schema_version, bool) or not isinstance(
            self.schema_version, int
        ):
            raise TypeError("schema_version debe ser un entero.")
        if self.schema_version != SCHEMA_VERSION:
            raise ValueError(f"schema_version desconocida: {self.schema_version}.")
        if not isinstance(self.study_sha256, str):
            raise TypeError("study_sha256 debe ser una cadena.")
        if _SHA256.fullmatch(self.study_sha256) is None:
            raise ValueError("study_sha256 debe contener 64 hexadecimales minúsculos.")
        _require_sampling_rate("sampling_rate", self.sampling_rate)
        if not isinstance(self.state, AnnotationState):
            raise TypeError("state debe ser AnnotationState.")
        if self.previous_sampling_rate is not None:
            _require_sampling_rate(
                "previous_sampling_rate", self.previous_sampling_rate
            )
        visible = self.visible_channel_indices
        if visible is None:
            visible = tuple(range(self.state.channel_count))
        elif not isinstance(visible, tuple):
            raise TypeError("visible_channel_indices debe ser una tupla.")
        if not visible:
            raise ValueError("Debe permanecer al menos un canal visible.")
        previous = -1
        for channel_index in visible:
            if isinstance(channel_index, bool) or not isinstance(channel_index, int):
                raise TypeError(
                    "visible_channel_indices debe contener enteros sin booleanos."
                )
            if channel_index <= previous:
                raise ValueError(
                    "visible_channel_indices debe contener índices únicos y ordenados."
                )
            if channel_index >= self.state.channel_count:
                raise ValueError(
                    "visible_channel_indices contiene un canal fuera del documento."
                )
            previous = channel_index
        object.__setattr__(self, "visible_channel_indices", visible)

    @property
    def n_channels(self) -> int:
        return self.state.channel_count

    @property
    def n_samples(self) -> int:
        return self.state.sample_count


class AnnotationStorageErrorKind(Enum):
    """Fallos esperados del adaptador, distinguibles sin excepciones de E/S."""

    NOT_FOUND = "not_found"
    READ_FAILED = "read_failed"
    INVALID_YAML = "invalid_yaml"
    INVALID_SCHEMA = "invalid_schema"
    ALREADY_EXISTS = "already_exists"
    WRITE_FAILED = "write_failed"


@dataclass(frozen=True, slots=True)
class AnnotationStorageError:
    """Error tipado asociado a una ruta y operación concretas."""

    kind: AnnotationStorageErrorKind
    path: str
    operation: str
    message: str


AnnotationLoadResult: TypeAlias = AnnotationDocument | AnnotationStorageError
AnnotationSaveResult: TypeAlias = AnnotationStorageError | None


class AnnotationStorage(Protocol):
    """Almacenamiento sustituible de documentos completos de anotación."""

    def load(self, path: str) -> AnnotationLoadResult:
        """Carga y valida un documento, sin activar ni fusionar su estado."""
        ...

    def save(
        self, path: str, document: AnnotationDocument
    ) -> AnnotationSaveResult:
        """Publica el documento completo o devuelve un fallo esperado."""
        ...

    def create(
        self, path: str, document: AnnotationDocument
    ) -> AnnotationSaveResult:
        """Publica exclusivamente si la ruta no existe; nunca reemplaza."""
        ...
