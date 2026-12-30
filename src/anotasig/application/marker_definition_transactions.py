"""Actualización pura y persistente de definiciones, independiente de GUI."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from math import isfinite
from uuid import UUID, uuid4

from anotasig.application.active_annotations import ActiveAnnotations
from anotasig.domain.annotations import (
    AnnotationErrorCode,
    AnnotationState,
    MarkerDefinition,
    MarkerKind,
)
from anotasig.ports.annotation_application import (
    CreateMarkerDefinition,
    MarkerDefinitionCreateRejected,
    MarkerDefinitionCreateResult,
    MarkerDefinitionCreateTransactionResult,
    MarkerDefinitionTransactionFailure,
    MarkerDefinitionTransactionResult,
    MarkerDefinitionUpdateRejected,
    MarkerDefinitionUpdateResult,
    UpdateMarkerDefinition,
)
from anotasig.ports.annotation_storage import (
    AnnotationStorage,
    AnnotationStorageError,
)


def _reject(
    state: AnnotationState, code: AnnotationErrorCode, message: str
) -> MarkerDefinitionUpdateRejected:
    return MarkerDefinitionUpdateRejected(code=code, message=message, state=state)


def _reject_create(
    state: AnnotationState, code: AnnotationErrorCode, message: str
) -> MarkerDefinitionCreateRejected:
    return MarkerDefinitionCreateRejected(code=code, message=message, state=state)


def _require_text_type(name: str, value: object) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name} debe ser una cadena.")
    return value


def _require_numeric_type(name: str, value: object) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} debe ser int o float y no booleano.")
    return value


def apply_marker_definition_update(
    state: AnnotationState, command: UpdateMarkerDefinition
) -> MarkerDefinitionUpdateResult:
    """Aplica una actualización sin E/S o devuelve un rechazo con ``state``."""

    if not isinstance(state, AnnotationState):
        raise TypeError("state debe ser una instancia de AnnotationState.")
    if not isinstance(command, UpdateMarkerDefinition):
        raise TypeError("command debe ser UpdateMarkerDefinition.")

    type_id = _require_text_type("type_id", command.type_id)
    label = _require_text_type("label", command.label)
    numeric_value = _require_numeric_type("numeric_value", command.numeric_value)

    if type_id == "":
        return _reject(
            state,
            AnnotationErrorCode.EMPTY_TYPE_ID,
            "type_id no puede estar vacío.",
        )
    if label == "":
        return _reject(
            state,
            AnnotationErrorCode.EMPTY_LABEL,
            "label no puede estar vacía.",
        )
    if isinstance(numeric_value, float) and not isfinite(numeric_value):
        return _reject(
            state,
            AnnotationErrorCode.NON_FINITE_NUMERIC_VALUE,
            "numeric_value debe ser finito.",
        )

    target_index: int | None = None
    for index, definition in enumerate(state.definitions):
        if definition.type_id == type_id:
            target_index = index
            break
    if target_index is None:
        return _reject(
            state,
            AnnotationErrorCode.UNKNOWN_TYPE_ID,
            f"No existe la definición {type_id!r}.",
        )
    if any(
        index != target_index and definition.label == label
        for index, definition in enumerate(state.definitions)
    ):
        return _reject(
            state,
            AnnotationErrorCode.DUPLICATE_LABEL,
            f"label duplicada: {label!r}.",
        )

    target = state.definitions[target_index]
    updated = MarkerDefinition(
        type_id=target.type_id,
        kind=target.kind,
        label=label,
        numeric_value=numeric_value,
    )
    definitions = tuple(
        updated if index == target_index else definition
        for index, definition in enumerate(state.definitions)
    )
    return AnnotationState(
        channel_count=state.channel_count,
        sample_count=state.sample_count,
        definitions=definitions,
        annotations=state.annotations,
    )


def apply_marker_definition_create(
    state: AnnotationState,
    command: CreateMarkerDefinition,
    *,
    type_id: str,
) -> MarkerDefinitionCreateResult:
    """Añade una definición al final sin E/S o devuelve un rechazo."""

    if not isinstance(state, AnnotationState):
        raise TypeError("state debe ser una instancia de AnnotationState.")
    if not isinstance(command, CreateMarkerDefinition):
        raise TypeError("command debe ser CreateMarkerDefinition.")

    generated_type_id = _require_text_type("type_id", type_id)
    label = _require_text_type("label", command.label)
    numeric_value = _require_numeric_type("numeric_value", command.numeric_value)
    if not isinstance(command.kind, MarkerKind):
        raise TypeError("kind debe ser una instancia de MarkerKind.")

    if generated_type_id == "":
        return _reject_create(
            state,
            AnnotationErrorCode.EMPTY_TYPE_ID,
            "type_id no puede estar vacío.",
        )
    if any(
        definition.type_id == generated_type_id for definition in state.definitions
    ):
        return _reject_create(
            state,
            AnnotationErrorCode.DUPLICATE_TYPE_ID,
            f"type_id duplicado: {generated_type_id!r}.",
        )
    if label == "":
        return _reject_create(
            state,
            AnnotationErrorCode.EMPTY_LABEL,
            "label no puede estar vacía.",
        )
    if any(definition.label == label for definition in state.definitions):
        return _reject_create(
            state,
            AnnotationErrorCode.DUPLICATE_LABEL,
            f"label duplicada: {label!r}.",
        )
    if isinstance(numeric_value, float) and not isfinite(numeric_value):
        return _reject_create(
            state,
            AnnotationErrorCode.NON_FINITE_NUMERIC_VALUE,
            "numeric_value debe ser finito.",
        )

    created = MarkerDefinition(
        type_id=generated_type_id,
        kind=command.kind,
        label=label,
        numeric_value=numeric_value,
    )
    return AnnotationState(
        channel_count=state.channel_count,
        sample_count=state.sample_count,
        definitions=state.definitions + (created,),
        annotations=state.annotations,
    )


def apply_marker_definition_transaction(
    active: ActiveAnnotations,
    storage: AnnotationStorage,
    command: UpdateMarkerDefinition,
) -> MarkerDefinitionTransactionResult:
    """Confirma una actualización sólo después de guardarla exactamente una vez."""

    if not isinstance(active, ActiveAnnotations):
        raise TypeError("active debe ser ActiveAnnotations.")

    candidate_state = apply_marker_definition_update(active.state, command)
    if isinstance(candidate_state, MarkerDefinitionUpdateRejected):
        return candidate_state

    save = getattr(storage, "save", None)
    if not callable(save):
        raise TypeError("storage debe proporcionar un método save invocable.")

    candidate_document = replace(active.document, state=candidate_state)
    save_result = save(active.path, candidate_document)
    if save_result is None:
        return ActiveAnnotations(
            path=active.path,
            document=candidate_document,
            warnings=active.warnings,
        )
    if isinstance(save_result, AnnotationStorageError):
        return MarkerDefinitionTransactionFailure(save_result, active)
    raise TypeError("AnnotationStorage.save devolvió un tipo no admitido.")


def apply_marker_definition_create_transaction(
    active: ActiveAnnotations,
    storage: AnnotationStorage,
    command: CreateMarkerDefinition,
    *,
    uuid_factory: Callable[[], UUID] = uuid4,
) -> MarkerDefinitionCreateTransactionResult:
    """Genera un ID corto desde UUID y confirma tras guardarlo una vez."""

    if not isinstance(active, ActiveAnnotations):
        raise TypeError("active debe ser ActiveAnnotations.")
    if not isinstance(command, CreateMarkerDefinition):
        raise TypeError("command debe ser CreateMarkerDefinition.")
    if not callable(uuid_factory):
        raise TypeError("uuid_factory debe ser invocable.")

    candidate_state: MarkerDefinitionCreateResult
    for _attempt in range(100):
        generated = uuid_factory()
        if not isinstance(generated, UUID):
            raise TypeError("uuid_factory debe devolver UUID.")
        candidate_state = apply_marker_definition_create(
            active.state,
            command,
            type_id=f"t-{generated.hex[:12]}",
        )
        if not (
            isinstance(candidate_state, MarkerDefinitionCreateRejected)
            and candidate_state.code is AnnotationErrorCode.DUPLICATE_TYPE_ID
        ):
            break
    else:
        raise RuntimeError("No fue posible generar un type_id único tras 100 intentos.")

    if isinstance(candidate_state, MarkerDefinitionCreateRejected):
        return candidate_state

    save = getattr(storage, "save", None)
    if not callable(save):
        raise TypeError("storage debe proporcionar un método save invocable.")

    candidate_document = replace(active.document, state=candidate_state)
    save_result = save(active.path, candidate_document)
    if save_result is None:
        return ActiveAnnotations(
            path=active.path,
            document=candidate_document,
            warnings=active.warnings,
        )
    if isinstance(save_result, AnnotationStorageError):
        return MarkerDefinitionTransactionFailure(save_result, active)
    raise TypeError("AnnotationStorage.save devolvió un tipo no admitido.")
