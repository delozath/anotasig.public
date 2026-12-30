"""Selección indivisible del documento activo para un Study ya decodificado."""

from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
from pathlib import Path

from anotasig.domain import AnnotationState, Study
from anotasig.ports.annotation_application import (
    ActivationResult,
    ActiveAnnotationError,
    ActiveAnnotationErrorKind,
    ActiveAnnotationFailure,
    ActiveAnnotations,
    ActiveAnnotationWarning,
    ActiveAnnotationWarningKind,
)
from anotasig.ports.annotation_storage import (
    AnnotationDocument,
    AnnotationStorage,
    AnnotationStorageError,
    AnnotationStorageErrorKind,
)


_HASH_CHUNK_SIZE = 1024 * 1024


def default_annotation_path(study: Study[object]) -> str:
    """Reemplaza la extensión de la fuente por ``.yaml``."""

    if not isinstance(study, Study):
        raise TypeError("study debe ser Study.")
    return str(Path(study.source_file).with_suffix(".yaml"))


def calculate_signal_sha256(source_file: str) -> str:
    """Calcula SHA-256 por bloques sobre el archivo de señales exclusivamente."""

    if not isinstance(source_file, str):
        raise TypeError("source_file debe ser una cadena.")
    digest = sha256()
    with open(source_file, "rb") as stream:
        while chunk := stream.read(_HASH_CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def _failure(
    current: ActiveAnnotations | None,
    kind: ActiveAnnotationErrorKind,
    path: str,
    operation: str,
    message: str,
    *,
    storage_error: AnnotationStorageError | None = None,
) -> ActiveAnnotationFailure:
    return ActiveAnnotationFailure(
        ActiveAnnotationError(
            kind, path, operation, message, storage_error=storage_error
        ),
        current,
    )


def _storage_failure(
    current: ActiveAnnotations | None,
    path: str,
    error: AnnotationStorageError,
) -> ActiveAnnotationFailure:
    return _failure(
        current,
        ActiveAnnotationErrorKind.STORAGE,
        path,
        error.operation,
        error.message,
        storage_error=error,
    )


def _saved(
    storage: AnnotationStorage, path: str, document: AnnotationDocument
) -> AnnotationStorageError | None:
    result = storage.save(path, document)
    if result is not None and not isinstance(result, AnnotationStorageError):
        raise TypeError("AnnotationStorage.save devolvió un tipo no admitido.")
    return result


def activate_annotations(
    study: Study[object],
    storage: AnnotationStorage,
    *,
    candidate_path: str | None = None,
    current: ActiveAnnotations | None = None,
) -> ActivationResult:
    """Activa un documento completo o conserva exactamente ``current`` al fallar."""

    if not isinstance(study, Study):
        raise TypeError("study debe ser Study.")
    if candidate_path is not None and not isinstance(candidate_path, str):
        raise TypeError("candidate_path debe ser cadena o None.")
    if candidate_path == "":
        raise ValueError("candidate_path no puede estar vacío.")
    if current is not None and not isinstance(current, ActiveAnnotations):
        raise TypeError("current debe ser ActiveAnnotations o None.")

    path = default_annotation_path(study) if candidate_path is None else candidate_path
    try:
        observed_sha256 = calculate_signal_sha256(study.source_file)
    except OSError as error:
        return _failure(
            current,
            ActiveAnnotationErrorKind.SIGNAL_UNAVAILABLE,
            path,
            "hash_signal_file",
            str(error),
        )
    if observed_sha256 != study.file_sha256:
        return _failure(
            current,
            ActiveAnnotationErrorKind.SIGNAL_IDENTITY_MISMATCH,
            path,
            "verify_study_sha256",
            "El SHA-256 actual de señales no coincide con Study.file_sha256.",
        )

    loaded = storage.load(path)
    if isinstance(loaded, AnnotationStorageError):
        if (
            candidate_path is None
            and loaded.kind is AnnotationStorageErrorKind.NOT_FOUND
        ):
            document = AnnotationDocument(
                study_sha256=observed_sha256,
                sampling_rate=study.fs_hz,
                state=AnnotationState.for_study(study),
            )
            save_error = _saved(storage, path, document)
            if save_error is not None:
                return _storage_failure(current, path, save_error)
            return ActiveAnnotations(path, document)
        return _storage_failure(current, path, loaded)
    if not isinstance(loaded, AnnotationDocument):
        raise TypeError("AnnotationStorage.load devolvió un tipo no admitido.")

    if loaded.study_sha256 != observed_sha256:
        return _failure(
            current,
            ActiveAnnotationErrorKind.DOCUMENT_IDENTITY_MISMATCH,
            path,
            "verify_document_sha256",
            "study_sha256 no corresponde al archivo de señales actual.",
        )
    if (
        loaded.n_channels != study.channel_count
        or loaded.n_samples != study.sample_count
    ):
        return _failure(
            current,
            ActiveAnnotationErrorKind.STUDY_DIMENSIONS_MISMATCH,
            path,
            "verify_document_dimensions",
            "n_channels o n_samples no corresponden al Study.",
        )

    if loaded.sampling_rate != study.fs_hz:
        corrected = replace(
            loaded,
            sampling_rate=study.fs_hz,
            previous_sampling_rate=loaded.sampling_rate,
        )
        save_error = _saved(storage, path, corrected)
        if save_error is not None:
            return _storage_failure(current, path, save_error)
        warning = ActiveAnnotationWarning(
            ActiveAnnotationWarningKind.SAMPLING_RATE_CORRECTED,
            loaded.sampling_rate,
            study.fs_hz,
            "sampling_rate se corrigió desde la frecuencia canónica del Study.",
        )
        return ActiveAnnotations(path, corrected, (warning,))

    return ActiveAnnotations(path, loaded)
