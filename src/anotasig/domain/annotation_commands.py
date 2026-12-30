"""Comandos semánticos y aplicación pura sobre el estado de anotaciones."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TypeAlias

from .annotations import (
    Annotation,
    AnnotationErrorCode,
    AnnotationState,
    FiducialAnnotation,
    IntervalAnnotation,
    MarkerDefinition,
    MarkerKind,
)


@dataclass(frozen=True, slots=True)
class CreateFiducial:
    """Crea un fiducial con una identidad nueva suministrada por el cliente."""

    annotation_id: str
    type_id: str
    channel_index: int
    sample_index: int


@dataclass(frozen=True, slots=True)
class MoveFiducial:
    """Mueve un fiducial existente sin cambiar identidad, tipo ni canal."""

    annotation_id: str
    sample_index: int


@dataclass(frozen=True, slots=True)
class CreateInterval:
    """Crea un intervalo con una identidad nueva suministrada por el cliente."""

    annotation_id: str
    type_id: str
    channel_index: int
    start_index: int
    end_exclusive: int


@dataclass(frozen=True, slots=True)
class UpdateInterval:
    """Actualiza límites sin cambiar identidad, tipo ni canal del intervalo."""

    annotation_id: str
    start_index: int
    end_exclusive: int


@dataclass(frozen=True, slots=True)
class ApplyIntervalToAll:
    """Copia un intervalo confirmado a cada otro canal, sin vincularlos."""

    annotation_id: str
    copy_annotation_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ApplyPointEventToAll:
    """Copia un evento temporal puntual a cada otro canal, sin vincularlos."""

    annotation_id: str
    copy_annotation_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class DeleteAnnotation:
    """Elimina por identidad una anotación existente."""

    annotation_id: str


AnnotationCommand: TypeAlias = (
    CreateFiducial
    | MoveFiducial
    | CreateInterval
    | UpdateInterval
    | ApplyIntervalToAll
    | ApplyPointEventToAll
    | DeleteAnnotation
)


@dataclass(frozen=True, slots=True)
class CommandRejected:
    """Rechazo de dominio que conserva por identidad el estado confirmado previo."""

    code: AnnotationErrorCode
    message: str
    state: AnnotationState


def _require_text_type(name: str, value: object) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name} debe ser una cadena.")
    return value


def _require_integer_type(name: str, value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} debe ser un entero y no un booleano.")
    return value


def _reject(
    state: AnnotationState, code: AnnotationErrorCode, message: str
) -> CommandRejected:
    return CommandRejected(code=code, message=message, state=state)


def _definition(
    state: AnnotationState, type_id: str
) -> MarkerDefinition | CommandRejected:
    if type_id == "":
        return _reject(
            state, AnnotationErrorCode.EMPTY_TYPE_ID, "type_id no puede estar vacío."
        )
    for definition in state.definitions:
        if definition.type_id == type_id:
            return definition
    return _reject(
        state,
        AnnotationErrorCode.UNKNOWN_TYPE_ID,
        f"No existe la definición {type_id!r}.",
    )


def _annotation(
    state: AnnotationState, annotation_id: str
) -> Annotation | CommandRejected:
    if annotation_id == "":
        return _reject(
            state,
            AnnotationErrorCode.EMPTY_ANNOTATION_ID,
            "annotation_id no puede estar vacío.",
        )
    for annotation in state.annotations:
        if annotation.annotation_id == annotation_id:
            return annotation
    return _reject(
        state,
        AnnotationErrorCode.ANNOTATION_NOT_FOUND,
        f"No existe la anotación {annotation_id!r}.",
    )


def _check_new_annotation_id(
    state: AnnotationState, annotation_id: str
) -> CommandRejected | None:
    if annotation_id == "":
        return _reject(
            state,
            AnnotationErrorCode.EMPTY_ANNOTATION_ID,
            "annotation_id no puede estar vacío.",
        )
    if any(
        annotation.annotation_id == annotation_id for annotation in state.annotations
    ):
        return _reject(
            state,
            AnnotationErrorCode.DUPLICATE_ANNOTATION_ID,
            f"annotation_id duplicado: {annotation_id!r}.",
        )
    return None


def _check_channel(
    state: AnnotationState, channel_index: int
) -> CommandRejected | None:
    if not 0 <= channel_index < state.channel_count:
        return _reject(
            state,
            AnnotationErrorCode.CHANNEL_OUT_OF_RANGE,
            f"channel_index fuera de rango: {channel_index}.",
        )
    return None


def _check_sample(
    state: AnnotationState, sample_index: int
) -> CommandRejected | None:
    if not 0 <= sample_index < state.sample_count:
        return _reject(
            state,
            AnnotationErrorCode.SAMPLE_OUT_OF_RANGE,
            f"sample_index fuera de rango: {sample_index}.",
        )
    return None


def _check_interval(
    state: AnnotationState, start_index: int, end_exclusive: int
) -> CommandRejected | None:
    if start_index >= end_exclusive:
        return _reject(
            state,
            AnnotationErrorCode.INVALID_INTERVAL,
            "El intervalo debe cumplir start_index < end_exclusive.",
        )
    if start_index < 0 or end_exclusive > state.sample_count:
        return _reject(
            state,
            AnnotationErrorCode.SAMPLE_OUT_OF_RANGE,
            "Los límites del intervalo están fuera del registro.",
        )
    return None


def _state_with(
    state: AnnotationState, annotations: tuple[Annotation, ...]
) -> AnnotationState:
    return AnnotationState(
        channel_count=state.channel_count,
        sample_count=state.sample_count,
        definitions=state.definitions,
        annotations=annotations,
    )


def _create_fiducial(
    state: AnnotationState, command: CreateFiducial
) -> AnnotationState | CommandRejected:
    annotation_id = _require_text_type("annotation_id", command.annotation_id)
    type_id = _require_text_type("type_id", command.type_id)
    channel_index = _require_integer_type("channel_index", command.channel_index)
    sample_index = _require_integer_type("sample_index", command.sample_index)

    rejection = _check_new_annotation_id(state, annotation_id)
    if rejection is not None:
        return rejection
    definition = _definition(state, type_id)
    if isinstance(definition, CommandRejected):
        return definition
    if definition.kind not in (MarkerKind.FIDUCIAL, MarkerKind.POINT_EVENT):
        return _reject(
            state,
            AnnotationErrorCode.GEOMETRY_MISMATCH,
            "Crear una anotación puntual requiere una definición "
            "FIDUCIAL o POINT_EVENT.",
        )
    rejection = _check_channel(state, channel_index) or _check_sample(
        state, sample_index
    )
    if rejection is not None:
        return rejection
    created = FiducialAnnotation(
        annotation_id=annotation_id,
        type_id=type_id,
        channel_index=channel_index,
        sample_index=sample_index,
    )
    return _state_with(state, (*state.annotations, created))


def _move_fiducial(
    state: AnnotationState, command: MoveFiducial
) -> AnnotationState | CommandRejected:
    annotation_id = _require_text_type("annotation_id", command.annotation_id)
    sample_index = _require_integer_type("sample_index", command.sample_index)
    target = _annotation(state, annotation_id)
    if isinstance(target, CommandRejected):
        return target
    if not isinstance(target, FiducialAnnotation):
        return _reject(
            state,
            AnnotationErrorCode.ANNOTATION_KIND_MISMATCH,
            "Mover fiducial requiere que el objetivo sea fiducial.",
        )
    rejection = _check_sample(state, sample_index)
    if rejection is not None:
        return rejection
    moved = FiducialAnnotation(
        annotation_id=target.annotation_id,
        type_id=target.type_id,
        channel_index=target.channel_index,
        sample_index=sample_index,
    )
    annotations = tuple(
        moved if annotation.annotation_id == annotation_id else annotation
        for annotation in state.annotations
    )
    return _state_with(state, annotations)


def _create_interval(
    state: AnnotationState, command: CreateInterval
) -> AnnotationState | CommandRejected:
    annotation_id = _require_text_type("annotation_id", command.annotation_id)
    type_id = _require_text_type("type_id", command.type_id)
    channel_index = _require_integer_type("channel_index", command.channel_index)
    start_index = _require_integer_type("start_index", command.start_index)
    end_exclusive = _require_integer_type("end_exclusive", command.end_exclusive)

    rejection = _check_new_annotation_id(state, annotation_id)
    if rejection is not None:
        return rejection
    definition = _definition(state, type_id)
    if isinstance(definition, CommandRejected):
        return definition
    if definition.kind is not MarkerKind.INTERVAL:
        return _reject(
            state,
            AnnotationErrorCode.GEOMETRY_MISMATCH,
            "Crear un intervalo requiere una definición INTERVAL.",
        )
    rejection = _check_channel(state, channel_index) or _check_interval(
        state, start_index, end_exclusive
    )
    if rejection is not None:
        return rejection
    created = IntervalAnnotation(
        annotation_id=annotation_id,
        type_id=type_id,
        channel_index=channel_index,
        start_index=start_index,
        end_exclusive=end_exclusive,
    )
    return _state_with(state, (*state.annotations, created))


def _update_interval(
    state: AnnotationState, command: UpdateInterval
) -> AnnotationState | CommandRejected:
    annotation_id = _require_text_type("annotation_id", command.annotation_id)
    start_index = _require_integer_type("start_index", command.start_index)
    end_exclusive = _require_integer_type("end_exclusive", command.end_exclusive)
    target = _annotation(state, annotation_id)
    if isinstance(target, CommandRejected):
        return target
    if not isinstance(target, IntervalAnnotation):
        return _reject(
            state,
            AnnotationErrorCode.ANNOTATION_KIND_MISMATCH,
            "Actualizar intervalo requiere que el objetivo sea intervalo.",
        )
    rejection = _check_interval(state, start_index, end_exclusive)
    if rejection is not None:
        return rejection
    updated = IntervalAnnotation(
        annotation_id=target.annotation_id,
        type_id=target.type_id,
        channel_index=target.channel_index,
        start_index=start_index,
        end_exclusive=end_exclusive,
    )
    annotations = tuple(
        updated if annotation.annotation_id == annotation_id else annotation
        for annotation in state.annotations
    )
    return _state_with(state, annotations)


def _apply_interval_to_all(
    state: AnnotationState, command: ApplyIntervalToAll
) -> AnnotationState | CommandRejected:
    annotation_id = _require_text_type("annotation_id", command.annotation_id)
    source = _annotation(state, annotation_id)
    if isinstance(source, CommandRejected):
        return source
    if not isinstance(source, IntervalAnnotation):
        return _reject(
            state,
            AnnotationErrorCode.ANNOTATION_KIND_MISMATCH,
            "Aplicar a todos requiere un intervalo seleccionado.",
        )
    ids = command.copy_annotation_ids
    if not isinstance(ids, tuple):
        raise TypeError("copy_annotation_ids debe ser una tupla.")
    if len(ids) != state.channel_count - 1:
        raise ValueError("Se requiere una identidad por cada otro canal.")
    channels = (
        channel for channel in range(state.channel_count)
        if channel != source.channel_index
    )
    candidate = state
    for channel_index, copy_id in zip(channels, ids):
        copied = _create_interval(
            candidate,
            CreateInterval(
                annotation_id=copy_id,
                type_id=source.type_id,
                channel_index=channel_index,
                start_index=source.start_index,
                end_exclusive=source.end_exclusive,
            ),
        )
        if isinstance(copied, CommandRejected):
            return _reject(state, copied.code, copied.message)
        candidate = copied
    return _state_with(candidate, candidate.annotations)


def _apply_point_event_to_all(
    state: AnnotationState, command: ApplyPointEventToAll
) -> AnnotationState | CommandRejected:
    annotation_id = _require_text_type("annotation_id", command.annotation_id)
    source = _annotation(state, annotation_id)
    if isinstance(source, CommandRejected):
        return source
    if not isinstance(source, FiducialAnnotation):
        return _reject(
            state,
            AnnotationErrorCode.ANNOTATION_KIND_MISMATCH,
            "Aplicar a todos requiere un evento temporal puntual seleccionado.",
        )
    definition = _definition(state, source.type_id)
    if isinstance(definition, CommandRejected):
        return definition
    if definition.kind is not MarkerKind.POINT_EVENT:
        return _reject(
            state,
            AnnotationErrorCode.ANNOTATION_KIND_MISMATCH,
            "Aplicar una marca puntual a todos requiere una definición POINT_EVENT.",
        )
    ids = command.copy_annotation_ids
    if not isinstance(ids, tuple):
        raise TypeError("copy_annotation_ids debe ser una tupla.")
    if len(ids) != state.channel_count - 1:
        raise ValueError("Se requiere una identidad por cada otro canal.")
    channels = (
        channel for channel in range(state.channel_count)
        if channel != source.channel_index
    )
    candidate = state
    for channel_index, copy_id in zip(channels, ids):
        copied = _create_fiducial(
            candidate,
            CreateFiducial(
                annotation_id=copy_id,
                type_id=source.type_id,
                channel_index=channel_index,
                sample_index=source.sample_index,
            ),
        )
        if isinstance(copied, CommandRejected):
            return _reject(state, copied.code, copied.message)
        candidate = copied
    return _state_with(candidate, candidate.annotations)


def _delete_annotation(
    state: AnnotationState, command: DeleteAnnotation
) -> AnnotationState | CommandRejected:
    annotation_id = _require_text_type("annotation_id", command.annotation_id)
    target = _annotation(state, annotation_id)
    if isinstance(target, CommandRejected):
        return target
    return _state_with(
        state,
        tuple(
            annotation
            for annotation in state.annotations
            if annotation.annotation_id != target.annotation_id
        ),
    )


def apply_annotation_command(
    state: AnnotationState, command: AnnotationCommand
) -> AnnotationState | CommandRejected:
    """Aplica ``command`` sin E/S; éxito crea estado y rechazo conserva ``state``."""

    if not isinstance(state, AnnotationState):
        raise TypeError("state debe ser una instancia de AnnotationState.")
    if isinstance(command, CreateFiducial):
        return _create_fiducial(state, command)
    if isinstance(command, MoveFiducial):
        return _move_fiducial(state, command)
    if isinstance(command, CreateInterval):
        return _create_interval(state, command)
    if isinstance(command, UpdateInterval):
        return _update_interval(state, command)
    if isinstance(command, ApplyIntervalToAll):
        return _apply_interval_to_all(state, command)
    if isinstance(command, ApplyPointEventToAll):
        return _apply_point_event_to_all(state, command)
    if isinstance(command, DeleteAnnotation):
        return _delete_annotation(state, command)
    raise TypeError("command debe ser un comando de anotación soportado.")
