"""Transacción G03: comando puro, guardado único y rollback lógico."""

from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from anotasig.application.active_annotations import (
    ActiveAnnotations,
    ActiveAnnotationWarning,
    ActiveAnnotationWarningKind,
)
from anotasig.adapters import YamlAnnotationStorage
from anotasig.adapters import yaml_annotation_storage
from anotasig.application.annotation_transactions import (
    AnnotationTransactionFailure,
    apply_annotation_transaction,
)
from anotasig.domain import (
    AnnotationErrorCode,
    AnnotationState,
    CommandRejected,
    CreateFiducial,
    CreateInterval,
    DeleteAnnotation,
    FiducialAnnotation,
    IntervalAnnotation,
    MarkerDefinition,
    MarkerKind,
    MoveFiducial,
    UpdateInterval,
)
from anotasig.ports import (
    AnnotationDocument,
    AnnotationStorageError,
    AnnotationStorageErrorKind,
)


SHA256 = "ab" * 32
DEFINITIONS = (
    MarkerDefinition("fid", MarkerKind.FIDUCIAL, "Pico", 1),
    MarkerDefinition("interval", MarkerKind.INTERVAL, "Artefacto", 2.5),
)


class StorageDouble:
    def __init__(self, save_result=None):
        self.save_result = save_result
        self.save_calls = []

    def load(self, path):
        raise AssertionError("G03 no debe leer desde el almacenamiento")

    def save(self, path, document):
        self.save_calls.append((path, document))
        return self.save_result


class CountingStorage:
    def __init__(self, delegate):
        self.delegate = delegate
        self.save_calls = []

    def load(self, path):
        raise AssertionError("G03 no debe leer desde el almacenamiento")

    def save(self, path, document):
        self.save_calls.append((path, document))
        return self.delegate.save(path, document)


def _state() -> AnnotationState:
    return AnnotationState(
        channel_count=2,
        sample_count=10,
        definitions=DEFINITIONS,
        annotations=(
            FiducialAnnotation("fid-1", "fid", 0, 1),
            IntervalAnnotation("interval-1", "interval", 1, 2, 5),
        ),
    )


def _document() -> AnnotationDocument:
    return AnnotationDocument(
        study_sha256=SHA256,
        sampling_rate=1000,
        state=_state(),
        previous_sampling_rate=250,
    )


def _active(path="active.yaml") -> ActiveAnnotations:
    warning = ActiveAnnotationWarning(
        ActiveAnnotationWarningKind.SAMPLING_RATE_CORRECTED,
        previous_sampling_rate=250,
        sampling_rate=1000,
        message="frecuencia corregida",
    )
    return ActiveAnnotations(path, _document(), (warning,))


def _geometry(state):
    result = []
    for annotation in state.annotations:
        if isinstance(annotation, FiducialAnnotation):
            result.append(
                (
                    "fiducial",
                    annotation.annotation_id,
                    annotation.type_id,
                    annotation.channel_index,
                    annotation.sample_index,
                )
            )
        else:
            result.append(
                (
                    "interval",
                    annotation.annotation_id,
                    annotation.type_id,
                    annotation.channel_index,
                    annotation.start_index,
                    annotation.end_exclusive,
                )
            )
    return tuple(result)


def _semantic_geometry(state):
    return tuple(
        (geometry, *values)
        for geometry, _annotation_id, *values in _geometry(state)
    )


ACCEPTED_COMMANDS = (
    pytest.param(
        CreateFiducial("fid-2", "fid", 1, 9),
        (
            ("fiducial", "fid-1", "fid", 0, 1),
            ("interval", "interval-1", "interval", 1, 2, 5),
            ("fiducial", "fid-2", "fid", 1, 9),
        ),
        id="create-fiducial",
    ),
    pytest.param(
        MoveFiducial("fid-1", 8),
        (
            ("fiducial", "fid-1", "fid", 0, 8),
            ("interval", "interval-1", "interval", 1, 2, 5),
        ),
        id="move-fiducial",
    ),
    pytest.param(
        CreateInterval("interval-2", "interval", 0, 0, 10),
        (
            ("fiducial", "fid-1", "fid", 0, 1),
            ("interval", "interval-1", "interval", 1, 2, 5),
            ("interval", "interval-2", "interval", 0, 0, 10),
        ),
        id="create-interval",
    ),
    pytest.param(
        UpdateInterval("interval-1", 4, 10),
        (
            ("fiducial", "fid-1", "fid", 0, 1),
            ("interval", "interval-1", "interval", 1, 4, 10),
        ),
        id="update-interval",
    ),
    pytest.param(
        DeleteAnnotation("fid-1"),
        (("interval", "interval-1", "interval", 1, 2, 5),),
        id="delete-annotation",
    ),
)


@pytest.mark.parametrize(("command", "expected_geometry"), ACCEPTED_COMMANDS)
def test_each_accepted_command_saves_once_and_only_then_publishes_new_active(
    command, expected_geometry
):
    active = _active()
    previous_document = active.document
    previous_state = active.state
    previous_annotations = active.state.annotations
    storage = StorageDouble()

    result = apply_annotation_transaction(active, storage, command)

    assert isinstance(result, ActiveAnnotations)
    assert result is not active
    assert len(storage.save_calls) == 1
    saved_path, saved_document = storage.save_calls[0]
    assert saved_path is active.path
    assert result.path is active.path
    assert result.document is saved_document
    assert result.state is saved_document.state
    assert _geometry(result.state) == expected_geometry
    assert active.document is previous_document
    assert active.state is previous_state
    assert active.state.annotations is previous_annotations


@pytest.mark.parametrize(("command", "expected_geometry"), ACCEPTED_COMMANDS)
def test_each_accepted_command_is_reloadable_with_real_yaml_storage(
    tmp_path, command, expected_geometry
):
    path = tmp_path / "active.yaml"
    inactive = tmp_path / "inactive.yaml"
    active = _active(str(path))
    storage = YamlAnnotationStorage()
    assert storage.save(str(path), active.document) is None
    inactive.write_bytes(b"inactive bytes\n")
    inactive_before = inactive.read_bytes()

    result = apply_annotation_transaction(active, storage, command)

    assert isinstance(result, ActiveAnnotations)
    assert _geometry(result.state) == expected_geometry
    loaded = storage.load(str(path))
    assert isinstance(loaded, AnnotationDocument)
    assert _semantic_geometry(loaded.state) == _semantic_geometry(result.state)
    assert loaded.state.definitions == result.state.definitions
    assert (
        loaded.study_sha256,
        loaded.sampling_rate,
        loaded.previous_sampling_rate,
        loaded.schema_version,
    ) == (
        result.document.study_sha256,
        result.document.sampling_rate,
        result.document.previous_sampling_rate,
        result.document.schema_version,
    )
    assert all(
        annotation.annotation_id.startswith("a-v2-")
        for annotation in loaded.state.annotations
    )
    assert inactive.read_bytes() == inactive_before
    assert set(tmp_path.iterdir()) == {path, inactive}


def test_candidate_preserves_document_metadata_definitions_path_and_warnings():
    active = _active()
    storage = StorageDouble()

    result = apply_annotation_transaction(
        active, storage, CreateFiducial("fid-2", "fid", 1, 9)
    )

    assert isinstance(result, ActiveAnnotations)
    saved = storage.save_calls[0][1]
    assert saved.study_sha256 == active.document.study_sha256
    assert saved.sampling_rate == active.document.sampling_rate
    assert saved.previous_sampling_rate == active.document.previous_sampling_rate
    assert saved.schema_version == active.document.schema_version
    assert saved.state.definitions == active.state.definitions
    assert result.path is active.path
    assert result.warnings is active.warnings
    assert saved.state.annotations != active.state.annotations


@pytest.mark.parametrize(
    ("command", "code"),
    (
        pytest.param(
            CreateFiducial("fid-1", "fid", 0, 0),
            AnnotationErrorCode.DUPLICATE_ANNOTATION_ID,
            id="create-fiducial",
        ),
        pytest.param(
            MoveFiducial("missing", 0),
            AnnotationErrorCode.ANNOTATION_NOT_FOUND,
            id="move-fiducial",
        ),
        pytest.param(
            CreateInterval("interval-2", "interval", 0, 4, 4),
            AnnotationErrorCode.INVALID_INTERVAL,
            id="create-interval",
        ),
        pytest.param(
            UpdateInterval("fid-1", 0, 1),
            AnnotationErrorCode.ANNOTATION_KIND_MISMATCH,
            id="update-interval",
        ),
        pytest.param(
            DeleteAnnotation("missing"),
            AnnotationErrorCode.ANNOTATION_NOT_FOUND,
            id="delete-annotation",
        ),
    ),
)
def test_each_command_family_rejection_returns_unwrapped_and_never_saves(
    command, code
):
    active = _active()
    storage = StorageDouble()
    previous_document = active.document
    previous_state = active.state

    result = apply_annotation_transaction(active, storage, command)

    assert isinstance(result, CommandRejected)
    assert result.code is code
    assert result.state is previous_state
    assert active.document is previous_document
    assert active.state is previous_state
    assert storage.save_calls == []


def test_typed_storage_failure_keeps_same_active_and_does_not_retry():
    active = _active()
    error = AnnotationStorageError(
        AnnotationStorageErrorKind.WRITE_FAILED,
        active.path,
        "write_yaml_atomically",
        "injected",
    )
    storage = StorageDouble(error)

    result = apply_annotation_transaction(
        active, storage, MoveFiducial("fid-1", 8)
    )

    assert isinstance(result, AnnotationTransactionFailure)
    assert result.error is error
    assert result.active is active
    assert len(storage.save_calls) == 1
    assert storage.save_calls[0][0] is active.path
    assert storage.save_calls[0][1].state is not active.state
    assert active.state.annotations[0].sample_index == 1
    with pytest.raises(FrozenInstanceError):
        result.active = _active("other.yaml")


@pytest.mark.parametrize("failure_point", ("fsync", "replace"))
def test_real_yaml_io_failure_preserves_active_inactive_bytes_and_no_temporary(
    tmp_path, monkeypatch, failure_point
):
    path = tmp_path / "active.yaml"
    inactive = tmp_path / "inactive.yaml"
    active = _active(str(path))
    delegate = YamlAnnotationStorage()
    assert delegate.save(str(path), active.document) is None
    inactive.write_bytes(b"inactive bytes\n")
    active_before = path.read_bytes()
    inactive_before = inactive.read_bytes()
    replace_calls = []
    real_replace = yaml_annotation_storage.os.replace

    def fail(*args, **kwargs):
        raise OSError(f"injected {failure_point}")

    def tracked_replace(source, destination):
        replace_calls.append((source, destination))
        return real_replace(source, destination)

    if failure_point == "fsync":
        monkeypatch.setattr(yaml_annotation_storage.os, "fsync", fail)
        monkeypatch.setattr(yaml_annotation_storage.os, "replace", tracked_replace)
    else:
        monkeypatch.setattr(yaml_annotation_storage.os, "replace", fail)

    storage = CountingStorage(delegate)
    result = apply_annotation_transaction(
        active, storage, CreateFiducial("fid-2", "fid", 1, 9)
    )

    assert isinstance(result, AnnotationTransactionFailure)
    assert result.error.kind is AnnotationStorageErrorKind.WRITE_FAILED
    assert result.active is active
    assert len(storage.save_calls) == 1
    assert path.read_bytes() == active_before
    assert inactive.read_bytes() == inactive_before
    assert set(tmp_path.iterdir()) == {path, inactive}
    assert not list(tmp_path.glob(f".{path.name}.*.tmp"))
    if failure_point == "fsync":
        assert replace_calls == []


@pytest.mark.parametrize(
    "active,command",
    (
        pytest.param(object(), DeleteAnnotation("fid-1"), id="invalid-active"),
        pytest.param(_active(), object(), id="unsupported-command"),
        pytest.param(
            _active(),
            CreateFiducial("fid-2", "fid", 0, True),
            id="malformed-command-field",
        ),
    ),
)
def test_programming_type_errors_do_not_save(active, command):
    storage = StorageDouble()

    with pytest.raises(TypeError):
        apply_annotation_transaction(active, storage, command)

    assert storage.save_calls == []


def test_missing_save_method_is_type_error_after_pure_command_and_without_io():
    with pytest.raises(TypeError):
        apply_annotation_transaction(
            _active(), object(), CreateFiducial("fid-2", "fid", 1, 9)
        )


def test_impossible_save_return_is_type_error_after_one_attempt_without_retry():
    active = _active()
    storage = StorageDouble(object())

    with pytest.raises(TypeError):
        apply_annotation_transaction(
            active, storage, CreateFiducial("fid-2", "fid", 1, 9)
        )

    assert len(storage.save_calls) == 1
    assert active.state.annotations == _state().annotations
