"""Modelo inmutable de anotaciones ligado a límites canónicos de un estudio."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum
from math import isfinite
from typing import TypeAlias

from .study import Study


class MarkerKind(Enum):
    """Geometrías admitidas por una definición de marcador."""

    FIDUCIAL = "fiducial"
    POINT_EVENT = "point_event"
    INTERVAL = "interval"


class AnnotationErrorCode(Enum):
    """Causas semánticas estables para invalidaciones y rechazos previstos."""

    EMPTY_TYPE_ID = "empty_type_id"
    EMPTY_ANNOTATION_ID = "empty_annotation_id"
    EMPTY_LABEL = "empty_label"
    NON_FINITE_NUMERIC_VALUE = "non_finite_numeric_value"
    INVALID_STUDY_LIMITS = "invalid_study_limits"
    DUPLICATE_TYPE_ID = "duplicate_type_id"
    DUPLICATE_LABEL = "duplicate_label"
    DUPLICATE_ANNOTATION_ID = "duplicate_annotation_id"
    UNKNOWN_TYPE_ID = "unknown_type_id"
    CHANNEL_OUT_OF_RANGE = "channel_out_of_range"
    SAMPLE_OUT_OF_RANGE = "sample_out_of_range"
    INVALID_INTERVAL = "invalid_interval"
    GEOMETRY_MISMATCH = "geometry_mismatch"
    ANNOTATION_NOT_FOUND = "annotation_not_found"
    ANNOTATION_KIND_MISMATCH = "annotation_kind_mismatch"


class AnnotationValidationError(ValueError):
    """Modelo o estado bien tipado que incumple una invariante del dominio."""

    def __init__(self, code: AnnotationErrorCode, message: str) -> None:
        self.code = code
        super().__init__(message)


def _require_text(name: str, value: object, empty_code: AnnotationErrorCode) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name} debe ser una cadena.")
    if value == "":
        raise AnnotationValidationError(empty_code, f"{name} no puede estar vacío.")
    return value


def _require_integer(name: str, value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} debe ser un entero y no un booleano.")
    return value


@dataclass(frozen=True, slots=True)
class MarkerDefinition:
    """Tipo de marcador estable; el valor numérico pertenece a la definición."""

    type_id: str
    kind: MarkerKind
    label: str
    numeric_value: int | float

    def __post_init__(self) -> None:
        _require_text("type_id", self.type_id, AnnotationErrorCode.EMPTY_TYPE_ID)
        if not isinstance(self.kind, MarkerKind):
            raise TypeError("kind debe ser una instancia de MarkerKind.")
        _require_text("label", self.label, AnnotationErrorCode.EMPTY_LABEL)
        if isinstance(self.numeric_value, bool) or not isinstance(
            self.numeric_value, (int, float)
        ):
            raise TypeError("numeric_value debe ser int o float y no booleano.")
        if isinstance(self.numeric_value, float) and not isfinite(self.numeric_value):
            raise AnnotationValidationError(
                AnnotationErrorCode.NON_FINITE_NUMERIC_VALUE,
                "numeric_value debe ser finito.",
            )


@dataclass(frozen=True, slots=True)
class FiducialAnnotation:
    """Anotación puntual sobre una muestra de un canal base cero."""

    annotation_id: str
    type_id: str
    channel_index: int
    sample_index: int

    def __post_init__(self) -> None:
        _require_text(
            "annotation_id", self.annotation_id, AnnotationErrorCode.EMPTY_ANNOTATION_ID
        )
        _require_text("type_id", self.type_id, AnnotationErrorCode.EMPTY_TYPE_ID)
        _require_integer("channel_index", self.channel_index)
        _require_integer("sample_index", self.sample_index)
        if self.channel_index < 0:
            raise AnnotationValidationError(
                AnnotationErrorCode.CHANNEL_OUT_OF_RANGE,
                "channel_index no puede ser negativo.",
            )
        if self.sample_index < 0:
            raise AnnotationValidationError(
                AnnotationErrorCode.SAMPLE_OUT_OF_RANGE,
                "sample_index no puede ser negativo.",
            )


@dataclass(frozen=True, slots=True)
class IntervalAnnotation:
    """Anotación de intervalo semiabierto ``[start_index, end_exclusive)``."""

    annotation_id: str
    type_id: str
    channel_index: int
    start_index: int
    end_exclusive: int

    def __post_init__(self) -> None:
        _require_text(
            "annotation_id", self.annotation_id, AnnotationErrorCode.EMPTY_ANNOTATION_ID
        )
        _require_text("type_id", self.type_id, AnnotationErrorCode.EMPTY_TYPE_ID)
        _require_integer("channel_index", self.channel_index)
        _require_integer("start_index", self.start_index)
        _require_integer("end_exclusive", self.end_exclusive)
        if self.channel_index < 0:
            raise AnnotationValidationError(
                AnnotationErrorCode.CHANNEL_OUT_OF_RANGE,
                "channel_index no puede ser negativo.",
            )
        if self.start_index < 0 or self.end_exclusive < 0:
            raise AnnotationValidationError(
                AnnotationErrorCode.SAMPLE_OUT_OF_RANGE,
                "Los límites del intervalo no pueden ser negativos.",
            )
        if self.start_index >= self.end_exclusive:
            raise AnnotationValidationError(
                AnnotationErrorCode.INVALID_INTERVAL,
                "El intervalo debe cumplir start_index < end_exclusive.",
            )


Annotation: TypeAlias = FiducialAnnotation | IntervalAnnotation


@dataclass(frozen=True, slots=True, init=False)
class AnnotationState:
    """Catálogo y anotaciones válidos para límites canónicos de un estudio."""

    channel_count: int
    sample_count: int
    definitions: tuple[MarkerDefinition, ...]
    annotations: tuple[Annotation, ...]

    def __init__(
        self,
        *,
        channel_count: int,
        sample_count: int,
        definitions: Iterable[MarkerDefinition] = (),
        annotations: Iterable[Annotation] = (),
    ) -> None:
        _require_integer("channel_count", channel_count)
        _require_integer("sample_count", sample_count)
        if not 1 <= channel_count <= 20 or sample_count <= 0:
            raise AnnotationValidationError(
                AnnotationErrorCode.INVALID_STUDY_LIMITS,
                "Los límites requieren 1–20 canales y un N positivo.",
            )

        definition_tuple = tuple(definitions)
        annotation_tuple = tuple(annotations)
        self._validate_definitions(definition_tuple)
        self._validate_annotations(
            annotation_tuple,
            definition_tuple,
            channel_count=channel_count,
            sample_count=sample_count,
        )

        object.__setattr__(self, "channel_count", channel_count)
        object.__setattr__(self, "sample_count", sample_count)
        object.__setattr__(self, "definitions", definition_tuple)
        object.__setattr__(self, "annotations", annotation_tuple)

    @classmethod
    def for_study(
        cls,
        study: Study[object],
        *,
        definitions: Iterable[MarkerDefinition] = (),
        annotations: Iterable[Annotation] = (),
    ) -> AnnotationState:
        """Crea el estado usando exclusivamente los límites canónicos de ``study``."""

        if not isinstance(study, Study):
            raise TypeError("study debe ser una instancia de Study.")
        return cls(
            channel_count=study.channel_count,
            sample_count=study.sample_count,
            definitions=definitions,
            annotations=annotations,
        )

    @staticmethod
    def _validate_definitions(definitions: tuple[MarkerDefinition, ...]) -> None:
        type_ids: set[str] = set()
        labels: set[str] = set()
        for definition in definitions:
            if not isinstance(definition, MarkerDefinition):
                raise TypeError("definitions debe contener MarkerDefinition.")
            if definition.type_id in type_ids:
                raise AnnotationValidationError(
                    AnnotationErrorCode.DUPLICATE_TYPE_ID,
                    f"type_id duplicado: {definition.type_id!r}.",
                )
            if definition.label in labels:
                raise AnnotationValidationError(
                    AnnotationErrorCode.DUPLICATE_LABEL,
                    f"label duplicada: {definition.label!r}.",
                )
            type_ids.add(definition.type_id)
            labels.add(definition.label)

    @staticmethod
    def _validate_annotations(
        annotations: tuple[Annotation, ...],
        definitions: tuple[MarkerDefinition, ...],
        *,
        channel_count: int,
        sample_count: int,
    ) -> None:
        definitions_by_id = {
            definition.type_id: definition for definition in definitions
        }
        annotation_ids: set[str] = set()
        for annotation in annotations:
            if not isinstance(annotation, (FiducialAnnotation, IntervalAnnotation)):
                raise TypeError(
                    "annotations debe contener FiducialAnnotation o IntervalAnnotation."
                )
            if annotation.annotation_id in annotation_ids:
                raise AnnotationValidationError(
                    AnnotationErrorCode.DUPLICATE_ANNOTATION_ID,
                    f"annotation_id duplicado: {annotation.annotation_id!r}.",
                )
            annotation_ids.add(annotation.annotation_id)

            definition = definitions_by_id.get(annotation.type_id)
            if definition is None:
                raise AnnotationValidationError(
                    AnnotationErrorCode.UNKNOWN_TYPE_ID,
                    f"No existe la definición {annotation.type_id!r}.",
                )
            if annotation.channel_index >= channel_count:
                raise AnnotationValidationError(
                    AnnotationErrorCode.CHANNEL_OUT_OF_RANGE,
                    f"channel_index fuera de rango: {annotation.channel_index}.",
                )

            if isinstance(annotation, FiducialAnnotation):
                if definition.kind not in (
                    MarkerKind.FIDUCIAL,
                    MarkerKind.POINT_EVENT,
                ):
                    raise AnnotationValidationError(
                        AnnotationErrorCode.GEOMETRY_MISMATCH,
                        "Una anotación puntual requiere una definición "
                        "FIDUCIAL o POINT_EVENT.",
                    )
                if annotation.sample_index >= sample_count:
                    raise AnnotationValidationError(
                        AnnotationErrorCode.SAMPLE_OUT_OF_RANGE,
                        f"sample_index fuera de rango: {annotation.sample_index}.",
                    )
            else:
                if definition.kind is not MarkerKind.INTERVAL:
                    raise AnnotationValidationError(
                        AnnotationErrorCode.GEOMETRY_MISMATCH,
                        "Una anotación de intervalo requiere una definición INTERVAL.",
                    )
                if annotation.end_exclusive > sample_count:
                    raise AnnotationValidationError(
                        AnnotationErrorCode.SAMPLE_OUT_OF_RANGE,
                        f"end_exclusive fuera de rango: {annotation.end_exclusive}.",
                    )
