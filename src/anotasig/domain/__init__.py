"""Modelos de estudio y anotaciones independientes de E/S y GUI."""

from .annotation_commands import (
    ApplyIntervalToAll,
    ApplyPointEventToAll,
    AnnotationCommand,
    CommandRejected,
    CreateFiducial,
    CreateInterval,
    DeleteAnnotation,
    MoveFiducial,
    UpdateInterval,
    apply_annotation_command,
)
from .annotations import (
    Annotation,
    AnnotationErrorCode,
    AnnotationState,
    AnnotationValidationError,
    FiducialAnnotation,
    IntervalAnnotation,
    MarkerDefinition,
    MarkerKind,
)

from .study import Channel, Study

__all__ = [
    "ApplyIntervalToAll",
    "ApplyPointEventToAll",
    "Annotation",
    "AnnotationCommand",
    "AnnotationErrorCode",
    "AnnotationState",
    "AnnotationValidationError",
    "Channel",
    "CommandRejected",
    "CreateFiducial",
    "CreateInterval",
    "DeleteAnnotation",
    "FiducialAnnotation",
    "IntervalAnnotation",
    "MarkerDefinition",
    "MarkerKind",
    "MoveFiducial",
    "Study",
    "UpdateInterval",
    "apply_annotation_command",
]
