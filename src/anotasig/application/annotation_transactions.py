"""Transacción de comando y persistencia inmediata, independiente de GUI."""

from __future__ import annotations

from dataclasses import replace

from anotasig.application.active_annotations import ActiveAnnotations
from anotasig.domain.annotation_commands import (
    AnnotationCommand,
    CommandRejected,
    apply_annotation_command,
)
from anotasig.ports.annotation_storage import (
    AnnotationStorage,
    AnnotationStorageError,
)
from anotasig.ports.annotation_application import (
    AnnotationTransactionFailure,
    AnnotationTransactionResult,
)


def apply_annotation_transaction(
    active: ActiveAnnotations,
    storage: AnnotationStorage,
    command: AnnotationCommand,
) -> AnnotationTransactionResult:
    """Aplica ``command`` y confirma el candidato sólo tras guardarlo una vez."""

    if not isinstance(active, ActiveAnnotations):
        raise TypeError("active debe ser ActiveAnnotations.")

    candidate_state = apply_annotation_command(active.state, command)
    if isinstance(candidate_state, CommandRejected):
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
        return AnnotationTransactionFailure(save_result, active)
    raise TypeError("AnnotationStorage.save devolvió un tipo no admitido.")
