"""Casos de uso de plantillas de definiciones, sin GUI ni YAML concreto."""

from __future__ import annotations

from pathlib import Path

from anotasig.application.active_annotations import (
    calculate_signal_sha256,
    default_annotation_path,
)
from anotasig.domain import AnnotationState, Study
from anotasig.ports.annotation_application import (
    ActiveAnnotations,
    MarkerDefinitionTemplateImportError,
    MarkerDefinitionTemplateImportErrorKind,
    MarkerDefinitionTemplateImportFailure,
    MarkerDefinitionTemplateImportResult,
)
from anotasig.ports.annotation_storage import (
    AnnotationDocument,
    AnnotationStorage,
    AnnotationStorageError,
    AnnotationStorageErrorKind,
)
from anotasig.ports.marker_definition_templates import (
    MarkerDefinitionTemplate,
    MarkerDefinitionTemplateSaveResult,
    MarkerDefinitionTemplateStorage,
    MarkerDefinitionTemplateStorageError,
    MarkerDefinitionTemplateStorageErrorKind,
)


def _failure(
    current: ActiveAnnotations | None,
    kind: MarkerDefinitionTemplateImportErrorKind,
    target_path: str,
    template_path: str,
    operation: str,
    message: str,
    *,
    template_error: MarkerDefinitionTemplateStorageError | None = None,
    storage_error: AnnotationStorageError | None = None,
) -> MarkerDefinitionTemplateImportFailure:
    return MarkerDefinitionTemplateImportFailure(
        MarkerDefinitionTemplateImportError(
            kind=kind,
            target_path=target_path,
            template_path=template_path,
            operation=operation,
            message=message,
            template_error=template_error,
            storage_error=storage_error,
        ),
        current,
    )


def prepare_marker_definition_template_import(
    study: Study[object],
    annotation_storage: AnnotationStorage,
    template_storage: MarkerDefinitionTemplateStorage,
    template_path: str,
    *,
    current: ActiveAnnotations | None = None,
) -> MarkerDefinitionTemplateImportResult:
    """Crea el YAML canónico sólo si no existe y devuelve un candidato."""

    if not isinstance(study, Study):
        raise TypeError("study debe ser Study.")
    if not isinstance(template_path, str):
        raise TypeError("template_path debe ser una cadena.")
    if template_path == "":
        raise ValueError("template_path no puede estar vacío.")
    if current is not None and not isinstance(current, ActiveAnnotations):
        raise TypeError("current debe ser ActiveAnnotations o None.")

    target_path = default_annotation_path(study)
    loaded_target = annotation_storage.load(target_path)
    if isinstance(loaded_target, AnnotationDocument):
        return _failure(
            current,
            MarkerDefinitionTemplateImportErrorKind.TARGET_DOCUMENT_EXISTS,
            target_path,
            template_path,
            "require_absent_annotation_yaml",
            "El estudio ya tiene YAML; la importación no fusiona ni reemplaza.",
        )
    if not isinstance(loaded_target, AnnotationStorageError):
        raise TypeError("AnnotationStorage.load devolvió un tipo no admitido.")
    if loaded_target.kind is not AnnotationStorageErrorKind.NOT_FOUND:
        return _failure(
            current,
            MarkerDefinitionTemplateImportErrorKind.ANNOTATION_STORAGE,
            target_path,
            template_path,
            loaded_target.operation,
            loaded_target.message,
            storage_error=loaded_target,
        )

    try:
        observed_sha256 = calculate_signal_sha256(study.source_file)
    except OSError as error:
        return _failure(
            current,
            MarkerDefinitionTemplateImportErrorKind.SIGNAL_UNAVAILABLE,
            target_path,
            template_path,
            "hash_signal_file",
            str(error),
        )
    if observed_sha256 != study.file_sha256:
        return _failure(
            current,
            MarkerDefinitionTemplateImportErrorKind.SIGNAL_IDENTITY_MISMATCH,
            target_path,
            template_path,
            "verify_study_sha256",
            "El SHA-256 actual de señales no coincide con Study.file_sha256.",
        )

    loaded_template = template_storage.load(template_path)
    if isinstance(loaded_template, MarkerDefinitionTemplateStorageError):
        return _failure(
            current,
            MarkerDefinitionTemplateImportErrorKind.TEMPLATE_STORAGE,
            target_path,
            template_path,
            loaded_template.operation,
            loaded_template.message,
            template_error=loaded_template,
        )
    if not isinstance(loaded_template, MarkerDefinitionTemplate):
        raise TypeError(
            "MarkerDefinitionTemplateStorage.load devolvió un tipo no admitido."
        )

    document = AnnotationDocument(
        study_sha256=observed_sha256,
        sampling_rate=study.fs_hz,
        state=AnnotationState.for_study(
            study,
            definitions=loaded_template.definitions,
            annotations=(),
        ),
    )
    create = getattr(annotation_storage, "create", None)
    if not callable(create):
        raise TypeError("annotation_storage debe proporcionar create invocable.")
    create_error = create(target_path, document)
    if create_error is None:
        return ActiveAnnotations(target_path, document)
    if not isinstance(create_error, AnnotationStorageError):
        raise TypeError("AnnotationStorage.create devolvió un tipo no admitido.")
    if create_error.kind is AnnotationStorageErrorKind.ALREADY_EXISTS:
        return _failure(
            current,
            MarkerDefinitionTemplateImportErrorKind.TARGET_DOCUMENT_EXISTS,
            target_path,
            template_path,
            create_error.operation,
            "El YAML apareció durante la importación y no fue reemplazado.",
            storage_error=create_error,
        )
    return _failure(
        current,
        MarkerDefinitionTemplateImportErrorKind.ANNOTATION_STORAGE,
        target_path,
        template_path,
        create_error.operation,
        create_error.message,
        storage_error=create_error,
    )


def export_marker_definition_template(
    active: ActiveAnnotations,
    template_storage: MarkerDefinitionTemplateStorage,
    path: str,
) -> MarkerDefinitionTemplateSaveResult:
    """Guarda exclusivamente el catálogo confirmado, nunca sus anotaciones."""

    if not isinstance(active, ActiveAnnotations):
        raise TypeError("active debe ser ActiveAnnotations.")
    if not isinstance(path, str):
        raise TypeError("path debe ser una cadena.")
    if path == "":
        raise ValueError("path no puede estar vacío.")
    if Path(path).resolve() == Path(active.path).resolve():
        return MarkerDefinitionTemplateStorageError(
            MarkerDefinitionTemplateStorageErrorKind.INVALID_DESTINATION,
            path,
            "reject_active_yaml_destination",
            "La plantilla no puede reemplazar el YAML activo.",
        )
    result = template_storage.save(
        path,
        MarkerDefinitionTemplate(active.state.definitions),
    )
    if result is not None and not isinstance(
        result, MarkerDefinitionTemplateStorageError
    ):
        raise TypeError(
            "MarkerDefinitionTemplateStorage.save devolvió un tipo no admitido."
        )
    return result
