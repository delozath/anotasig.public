"""Identidad de señales y sustitución todo-o-nada del YAML activo."""

from hashlib import sha256
from pathlib import Path

import pytest

from anotasig.application import active_annotations
from anotasig.application.active_annotations import (
    ActiveAnnotationErrorKind,
    ActiveAnnotationFailure,
    ActiveAnnotations,
    ActiveAnnotationWarningKind,
    activate_annotations,
    calculate_signal_sha256,
    default_annotation_path,
)
from anotasig.adapters import YamlAnnotationStorage
from anotasig.adapters import yaml_annotation_storage
from anotasig.domain import (
    AnnotationState,
    Channel,
    FiducialAnnotation,
    IntervalAnnotation,
    MarkerDefinition,
    MarkerKind,
    Study,
)
from anotasig.ports import (
    AnnotationDocument,
    AnnotationStorageError,
    AnnotationStorageErrorKind,
)


class MemoryStorage:
    def __init__(self, documents=None, *, load_error=None, save_error=None):
        self.documents = dict(documents or {})
        self.load_error = load_error
        self.save_error = save_error
        self.load_calls = []
        self.save_calls = []

    def load(self, path):
        self.load_calls.append(path)
        if self.load_error is not None:
            return self.load_error
        return self.documents.get(
            path,
            AnnotationStorageError(
                AnnotationStorageErrorKind.NOT_FOUND,
                path,
                "read_yaml",
                "missing",
            ),
        )

    def save(self, path, document):
        self.save_calls.append((path, document))
        if self.save_error is not None:
            return self.save_error
        self.documents[path] = document
        return None


def _study(tmp_path, *, data=None, fs=1000, channels=2, samples=10):
    source = tmp_path / "record.csv"
    if data is None:
        data = "".join(
            ",".join(str(row + channel) for channel in range(channels)) + "\n"
            for row in range(samples)
        ).encode("ascii")
    source.write_bytes(data)
    return Study(
        source_file=str(source),
        source_format="csv",
        file_sha256=sha256(data).hexdigest(),
        channels=(Channel(range(samples), fs) for _ in range(channels)),
    )


def _definitions(prefix=""):
    return (
        MarkerDefinition(f"{prefix}fid", MarkerKind.FIDUCIAL, f"{prefix}Pico", 1),
        MarkerDefinition(
            f"{prefix}interval", MarkerKind.INTERVAL, f"{prefix}Artefacto", 2.5
        ),
    )


def _state(study, prefix=""):
    definitions = _definitions(prefix)
    return AnnotationState.for_study(
        study,
        definitions=definitions,
        annotations=(
            FiducialAnnotation(f"{prefix}a", f"{prefix}fid", 0, 1),
            IntervalAnnotation(
                f"{prefix}b", f"{prefix}interval", study.channel_count - 1, 2, 4
            ),
        ),
    )


def _document(study, *, state=None, fs=None, sha=None, previous=None):
    return AnnotationDocument(
        study.file_sha256 if sha is None else sha,
        study.fs_hz if fs is None else fs,
        AnnotationState.for_study(study) if state is None else state,
        previous,
    )


def _failure(result, kind):
    assert isinstance(result, ActiveAnnotationFailure), result
    assert result.error.kind is kind
    assert result.error.path
    assert result.error.operation
    assert result.error.message
    return result


def _state_semantics(state):
    annotations = []
    for annotation in state.annotations:
        if isinstance(annotation, FiducialAnnotation):
            geometry = ("fiducial", annotation.sample_index)
        else:
            geometry = (
                "interval",
                annotation.start_index,
                annotation.end_exclusive,
            )
        annotations.append(
            (annotation.type_id, annotation.channel_index, *geometry)
        )
    return (
        state.channel_count,
        state.sample_count,
        state.definitions,
        tuple(annotations),
    )


def _document_semantics(document):
    return (
        document.study_sha256,
        document.sampling_rate,
        document.previous_sampling_rate,
        document.schema_version,
        _state_semantics(document.state),
    )


def test_default_missing_document_is_created_atomically_through_port(tmp_path):
    study = _study(tmp_path)
    storage = MemoryStorage()

    result = activate_annotations(study, storage)

    assert isinstance(result, ActiveAnnotations)
    assert result.path == str(tmp_path / "record.yaml")
    assert default_annotation_path(study) == result.path
    assert result.state == AnnotationState.for_study(study)
    assert result.document.study_sha256 == study.file_sha256
    assert result.document.sampling_rate == study.fs_hz
    assert result.document.visible_channel_indices == (0, 1)
    assert storage.load_calls == [result.path]
    assert storage.save_calls == [(result.path, result.document)]


def test_default_missing_document_is_created_with_real_atomic_adapter(tmp_path):
    study = _study(tmp_path)
    storage = YamlAnnotationStorage()

    result = activate_annotations(study, storage)

    assert isinstance(result, ActiveAnnotations)
    path = Path(result.path)
    assert path.exists()
    assert storage.load(str(path)) == result.document
    assert set(tmp_path.iterdir()) == {Path(study.source_file), path}


def test_existing_yaml_without_visible_channels_is_rejected_during_activation(
    tmp_path,
):
    study = _study(tmp_path)
    storage = YamlAnnotationStorage()
    path = Path(default_annotation_path(study))
    document = _document(study)
    assert storage.save(str(path), document) is None
    text = path.read_text(encoding="utf-8")
    path.write_text(
        text.replace("visible_channel_indices:\n  - 0\n  - 1\n", ""),
        encoding="utf-8",
    )

    result = _failure(
        activate_annotations(study, storage),
        ActiveAnnotationErrorKind.STORAGE,
    )

    assert result.error.storage_error.kind is AnnotationStorageErrorKind.INVALID_SCHEMA
    assert "visible_channel_indices" in result.error.message


def test_explicit_missing_alternative_is_not_created(tmp_path):
    study = _study(tmp_path)
    storage = MemoryStorage()
    candidate = str(tmp_path / "alternative.yaml")

    result = _failure(
        activate_annotations(study, storage, candidate_path=candidate),
        ActiveAnnotationErrorKind.STORAGE,
    )
    assert result.error.storage_error.kind is AnnotationStorageErrorKind.NOT_FOUND
    assert storage.load_calls == [candidate]
    assert storage.save_calls == []


def test_signal_hash_is_streamed_and_does_not_open_hea_or_yaml(tmp_path, monkeypatch):
    data = b"x" * (active_annotations._HASH_CHUNK_SIZE * 2 + 17)
    study = _study(tmp_path, data=data)
    study_path = Path(study.source_file)
    study_path.with_suffix(".hea").write_bytes(b"contradictory")
    path = str(study_path.with_suffix(".yaml"))
    storage = MemoryStorage({path: _document(study)})
    real_open = open
    opened = []
    read_sizes = []

    class TrackingStream:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            self.stream.__enter__()
            return self

        def __exit__(self, *args):
            return self.stream.__exit__(*args)

        def read(self, size=-1):
            read_sizes.append(size)
            return self.stream.read(size)

    def tracked_open(file, mode="r", *args, **kwargs):
        opened.append(str(file))
        assert str(file) == study.source_file
        return TrackingStream(real_open(file, mode, *args, **kwargs))

    monkeypatch.setattr(active_annotations, "open", tracked_open, raising=False)
    result = activate_annotations(study, storage)

    assert isinstance(result, ActiveAnnotations)
    assert opened == [study.source_file]
    assert read_sizes == [active_annotations._HASH_CHUNK_SIZE] * 3 + [
        active_annotations._HASH_CHUNK_SIZE
    ]
    assert calculate_signal_sha256(study.source_file) == study.file_sha256


def test_changing_only_hea_does_not_change_identity(tmp_path):
    study = _study(tmp_path)
    hea = Path(study.source_file).with_suffix(".hea")
    path = default_annotation_path(study)
    storage = MemoryStorage({path: _document(study)})
    hea.write_bytes(b"fs=1")
    first = activate_annotations(study, storage)
    hea.write_bytes(b"fs=999999")
    second = activate_annotations(study, storage)

    assert isinstance(first, ActiveAnnotations)
    assert isinstance(second, ActiveAnnotations)
    assert first.document.study_sha256 == second.document.study_sha256


def test_changed_signal_rejects_stale_study_before_storage_and_preserves_active(tmp_path):
    study = _study(tmp_path)
    current = ActiveAnnotations("old.yaml", _document(study))
    Path(study.source_file).write_bytes(b"changed signal")
    storage = MemoryStorage()

    result = _failure(
        activate_annotations(study, storage, current=current),
        ActiveAnnotationErrorKind.SIGNAL_IDENTITY_MISMATCH,
    )
    assert result.active is current
    assert storage.load_calls == []
    assert storage.save_calls == []


def test_unreadable_signal_is_typed_and_preserves_active(tmp_path):
    study = _study(tmp_path)
    current = ActiveAnnotations("old.yaml", _document(study))
    Path(study.source_file).unlink()
    result = _failure(
        activate_annotations(study, MemoryStorage(), current=current),
        ActiveAnnotationErrorKind.SIGNAL_UNAVAILABLE,
    )
    assert result.active is current


def test_document_sha_channels_and_samples_mismatches_reject_without_write(tmp_path):
    study = _study(tmp_path)
    candidate = str(tmp_path / "candidate.yaml")
    current = ActiveAnnotations("old.yaml", _document(study))

    wrong_sha = "ff" * 32
    sha_storage = MemoryStorage({candidate: _document(study, sha=wrong_sha)})
    sha_result = _failure(
        activate_annotations(
            study, sha_storage, candidate_path=candidate, current=current
        ),
        ActiveAnnotationErrorKind.DOCUMENT_IDENTITY_MISMATCH,
    )
    assert sha_result.active is current
    assert sha_storage.save_calls == []

    wrong_limits = AnnotationState(channel_count=1, sample_count=9)
    shape_storage = MemoryStorage(
        {candidate: _document(study, state=wrong_limits)}
    )
    shape_result = _failure(
        activate_annotations(
            study, shape_storage, candidate_path=candidate, current=current
        ),
        ActiveAnnotationErrorKind.STUDY_DIMENSIONS_MISMATCH,
    )
    assert shape_result.active is current
    assert shape_storage.save_calls == []


def test_sampling_rate_correction_warns_writes_comment_and_preserves_indices(tmp_path):
    study = _study(tmp_path, fs=1000)
    candidate = tmp_path / "alternative.yaml"
    state = _state(study)
    storage = YamlAnnotationStorage()
    assert storage.save(str(candidate), _document(study, state=state, fs=250)) is None

    result = activate_annotations(
        study, storage, candidate_path=str(candidate)
    )

    assert isinstance(result, ActiveAnnotations)
    assert result.document.sampling_rate == 1000
    assert result.document.previous_sampling_rate == 250
    assert _state_semantics(result.state) == _state_semantics(state)
    assert result.state.annotations[0].sample_index == 1
    assert result.state.annotations[1].start_index == 2
    assert len(result.warnings) == 1
    warning = result.warnings[0]
    assert warning.kind is ActiveAnnotationWarningKind.SAMPLING_RATE_CORRECTED
    assert (warning.previous_sampling_rate, warning.sampling_rate) == (250, 1000)
    assert "sampling_rate: 1000\n# previous_sampling_rate: 250\n" in (
        candidate.read_text(encoding="utf-8")
    )

    assert storage.save(str(candidate), result.document) is None
    reloaded = storage.load(str(candidate))
    assert isinstance(reloaded, AnnotationDocument)
    assert _document_semantics(reloaded) == _document_semantics(result.document)
    assert "# previous_sampling_rate: 250" in candidate.read_text(encoding="utf-8")


def test_correction_write_failure_keeps_previous_active_and_candidate_document(tmp_path):
    study = _study(tmp_path)
    candidate = str(tmp_path / "candidate.yaml")
    candidate_document = _document(study, fs=250)
    current = ActiveAnnotations("old.yaml", _document(study))
    error = AnnotationStorageError(
        AnnotationStorageErrorKind.WRITE_FAILED,
        candidate,
        "write_yaml_atomically",
        "injected",
    )
    storage = MemoryStorage(
        {candidate: candidate_document}, save_error=error
    )

    result = _failure(
        activate_annotations(
            study, storage, candidate_path=candidate, current=current
        ),
        ActiveAnnotationErrorKind.STORAGE,
    )
    assert result.active is current
    assert storage.documents[candidate] is candidate_document
    assert storage.save_calls[0][1].sampling_rate == study.fs_hz


@pytest.mark.parametrize("failure_point", ["fsync", "replace"])
def test_real_correction_io_failure_preserves_active_candidate_and_inactive_bytes(
    tmp_path, monkeypatch, failure_point
):
    study = _study(tmp_path)
    storage = YamlAnnotationStorage()
    candidate = tmp_path / "candidate.yaml"
    inactive = tmp_path / "inactive.yaml"
    candidate_document = _document(study, state=_state(study), fs=250)
    assert storage.save(str(candidate), candidate_document) is None
    inactive.write_bytes(b"inactive bytes\n")
    current = ActiveAnnotations("old.yaml", _document(study))
    candidate_bytes = candidate.read_bytes()
    inactive_bytes = inactive.read_bytes()

    def fail(*args, **kwargs):
        raise OSError(f"injected {failure_point}")

    monkeypatch.setattr(yaml_annotation_storage.os, failure_point, fail)
    result = _failure(
        activate_annotations(
            study, storage, candidate_path=str(candidate), current=current
        ),
        ActiveAnnotationErrorKind.STORAGE,
    )

    assert result.active is current
    assert candidate.read_bytes() == candidate_bytes
    assert inactive.read_bytes() == inactive_bytes
    assert set(tmp_path.iterdir()) == {
        Path(study.source_file),
        candidate,
        inactive,
    }


def test_switch_a_to_b_replaces_catalog_and_annotations_without_merge(tmp_path):
    study = _study(tmp_path)
    storage = YamlAnnotationStorage()
    path_a = tmp_path / "a.yaml"
    path_b = tmp_path / "b.yaml"
    state_a = _state(study, "A-")
    state_b = _state(study, "B-")
    assert storage.save(str(path_a), _document(study, state=state_a)) is None
    assert storage.save(str(path_b), _document(study, state=state_b)) is None
    bytes_a = path_a.read_bytes()
    bytes_b = path_b.read_bytes()

    active_a = activate_annotations(study, storage, candidate_path=str(path_a))
    assert isinstance(active_a, ActiveAnnotations)
    active_b = activate_annotations(
        study, storage, candidate_path=str(path_b), current=active_a
    )
    assert isinstance(active_b, ActiveAnnotations)
    assert active_b.state is not active_a.state
    assert _state_semantics(active_b.state) == _state_semantics(state_b)
    assert {item.type_id for item in active_b.state.definitions} == {
        "B-fid",
        "B-interval",
    }
    assert path_a.read_bytes() == bytes_a
    assert path_b.read_bytes() == bytes_b


def test_invalid_candidate_and_return_to_a_keep_every_file_byte_exact(tmp_path):
    study = _study(tmp_path)
    storage = YamlAnnotationStorage()
    path_a = tmp_path / "a.yaml"
    path_b = tmp_path / "b.yaml"
    path_c = tmp_path / "inactive.yaml"
    assert storage.save(str(path_a), _document(study, state=_state(study, "A-"))) is None
    path_b.write_bytes(b"not admitted yaml\n")
    path_c.write_bytes(b"inactive bytes\n")
    snapshots = {path: path.read_bytes() for path in (path_a, path_b, path_c)}
    active_a = activate_annotations(study, storage, candidate_path=str(path_a))
    assert isinstance(active_a, ActiveAnnotations)

    failed_b = _failure(
        activate_annotations(
            study, storage, candidate_path=str(path_b), current=active_a
        ),
        ActiveAnnotationErrorKind.STORAGE,
    )
    assert failed_b.active is active_a
    assert all(path.read_bytes() == data for path, data in snapshots.items())

    returned_a = activate_annotations(
        study, storage, candidate_path=str(path_a), current=active_a
    )
    assert isinstance(returned_a, ActiveAnnotations)
    assert returned_a.state == active_a.state
    assert all(path.read_bytes() == data for path, data in snapshots.items())
    assert not list(tmp_path.glob("*.tmp"))


def test_storage_read_failure_preserves_active_identity(tmp_path):
    study = _study(tmp_path)
    current = ActiveAnnotations("old.yaml", _document(study))
    error = AnnotationStorageError(
        AnnotationStorageErrorKind.READ_FAILED,
        "candidate.yaml",
        "read_yaml",
        "injected",
    )
    result = _failure(
        activate_annotations(
            study,
            MemoryStorage(load_error=error),
            candidate_path="candidate.yaml",
            current=current,
        ),
        ActiveAnnotationErrorKind.STORAGE,
    )
    assert result.active is current
    assert result.error.storage_error is error


def test_programming_type_errors_are_not_converted_to_activation_failures(tmp_path):
    study = _study(tmp_path)
    with pytest.raises(TypeError):
        default_annotation_path(object())
    with pytest.raises(TypeError):
        calculate_signal_sha256(Path(study.source_file))
    with pytest.raises(TypeError):
        activate_annotations(object(), MemoryStorage())
    with pytest.raises(TypeError):
        activate_annotations(study, MemoryStorage(), candidate_path=Path("x"))
    with pytest.raises(ValueError):
        activate_annotations(study, MemoryStorage(), candidate_path="")
    with pytest.raises(TypeError):
        activate_annotations(study, MemoryStorage(), current=object())
