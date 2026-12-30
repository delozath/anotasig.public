"""G04a: actualización pura de definiciones y persistencia inmediata."""

from dataclasses import FrozenInstanceError, replace
from uuid import UUID

import pytest

from anotasig.application.active_annotations import (
    ActiveAnnotations,
    ActiveAnnotationWarning,
    ActiveAnnotationWarningKind,
)
from anotasig.adapters import YamlAnnotationStorage
from anotasig.adapters import yaml_annotation_storage
from anotasig.domain import (
    AnnotationErrorCode,
    AnnotationState,
    FiducialAnnotation,
    IntervalAnnotation,
    MarkerDefinition,
    MarkerKind,
)
from anotasig.application.marker_definition_transactions import (
    CreateMarkerDefinition,
    MarkerDefinitionCreateRejected,
    MarkerDefinitionTransactionFailure,
    MarkerDefinitionUpdateRejected,
    UpdateMarkerDefinition,
    apply_marker_definition_create,
    apply_marker_definition_create_transaction,
    apply_marker_definition_transaction,
    apply_marker_definition_update,
)
from anotasig.ports import (
    AnnotationDocument,
    AnnotationStorageError,
    AnnotationStorageErrorKind,
)


SHA256 = "cd" * 32
DEFINITIONS = (
    MarkerDefinition("unused", MarkerKind.FIDUCIAL, "Sin uso", 0),
    MarkerDefinition("single", MarkerKind.FIDUCIAL, "Pico", 1),
    MarkerDefinition("multiple", MarkerKind.INTERVAL, "Artefacto", 2.5),
)


class StorageDouble:
    def __init__(self, save_result=None):
        self.save_result = save_result
        self.save_calls = []
        self.load_calls = []

    def load(self, path):
        self.load_calls.append(path)
        raise AssertionError("G04a no debe leer desde el almacenamiento")

    def save(self, path, document):
        self.save_calls.append((path, document))
        return self.save_result


class CountingStorage:
    def __init__(self, delegate):
        self.delegate = delegate
        self.save_calls = []

    def load(self, path):
        raise AssertionError("G04a no debe leer desde el almacenamiento")

    def save(self, path, document):
        self.save_calls.append((path, document))
        return self.delegate.save(path, document)


class StorageMustNotBeTouched:
    @property
    def save(self):
        raise AssertionError("un rechazo no debe consultar ni invocar save")


def _state() -> AnnotationState:
    return AnnotationState(
        channel_count=2,
        sample_count=10,
        definitions=DEFINITIONS,
        annotations=(
            FiducialAnnotation("fid-1", "single", 0, 1),
            IntervalAnnotation("interval-1", "multiple", 0, 2, 5),
            IntervalAnnotation("interval-2", "multiple", 1, 4, 10),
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


def _definition(state, type_id):
    return next(
        definition
        for definition in state.definitions
        if definition.type_id == type_id
    )


def _resolved_references(state, type_id):
    definition = _definition(state, type_id)
    return tuple(
        (
            annotation.annotation_id,
            annotation.type_id,
            definition.label,
            definition.numeric_value,
        )
        for annotation in state.annotations
        if annotation.type_id == type_id
    )


def test_update_command_is_immutable():
    command = UpdateMarkerDefinition("single", "Nuevo pico", 3.5)

    with pytest.raises(FrozenInstanceError):
        command.label = "otro"


@pytest.mark.parametrize(
    ("command", "reference_count"),
    (
        pytest.param(
            UpdateMarkerDefinition("unused", "Sin referencias", 7),
            0,
            id="zero-references-integer",
        ),
        pytest.param(
            UpdateMarkerDefinition("single", "Pïcø cardíaco 💓", 0.125),
            1,
            id="one-reference-unicode-fraction",
        ),
        pytest.param(
            UpdateMarkerDefinition("multiple", "Artefacto — múltiple", -3.5),
            2,
            id="multiple-references-fraction",
        ),
    ),
)
def test_pure_update_changes_only_target_and_all_references_resolve_new_values(
    command, reference_count
):
    state = _state()
    previous_definitions = state.definitions
    previous_annotations = state.annotations
    previous_target = _definition(state, command.type_id)

    result = apply_marker_definition_update(state, command)

    assert isinstance(result, AnnotationState)
    assert result is not state
    assert result.channel_count == state.channel_count
    assert result.sample_count == state.sample_count
    assert tuple(item.type_id for item in result.definitions) == tuple(
        item.type_id for item in state.definitions
    )
    assert len(result.definitions) == len(state.definitions)
    updated = _definition(result, command.type_id)
    assert updated is not previous_target
    assert updated.type_id is previous_target.type_id
    assert updated.kind is previous_target.kind
    assert updated.label == command.label
    assert updated.numeric_value == command.numeric_value
    for before, after in zip(state.definitions, result.definitions, strict=True):
        if before.type_id != command.type_id:
            assert after is before
    assert result.annotations is previous_annotations
    assert all(
        after is before
        for before, after in zip(
            state.annotations, result.annotations, strict=True
        )
    )
    resolved = _resolved_references(result, command.type_id)
    assert len(resolved) == reference_count
    assert all(
        label == command.label and value == command.numeric_value
        for _, _, label, value in resolved
    )
    assert state.definitions is previous_definitions
    assert _definition(state, command.type_id) is previous_target


@pytest.mark.parametrize(
    "command",
    (
        pytest.param(
            UpdateMarkerDefinition("unused", "pico", 4),
            id="case-distinct-label",
        ),
        pytest.param(
            UpdateMarkerDefinition("single", "Pico", 4),
            id="target-own-label",
        ),
    ),
)
def test_label_uniqueness_is_exact_and_excludes_the_target(command):
    result = apply_marker_definition_update(_state(), command)

    assert isinstance(result, AnnotationState)
    assert _definition(result, command.type_id).label == command.label


REJECTED_COMMANDS = (
    pytest.param(
        UpdateMarkerDefinition("", "Etiqueta", 1),
        AnnotationErrorCode.EMPTY_TYPE_ID,
        id="empty-type-id",
    ),
    pytest.param(
        UpdateMarkerDefinition("missing", "Etiqueta", 1),
        AnnotationErrorCode.UNKNOWN_TYPE_ID,
        id="unknown-type-id",
    ),
    pytest.param(
        UpdateMarkerDefinition("single", "", 1),
        AnnotationErrorCode.EMPTY_LABEL,
        id="empty-label",
    ),
    pytest.param(
        UpdateMarkerDefinition("single", "Artefacto", 1),
        AnnotationErrorCode.DUPLICATE_LABEL,
        id="exact-duplicate-label",
    ),
    pytest.param(
        UpdateMarkerDefinition("single", "Etiqueta", float("nan")),
        AnnotationErrorCode.NON_FINITE_NUMERIC_VALUE,
        id="non-finite-numeric-value",
    ),
)


@pytest.mark.parametrize(("command", "code"), REJECTED_COMMANDS)
def test_each_domain_rejection_is_typed_and_keeps_previous_state(command, code):
    state = _state()
    previous_definitions = state.definitions
    previous_annotations = state.annotations

    result = apply_marker_definition_update(state, command)

    assert isinstance(result, MarkerDefinitionUpdateRejected)
    assert result.code is code
    assert result.state is state
    assert state.definitions is previous_definitions
    assert state.annotations is previous_annotations


@pytest.mark.parametrize(
    "numeric_value",
    (float("nan"), float("inf"), float("-inf")),
    ids=("nan", "positive-infinity", "negative-infinity"),
)
def test_all_non_finite_values_use_g01_rejection_code(numeric_value):
    state = _state()

    result = apply_marker_definition_update(
        state, UpdateMarkerDefinition("single", "Etiqueta", numeric_value)
    )

    assert isinstance(result, MarkerDefinitionUpdateRejected)
    assert result.code is AnnotationErrorCode.NON_FINITE_NUMERIC_VALUE
    assert result.state is state


@pytest.mark.parametrize(
    ("state", "command"),
    (
        pytest.param(
            object(),
            UpdateMarkerDefinition("single", "Etiqueta", 1),
            id="invalid-state",
        ),
        pytest.param(_state(), object(), id="unsupported-command"),
        pytest.param(
            _state(),
            UpdateMarkerDefinition(1, "Etiqueta", 1),
            id="type-id-not-text",
        ),
        pytest.param(
            _state(),
            UpdateMarkerDefinition("single", 1, 1),
            id="label-not-text",
        ),
        pytest.param(
            _state(),
            UpdateMarkerDefinition("single", "Etiqueta", True),
            id="boolean-numeric-value",
        ),
        pytest.param(
            _state(),
            UpdateMarkerDefinition("single", "Etiqueta", "1"),
            id="numeric-value-not-number",
        ),
    ),
)
def test_programming_type_errors_remain_type_errors(state, command):
    with pytest.raises(TypeError):
        apply_marker_definition_update(state, command)


def test_successful_transaction_saves_once_then_publishes_preserving_metadata():
    active = _active()
    previous_document = active.document
    previous_state = active.state
    previous_annotations = active.state.annotations
    storage = StorageDouble()
    command = UpdateMarkerDefinition("multiple", "Movimiento", 8.25)

    result = apply_marker_definition_transaction(active, storage, command)

    assert isinstance(result, ActiveAnnotations)
    assert result is not active
    assert len(storage.save_calls) == 1
    assert storage.load_calls == []
    saved_path, saved_document = storage.save_calls[0]
    assert saved_path is active.path
    assert result.path is active.path
    assert result.document is saved_document
    assert result.state is saved_document.state
    assert result.warnings is active.warnings
    assert saved_document.study_sha256 == active.document.study_sha256
    assert saved_document.sampling_rate == active.document.sampling_rate
    assert (
        saved_document.previous_sampling_rate
        == active.document.previous_sampling_rate
    )
    assert saved_document.schema_version == active.document.schema_version
    assert saved_document.state.annotations is previous_annotations
    assert _definition(result.state, "multiple").label == "Movimiento"
    assert _definition(result.state, "multiple").numeric_value == 8.25
    assert active.document is previous_document
    assert active.state is previous_state


@pytest.mark.parametrize(("command", "code"), REJECTED_COMMANDS)
def test_transaction_rejection_never_touches_storage(command, code):
    active = _active()

    result = apply_marker_definition_transaction(
        active, StorageMustNotBeTouched(), command
    )

    assert isinstance(result, MarkerDefinitionUpdateRejected)
    assert result.code is code
    assert result.state is active.state


def test_typed_storage_failure_keeps_same_active_and_does_not_retry():
    active = _active()
    error = AnnotationStorageError(
        AnnotationStorageErrorKind.WRITE_FAILED,
        active.path,
        "write_yaml_atomically",
        "injected",
    )
    storage = StorageDouble(error)

    result = apply_marker_definition_transaction(
        active,
        storage,
        UpdateMarkerDefinition("single", "Nuevo pico", 9),
    )

    assert isinstance(result, MarkerDefinitionTransactionFailure)
    assert result.error is error
    assert result.active is active
    assert len(storage.save_calls) == 1
    assert storage.save_calls[0][0] is active.path
    assert storage.save_calls[0][1].state is not active.state
    assert _definition(active.state, "single").label == "Pico"
    with pytest.raises(FrozenInstanceError):
        result.active = _active("other.yaml")


@pytest.mark.parametrize(
    ("active", "command"),
    (
        pytest.param(
            object(),
            UpdateMarkerDefinition("single", "Etiqueta", 1),
            id="invalid-active",
        ),
        pytest.param(_active(), object(), id="unsupported-command"),
        pytest.param(
            _active(),
            UpdateMarkerDefinition("single", "Etiqueta", True),
            id="malformed-command-field",
        ),
    ),
)
def test_transaction_programming_type_errors_do_not_save(active, command):
    storage = StorageDouble()

    with pytest.raises(TypeError):
        apply_marker_definition_transaction(active, storage, command)

    assert storage.save_calls == []


def test_missing_save_method_is_type_error_only_after_valid_pure_update():
    with pytest.raises(TypeError):
        apply_marker_definition_transaction(
            _active(),
            object(),
            UpdateMarkerDefinition("single", "Nuevo pico", 9),
        )


def test_impossible_save_return_is_type_error_after_one_attempt_without_retry():
    active = _active()
    storage = StorageDouble(object())

    with pytest.raises(TypeError):
        apply_marker_definition_transaction(
            active,
            storage,
            UpdateMarkerDefinition("single", "Nuevo pico", 9),
        )

    assert len(storage.save_calls) == 1
    assert _definition(active.state, "single").label == "Pico"


def test_real_yaml_success_updates_all_references_and_only_active_file(tmp_path):
    path = tmp_path / "active.yaml"
    inactive = tmp_path / "inactive.yaml"
    active = _active(str(path))
    delegate = YamlAnnotationStorage()
    assert delegate.save(str(path), active.document) is None
    active_before = path.read_bytes()
    inactive.write_bytes(b"inactive bytes\n")
    inactive_before = inactive.read_bytes()
    storage = CountingStorage(delegate)

    result = apply_marker_definition_transaction(
        active,
        storage,
        UpdateMarkerDefinition("multiple", "Artefacto cardíaco Ω", -4.75),
    )

    assert isinstance(result, ActiveAnnotations)
    assert len(storage.save_calls) == 1
    active_bytes = path.read_bytes()
    assert active_bytes != active_before
    assert "Artefacto cardíaco Ω".encode() in active_bytes
    assert b"# previous_sampling_rate: 250\n" in active_bytes
    assert inactive.read_bytes() == inactive_before
    assert set(tmp_path.iterdir()) == {path, inactive}
    assert not list(tmp_path.glob(f".{path.name}.*.tmp"))
    loaded = delegate.load(str(path))
    assert isinstance(loaded, AnnotationDocument)
    assert loaded.study_sha256 == active.document.study_sha256
    assert loaded.sampling_rate == active.document.sampling_rate
    assert loaded.previous_sampling_rate == active.document.previous_sampling_rate
    assert loaded.schema_version == active.document.schema_version
    assert tuple(
        (
            annotation.type_id,
            annotation.channel_index,
            annotation.start_index,
            annotation.end_exclusive,
        )
        for annotation in loaded.state.annotations
        if isinstance(annotation, IntervalAnnotation)
    ) == tuple(
        (
            annotation.type_id,
            annotation.channel_index,
            annotation.start_index,
            annotation.end_exclusive,
        )
        for annotation in active.state.annotations
        if isinstance(annotation, IntervalAnnotation)
    )
    resolved = _resolved_references(loaded.state, "multiple")
    assert tuple(reference[1:] for reference in resolved) == (
        ("multiple", "Artefacto cardíaco Ω", -4.75),
        ("multiple", "Artefacto cardíaco Ω", -4.75),
    )
    assert all(reference[0].startswith("a-v2-") for reference in resolved)


@pytest.mark.parametrize("failure_point", ("fsync", "replace"))
def test_real_yaml_io_failure_preserves_bytes_active_and_no_temporary(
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
    result = apply_marker_definition_transaction(
        active,
        storage,
        UpdateMarkerDefinition("multiple", "Movimiento", 8.25),
    )

    assert isinstance(result, MarkerDefinitionTransactionFailure)
    assert result.error.kind is AnnotationStorageErrorKind.WRITE_FAILED
    assert result.active is active
    assert len(storage.save_calls) == 1
    assert path.read_bytes() == active_before
    assert inactive.read_bytes() == inactive_before
    assert set(tmp_path.iterdir()) == {path, inactive}
    assert not list(tmp_path.glob(f".{path.name}.*.tmp"))
    if failure_point == "fsync":
        assert replace_calls == []


def test_create_appends_definition_and_preserves_previous_objects_and_annotations():
    state = _state()
    command = CreateMarkerDefinition(MarkerKind.INTERVAL, "Sueño Ω", -1.25)

    result = apply_marker_definition_create(
        state,
        command,
        type_id="type-11111111-1111-4111-8111-111111111111",
    )

    assert isinstance(result, AnnotationState)
    assert result.definitions[:-1] == state.definitions
    assert all(
        after is before
        for before, after in zip(
            state.definitions, result.definitions[:-1], strict=True
        )
    )
    assert result.annotations is state.annotations
    assert result.definitions[-1] == MarkerDefinition(
        "type-11111111-1111-4111-8111-111111111111",
        MarkerKind.INTERVAL,
        "Sueño Ω",
        -1.25,
    )
    with pytest.raises(FrozenInstanceError):
        command.label = "otro"


@pytest.mark.parametrize(
    ("command", "type_id", "code"),
    (
        pytest.param(
            CreateMarkerDefinition(MarkerKind.FIDUCIAL, "Nueva", 1),
            "single",
            AnnotationErrorCode.DUPLICATE_TYPE_ID,
            id="duplicate-generated-id",
        ),
        pytest.param(
            CreateMarkerDefinition(MarkerKind.FIDUCIAL, "", 1),
            "type-new",
            AnnotationErrorCode.EMPTY_LABEL,
            id="empty-label",
        ),
        pytest.param(
            CreateMarkerDefinition(MarkerKind.FIDUCIAL, "Pico", 1),
            "type-new",
            AnnotationErrorCode.DUPLICATE_LABEL,
            id="duplicate-label",
        ),
        pytest.param(
            CreateMarkerDefinition(MarkerKind.FIDUCIAL, "Nueva", float("nan")),
            "type-new",
            AnnotationErrorCode.NON_FINITE_NUMERIC_VALUE,
            id="non-finite",
        ),
    ),
)
def test_create_rejections_keep_previous_state(command, type_id, code):
    state = _state()

    result = apply_marker_definition_create(state, command, type_id=type_id)

    assert isinstance(result, MarkerDefinitionCreateRejected)
    assert result.code is code
    assert result.state is state


def test_create_transaction_generates_short_id_regenerates_collision_and_saves_once():
    collision = UUID("11111111-1111-4111-8111-111111111111")
    accepted = UUID("abcdefab-cdef-4abc-8def-abcdefabcdef")
    state = AnnotationState(
        channel_count=_state().channel_count,
        sample_count=_state().sample_count,
        definitions=_state().definitions + (
            MarkerDefinition("t-111111111111", MarkerKind.FIDUCIAL, "Colisión", 8),
        ),
        annotations=_state().annotations,
    )
    active = replace(
        _active(),
        document=replace(_active().document, state=state),
    )
    generated = iter((collision, accepted))
    storage = StorageDouble()

    result = apply_marker_definition_create_transaction(
        active,
        storage,
        CreateMarkerDefinition(MarkerKind.FIDUCIAL, "Nueva", 9),
        uuid_factory=lambda: next(generated),
    )

    assert isinstance(result, ActiveAnnotations)
    assert len(storage.save_calls) == 1
    assert result.state.definitions[-1].type_id == "t-abcdefabcdef"
    assert len(result.state.definitions[-1].type_id) == 14
    assert result.state.definitions[-1].label == "Nueva"
    assert result.state.annotations is active.state.annotations


def test_existing_long_id_is_preserved_when_edited_and_when_creating_another():
    long_type_id = "type-11111111-1111-4111-8111-111111111111"
    legacy = MarkerDefinition(
        long_type_id,
        MarkerKind.FIDUCIAL,
        "Legado",
        1,
    )
    state = AnnotationState(
        channel_count=1,
        sample_count=3,
        definitions=(legacy,),
        annotations=(),
    )

    edited = apply_marker_definition_update(
        state,
        UpdateMarkerDefinition(long_type_id, "Legado editado", 2),
    )

    assert isinstance(edited, AnnotationState)
    assert edited.definitions[0].type_id == long_type_id
    active = replace(
        _active(),
        document=replace(
            _active().document,
            state=edited,
            visible_channel_indices=(0,),
        ),
    )
    storage = StorageDouble()
    created = apply_marker_definition_create_transaction(
        active,
        storage,
        CreateMarkerDefinition(MarkerKind.INTERVAL, "Nueva", 3),
        uuid_factory=lambda: UUID("22222222-2222-4222-8222-222222222222"),
    )

    assert isinstance(created, ActiveAnnotations)
    assert len(storage.save_calls) == 1
    assert created.state.definitions[0] is edited.definitions[0]
    assert created.state.definitions[0].type_id == long_type_id
    assert created.state.definitions[-1].type_id == "t-222222222222"


def test_create_transaction_rejection_and_write_failure_never_publish_candidate():
    active = _active()
    rejected_storage = StorageDouble()
    rejected = apply_marker_definition_create_transaction(
        active,
        rejected_storage,
        CreateMarkerDefinition(MarkerKind.FIDUCIAL, "Pico", 4),
        uuid_factory=lambda: UUID("33333333-3333-4333-8333-333333333333"),
    )
    assert isinstance(rejected, MarkerDefinitionCreateRejected)
    assert rejected.code is AnnotationErrorCode.DUPLICATE_LABEL
    assert rejected.state is active.state
    assert rejected_storage.save_calls == []

    error = AnnotationStorageError(
        AnnotationStorageErrorKind.WRITE_FAILED,
        active.path,
        "write_yaml_atomically",
        "injected",
    )
    failing_storage = StorageDouble(error)
    failed = apply_marker_definition_create_transaction(
        active,
        failing_storage,
        CreateMarkerDefinition(MarkerKind.INTERVAL, "Nueva", 5),
        uuid_factory=lambda: UUID("44444444-4444-4444-8444-444444444444"),
    )
    assert isinstance(failed, MarkerDefinitionTransactionFailure)
    assert failed.active is active
    assert len(failing_storage.save_calls) == 1
    assert active.state.definitions == DEFINITIONS
