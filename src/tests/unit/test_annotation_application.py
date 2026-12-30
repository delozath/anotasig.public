"""G04-ARCH1: servicio de aplicación detrás del puerto de entrada."""

from hashlib import sha256
from uuid import UUID

import pytest

from anotasig.application.annotation_application import AnnotationApplicationService
from anotasig.domain import (
    AnnotationErrorCode,
    AnnotationState,
    Channel,
    CommandRejected,
    FiducialAnnotation,
    IntervalAnnotation,
    MarkerDefinition,
    MarkerKind,
    Study,
)
from anotasig.ports import (
    ApplyIntervalToAllRequest,
    ApplyPointEventToAllRequest,
    ActiveAnnotationFailure,
    ActiveAnnotations,
    AnnotationDocument,
    AnnotationTransactionFailure,
    AnnotationStorageError,
    AnnotationStorageErrorKind,
    CreateMarkerDefinition,
    CreateFiducialRequest,
    CreateIntervalRequest,
    DeleteIntervalRequest,
    DeleteFiducialRequest,
    MarkerDefinitionTransactionFailure,
    MoveFiducialRequest,
    UpdateIntervalRequest,
    UpdateMarkerDefinition,
    UpdateVisibleChannelsRequest,
)


def test_apply_point_event_to_all_saves_once_and_keeps_copies_independent(tmp_path):
    service, storage = _confirmed_service(tmp_path)
    defined = service.create_marker_definition(
        CreateMarkerDefinition(MarkerKind.POINT_EVENT, "Evento", 1)
    )
    source = service.create_fiducial(
        CreateFiducialRequest(defined.state.definitions[0].type_id, 1, 1)
    )
    original = source.state.annotations[0]
    new_id = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    generated = iter((UUID(original.annotation_id), new_id))
    service._annotation_id_factory = lambda: next(generated)
    saves = len(storage.save_calls)

    result = service.apply_point_event_to_all(
        ApplyPointEventToAllRequest(original.annotation_id)
    )

    assert isinstance(result, ActiveAnnotations)
    assert service.active is result
    assert len(storage.save_calls) == saves + 1
    assert storage.save_calls[-1][1] is result.document
    assert result.state.annotations[0] is original
    copy = result.state.annotations[1]
    assert isinstance(copy, FiducialAnnotation)
    assert (copy.annotation_id, copy.channel_index, copy.sample_index) == (
        str(new_id), 0, 1,
    )
    changed = service.move_fiducial(MoveFiducialRequest(copy.annotation_id, 0))
    assert changed.state.annotations[0] is original
    assert changed.state.annotations[1].sample_index == 0


def test_apply_point_event_to_all_rejects_and_rolls_back(tmp_path):
    service, storage = _confirmed_service(tmp_path)
    defined = service.create_marker_definition(
        CreateMarkerDefinition(MarkerKind.POINT_EVENT, "Evento", 1)
    )
    active = service.create_fiducial(
        CreateFiducialRequest(defined.state.definitions[0].type_id, 0, 1)
    )
    saves = len(storage.save_calls)
    rejected = service.apply_point_event_to_all(
        ApplyPointEventToAllRequest("missing")
    )
    assert isinstance(rejected, CommandRejected)
    assert rejected.state is active.state
    assert len(storage.save_calls) == saves
    storage.save_error = AnnotationStorageError(
        AnnotationStorageErrorKind.WRITE_FAILED,
        active.path,
        "save",
        "fallo inyectado",
    )

    failed = service.apply_point_event_to_all(
        ApplyPointEventToAllRequest(active.state.annotations[0].annotation_id)
    )

    assert isinstance(failed, AnnotationTransactionFailure)
    assert service.active is active and failed.active is active
    assert storage.documents[active.path] is active.document
    assert len(storage.save_calls) == saves + 1
    with pytest.raises(TypeError, match="ApplyPointEventToAllRequest"):
        service.apply_point_event_to_all(object())


def test_apply_interval_to_all_saves_once_retries_id_collisions_and_keeps_copies_independent(tmp_path):
    service, storage = _confirmed_service(tmp_path)
    defined = service.create_marker_definition(CreateMarkerDefinition(MarkerKind.INTERVAL, "Intervalo", 1))
    source = service.create_interval(CreateIntervalRequest(defined.state.definitions[0].type_id, 1, 0, 2))
    original = source.state.annotations[0]
    new_id = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    generated = iter((UUID(original.annotation_id), new_id))
    service._annotation_id_factory = lambda: next(generated)
    saves = len(storage.save_calls)
    result = service.apply_interval_to_all(ApplyIntervalToAllRequest(original.annotation_id))
    assert isinstance(result, ActiveAnnotations)
    assert service.active is result
    assert len(storage.save_calls) == saves + 1
    assert storage.save_calls[-1][1] is result.document
    assert result.state.annotations[0] is original
    copy = result.state.annotations[1]
    assert (copy.annotation_id, copy.channel_index, copy.start_index, copy.end_exclusive) == (str(new_id), 0, 0, 2)
    changed = service.update_interval(UpdateIntervalRequest(copy.annotation_id, 1, 2))
    assert changed.state.annotations[0] is original
    assert changed.state.annotations[1].start_index == 1


def test_apply_interval_to_all_rejection_and_save_failure_keep_previous_active(tmp_path):
    service, storage = _confirmed_service(tmp_path)
    defined = service.create_marker_definition(CreateMarkerDefinition(MarkerKind.INTERVAL, "Intervalo", 1))
    active = service.create_interval(CreateIntervalRequest(defined.state.definitions[0].type_id, 0, 0, 2))
    saves = len(storage.save_calls)
    rejected = service.apply_interval_to_all(ApplyIntervalToAllRequest("missing"))
    assert isinstance(rejected, CommandRejected)
    assert rejected.state is active.state
    assert len(storage.save_calls) == saves
    storage.save_error = AnnotationStorageError(AnnotationStorageErrorKind.WRITE_FAILED, active.path, "save", "fallo inyectado")
    failed = service.apply_interval_to_all(ApplyIntervalToAllRequest(active.state.annotations[0].annotation_id))
    assert isinstance(failed, AnnotationTransactionFailure)
    assert service.active is active and failed.active is active
    assert storage.documents[active.path] is active.document
    assert len(storage.save_calls) == saves + 1
    with pytest.raises(TypeError, match="ApplyIntervalToAllRequest"):
        service.apply_interval_to_all(object())


def test_apply_interval_to_all_reserves_ids_within_batch_and_exhaustion_never_saves(tmp_path):
    storage = MemoryStorage()
    service = AnnotationApplicationService(storage)
    study = _study(tmp_path)
    six = Study(source_file=study.source_file, source_format=study.source_format,
                file_sha256=study.file_sha256, channels=(study.channels[0],) * 6)
    active = service.prepare_activation(six)
    service.confirm_activation(active)
    defined = service.create_marker_definition(CreateMarkerDefinition(MarkerKind.INTERVAL, "Intervalo", 1))
    active = service.create_interval(CreateIntervalRequest(defined.state.definitions[0].type_id, 2, 0, 2))
    original = active.state.annotations[0]
    ids = [UUID(int=i) for i in range(1, 6)]
    generated = iter((UUID(original.annotation_id), ids[0], ids[0], *ids[1:]))
    service._annotation_id_factory = lambda: next(generated)
    saves = len(storage.save_calls)
    result = service.apply_interval_to_all(ApplyIntervalToAllRequest(original.annotation_id))
    assert isinstance(result, ActiveAnnotations)
    assert len({a.annotation_id for a in result.state.annotations}) == 6
    assert {a.channel_index for a in result.state.annotations} == set(range(6))
    assert len(storage.save_calls) == saves + 1
    service._annotation_id_factory = lambda: UUID(original.annotation_id)
    with pytest.raises(RuntimeError, match="único"):
        service.apply_interval_to_all(ApplyIntervalToAllRequest(original.annotation_id))
    assert service.active is result
    assert len(storage.save_calls) == saves + 1


class MemoryStorage:
    def __init__(self) -> None:
        self.documents = {}
        self.load_calls = []
        self.save_calls = []
        self.save_error = None

    def load(self, path):
        self.load_calls.append(path)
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


def _study(tmp_path, stem="record"):
    source = tmp_path / f"{stem}.csv"
    payload = b"1,2\n3,4\n"
    source.write_bytes(payload)
    return Study(
        source_file=str(source),
        source_format="csv",
        file_sha256=sha256(payload).hexdigest(),
        channels=(Channel((1.0, 3.0), 10), Channel((2.0, 4.0), 10)),
    )


def _confirmed_service(tmp_path):
    storage = MemoryStorage()
    service = AnnotationApplicationService(storage)
    candidate = service.prepare_activation(_study(tmp_path))
    assert isinstance(candidate, ActiveAnnotations)
    service.confirm_activation(candidate)
    return service, storage


def test_prepare_does_not_publish_and_confirm_accepts_only_latest_candidate(tmp_path):
    storage = MemoryStorage()
    service = AnnotationApplicationService(storage)
    candidate = service.prepare_activation(_study(tmp_path))

    assert isinstance(candidate, ActiveAnnotations)
    assert service.active is None
    assert len(storage.save_calls) == 1
    assert service.confirm_activation(candidate) is candidate
    assert service.active is candidate

    with pytest.raises(ValueError, match="último candidato"):
        service.confirm_activation(candidate)


def test_visible_channels_save_once_publish_and_roll_back_on_failure(tmp_path):
    service, storage = _confirmed_service(tmp_path)
    active = service.active
    saves = len(storage.save_calls)

    updated = service.update_visible_channels(UpdateVisibleChannelsRequest((1,)))

    assert isinstance(updated, ActiveAnnotations)
    assert service.active is updated
    assert updated.document.visible_channel_indices == (1,)
    assert updated.state is active.state
    assert len(storage.save_calls) == saves + 1
    assert storage.save_calls[-1] == (active.path, updated.document)

    storage.save_error = AnnotationStorageError(
        AnnotationStorageErrorKind.WRITE_FAILED,
        active.path,
        "write_yaml_atomically",
        "fallo inyectado",
    )
    failed = service.update_visible_channels(UpdateVisibleChannelsRequest((0,)))

    assert isinstance(failed, AnnotationTransactionFailure)
    assert failed.active is updated and service.active is updated
    assert storage.documents[active.path] is updated.document
    assert len(storage.save_calls) == saves + 2
    with pytest.raises(TypeError, match="UpdateVisibleChannelsRequest"):
        service.update_visible_channels(object())


def test_annotation_and_definition_transactions_preserve_visible_channels(tmp_path):
    service, _storage = _confirmed_service(tmp_path)
    selected = service.update_visible_channels(UpdateVisibleChannelsRequest((1,)))

    defined = service.create_marker_definition(
        CreateMarkerDefinition(MarkerKind.FIDUCIAL, "Pico", 1)
    )
    created = service.create_fiducial(
        CreateFiducialRequest(defined.state.definitions[0].type_id, 1, 0)
    )

    assert selected.document.visible_channel_indices == (1,)
    assert defined.document.visible_channel_indices == (1,)
    assert created.document.visible_channel_indices == (1,)


def test_unconfirmed_replacement_keeps_previous_active(tmp_path):
    service, _storage = _confirmed_service(tmp_path)
    previous = service.active

    candidate = service.prepare_activation(_study(tmp_path, "other"))

    assert isinstance(candidate, ActiveAnnotations)
    assert service.active is previous


def test_alternative_activation_prepares_replaces_fails_and_returns(tmp_path):
    service, storage = _confirmed_service(tmp_path)
    study = _study(tmp_path)
    original = service.active
    assert original is not None
    alternative_path = str(tmp_path / "alternative.yaml")
    alternative_document = AnnotationDocument(
        original.document.study_sha256,
        original.document.sampling_rate,
        AnnotationState(
            channel_count=study.channel_count,
            sample_count=study.sample_count,
            definitions=(
                MarkerDefinition("alternative", MarkerKind.FIDUCIAL, "Otro", 2),
            ),
            annotations=(
                FiducialAnnotation("alternative-mark", "alternative", 1, 1),
            ),
        ),
    )
    storage.documents[alternative_path] = alternative_document

    prepared = service.prepare_alternative_activation(study, alternative_path)

    assert isinstance(prepared, ActiveAnnotations)
    assert prepared.path == alternative_path
    assert prepared.document is alternative_document
    assert service.active is original
    assert service.confirm_activation(prepared) is prepared
    assert service.active is prepared

    failure = service.prepare_alternative_activation(
        study, str(tmp_path / "missing.yaml")
    )

    assert isinstance(failure, ActiveAnnotationFailure)
    assert failure.active is prepared
    assert service.active is prepared
    with pytest.raises(ValueError, match="último candidato"):
        service.confirm_activation(prepared)

    returned = service.prepare_alternative_activation(study, original.path)
    assert isinstance(returned, ActiveAnnotations)
    assert returned.document is original.document
    assert service.active is prepared
    service.confirm_activation(returned)
    assert service.active is returned

    with pytest.raises(TypeError, match="Study"):
        service.prepare_alternative_activation(object(), original.path)
    with pytest.raises(TypeError, match="cadena"):
        service.prepare_alternative_activation(study, object())
    with pytest.raises(ValueError, match="vacío"):
        service.prepare_alternative_activation(study, "")


def test_create_update_and_write_failure_publish_only_persisted_state(tmp_path):
    service, storage = _confirmed_service(tmp_path)
    initial = service.active
    created = service.create_marker_definition(
        CreateMarkerDefinition(MarkerKind.FIDUCIAL, "Pico", 1)
    )
    assert isinstance(created, ActiveAnnotations)
    assert service.active is created and service.active is not initial
    assert len(created.state.definitions) == 1

    updated = service.update_marker_definition(
        UpdateMarkerDefinition(created.state.definitions[0].type_id, "Pico Ω", 2)
    )
    assert isinstance(updated, ActiveAnnotations)
    assert service.active is updated
    assert updated.state.definitions[0].label == "Pico Ω"

    storage.save_error = AnnotationStorageError(
        AnnotationStorageErrorKind.WRITE_FAILED,
        updated.path,
        "write_yaml_atomically",
        "fallo inyectado",
    )
    failed = service.update_marker_definition(
        UpdateMarkerDefinition(updated.state.definitions[0].type_id, "Pendiente", 3)
    )
    assert isinstance(failed, MarkerDefinitionTransactionFailure)
    assert service.active is updated


def test_operations_require_a_confirmed_active(tmp_path):
    service = AnnotationApplicationService(MemoryStorage())
    with pytest.raises(RuntimeError, match="activo confirmado"):
        service.create_marker_definition(
            CreateMarkerDefinition(MarkerKind.INTERVAL, "Intervalo", 1)
        )
    with pytest.raises(TypeError, match="candidate"):
        service.confirm_activation(object())


def test_create_fiducial_generates_uuid_persists_once_and_publishes(tmp_path):
    generated = UUID("12345678-1234-4234-8234-123456789abc")
    storage = MemoryStorage()
    service = AnnotationApplicationService(
        storage,
        annotation_id_factory=lambda: generated,
    )
    candidate = service.prepare_activation(_study(tmp_path))
    assert isinstance(candidate, ActiveAnnotations)
    service.confirm_activation(candidate)
    definition = service.create_marker_definition(
        CreateMarkerDefinition(MarkerKind.FIDUCIAL, "Pico", 1)
    )
    assert isinstance(definition, ActiveAnnotations)
    save_count = len(storage.save_calls)

    result = service.create_fiducial(
        CreateFiducialRequest(definition.state.definitions[0].type_id, 1, 0)
    )

    assert isinstance(result, ActiveAnnotations)
    assert service.active is result
    assert len(storage.save_calls) == save_count + 1
    created = result.state.annotations[-1]
    assert created.annotation_id == str(generated)
    assert (created.type_id, created.channel_index, created.sample_index) == (
        definition.state.definitions[0].type_id,
        1,
        0,
    )
    assert storage.documents[result.path] == result.document


def test_create_fiducial_failure_keeps_active_and_validates_factory(tmp_path):
    generated = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    storage = MemoryStorage()
    service = AnnotationApplicationService(
        storage,
        annotation_id_factory=lambda: generated,
    )
    candidate = service.prepare_activation(_study(tmp_path))
    assert isinstance(candidate, ActiveAnnotations)
    service.confirm_activation(candidate)
    active = service.create_marker_definition(
        CreateMarkerDefinition(MarkerKind.FIDUCIAL, "Pico", 1)
    )
    assert isinstance(active, ActiveAnnotations)
    storage.save_error = AnnotationStorageError(
        AnnotationStorageErrorKind.WRITE_FAILED,
        active.path,
        "write_yaml_atomically",
        "fallo inyectado",
    )

    failed = service.create_fiducial(
        CreateFiducialRequest(active.state.definitions[0].type_id, 0, 1)
    )

    assert isinstance(failed, AnnotationTransactionFailure)
    assert failed.active is active and service.active is active
    assert active.state.annotations == ()
    with pytest.raises(TypeError, match="CreateFiducialRequest"):
        service.create_fiducial(object())

    invalid_factory = AnnotationApplicationService(
        MemoryStorage(), annotation_id_factory=lambda: "no-uuid"
    )
    invalid_candidate = invalid_factory.prepare_activation(_study(tmp_path, "bad-id"))
    assert isinstance(invalid_candidate, ActiveAnnotations)
    invalid_factory.confirm_activation(invalid_candidate)
    invalid_active = invalid_factory.create_marker_definition(
        CreateMarkerDefinition(MarkerKind.FIDUCIAL, "Otro", 1)
    )
    assert isinstance(invalid_active, ActiveAnnotations)
    with pytest.raises(TypeError, match="devolver UUID"):
        invalid_factory.create_fiducial(
            CreateFiducialRequest(invalid_active.state.definitions[0].type_id, 0, 0)
        )


def test_move_and_delete_fiducial_publish_only_after_one_successful_save(tmp_path):
    generated = UUID("12345678-1234-4234-8234-123456789abc")
    storage = MemoryStorage()
    service = AnnotationApplicationService(
        storage,
        annotation_id_factory=lambda: generated,
    )
    candidate = service.prepare_activation(_study(tmp_path))
    assert isinstance(candidate, ActiveAnnotations)
    service.confirm_activation(candidate)
    definition = service.create_marker_definition(
        CreateMarkerDefinition(MarkerKind.FIDUCIAL, "Pico", 1)
    )
    assert isinstance(definition, ActiveAnnotations)
    created = service.create_fiducial(
        CreateFiducialRequest(definition.state.definitions[0].type_id, 1, 0)
    )
    assert isinstance(created, ActiveAnnotations)
    annotation_id = created.state.annotations[0].annotation_id
    saves_before_move = len(storage.save_calls)

    moved = service.move_fiducial(MoveFiducialRequest(annotation_id, 1))

    assert isinstance(moved, ActiveAnnotations)
    assert service.active is moved
    assert len(storage.save_calls) == saves_before_move + 1
    fiducial = moved.state.annotations[0]
    assert (fiducial.annotation_id, fiducial.channel_index, fiducial.sample_index) == (
        annotation_id,
        1,
        1,
    )
    rejected = service.move_fiducial(MoveFiducialRequest(annotation_id, 2))
    assert isinstance(rejected, CommandRejected)
    assert service.active is moved
    assert len(storage.save_calls) == saves_before_move + 1

    storage.save_error = AnnotationStorageError(
        AnnotationStorageErrorKind.WRITE_FAILED,
        moved.path,
        "write_yaml_atomically",
        "fallo inyectado",
    )
    failed = service.delete_fiducial(DeleteFiducialRequest(annotation_id))
    assert isinstance(failed, AnnotationTransactionFailure)
    assert service.active is moved
    assert len(storage.save_calls) == saves_before_move + 2

    storage.save_error = None
    deleted = service.delete_fiducial(DeleteFiducialRequest(annotation_id))
    assert isinstance(deleted, ActiveAnnotations)
    assert service.active is deleted
    assert deleted.state.annotations == ()
    assert len(storage.save_calls) == saves_before_move + 3
    with pytest.raises(TypeError, match="MoveFiducialRequest"):
        service.move_fiducial(object())
    with pytest.raises(TypeError, match="DeleteFiducialRequest"):
        service.delete_fiducial(object())


def test_create_and_update_overlapping_intervals_persist_once_and_keep_identity(
    tmp_path,
):
    generated = iter(
        (
            UUID("12345678-1234-4234-8234-123456789abc"),
            UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
        )
    )
    storage = MemoryStorage()
    service = AnnotationApplicationService(
        storage,
        annotation_id_factory=lambda: next(generated),
    )
    candidate = service.prepare_activation(_study(tmp_path))
    assert isinstance(candidate, ActiveAnnotations)
    service.confirm_activation(candidate)
    definition = service.create_marker_definition(
        CreateMarkerDefinition(MarkerKind.INTERVAL, "Artefacto", 2)
    )
    assert isinstance(definition, ActiveAnnotations)
    type_id = definition.state.definitions[0].type_id
    saves_before = len(storage.save_calls)

    first = service.create_interval(CreateIntervalRequest(type_id, 1, 0, 2))
    second = service.create_interval(CreateIntervalRequest(type_id, 1, 1, 2))

    assert isinstance(first, ActiveAnnotations)
    assert isinstance(second, ActiveAnnotations)
    assert service.active is second
    assert len(storage.save_calls) == saves_before + 2
    intervals = second.state.annotations
    assert len(intervals) == 2
    assert all(isinstance(value, IntervalAnnotation) for value in intervals)
    assert [(value.start_index, value.end_exclusive) for value in intervals] == [
        (0, 2),
        (1, 2),
    ]
    annotation_id = intervals[0].annotation_id

    updated = service.update_interval(
        UpdateIntervalRequest(annotation_id, start_index=0, end_exclusive=1)
    )

    assert isinstance(updated, ActiveAnnotations)
    assert service.active is updated
    assert len(storage.save_calls) == saves_before + 3
    changed = updated.state.annotations[0]
    assert isinstance(changed, IntervalAnnotation)
    assert (
        changed.annotation_id,
        changed.type_id,
        changed.channel_index,
        changed.start_index,
        changed.end_exclusive,
    ) == (annotation_id, type_id, 1, 0, 1)


def test_interval_rejection_and_write_failure_keep_confirmed_active(tmp_path):
    storage = MemoryStorage()
    service = AnnotationApplicationService(storage)
    candidate = service.prepare_activation(_study(tmp_path))
    assert isinstance(candidate, ActiveAnnotations)
    service.confirm_activation(candidate)
    active = service.create_marker_definition(
        CreateMarkerDefinition(MarkerKind.INTERVAL, "Artefacto", 2)
    )
    assert isinstance(active, ActiveAnnotations)
    type_id = active.state.definitions[0].type_id
    saves_before = len(storage.save_calls)

    rejected = service.create_interval(CreateIntervalRequest(type_id, 0, 1, 1))

    assert isinstance(rejected, CommandRejected)
    assert service.active is active
    assert len(storage.save_calls) == saves_before

    storage.save_error = AnnotationStorageError(
        AnnotationStorageErrorKind.WRITE_FAILED,
        active.path,
        "write_yaml_atomically",
        "fallo inyectado",
    )
    failed = service.create_interval(CreateIntervalRequest(type_id, 0, 0, 1))

    assert isinstance(failed, AnnotationTransactionFailure)
    assert failed.active is active and service.active is active
    assert len(storage.save_calls) == saves_before + 1
    with pytest.raises(TypeError, match="CreateIntervalRequest"):
        service.create_interval(object())
    with pytest.raises(TypeError, match="UpdateIntervalRequest"):
        service.update_interval(object())


def test_delete_interval_validates_geometry_and_publishes_only_after_save(
    tmp_path,
):
    storage = MemoryStorage()
    service = AnnotationApplicationService(storage)
    candidate = service.prepare_activation(_study(tmp_path))
    assert isinstance(candidate, ActiveAnnotations)
    service.confirm_activation(candidate)
    interval_definition = service.create_marker_definition(
        CreateMarkerDefinition(MarkerKind.INTERVAL, "Artefacto", 2)
    )
    assert isinstance(interval_definition, ActiveAnnotations)
    interval = service.create_interval(
        CreateIntervalRequest(
            interval_definition.state.definitions[0].type_id,
            0,
            0,
            2,
        )
    )
    assert isinstance(interval, ActiveAnnotations)
    annotation_id = interval.state.annotations[0].annotation_id
    saves_before = len(storage.save_calls)
    storage.save_error = AnnotationStorageError(
        AnnotationStorageErrorKind.WRITE_FAILED,
        interval.path,
        "write_yaml_atomically",
        "fallo inyectado",
    )

    failed = service.delete_interval(DeleteIntervalRequest(annotation_id))

    assert isinstance(failed, AnnotationTransactionFailure)
    assert failed.active is interval and service.active is interval
    assert storage.documents[interval.path] is interval.document
    assert len(storage.save_calls) == saves_before + 1

    storage.save_error = None
    deleted = service.delete_interval(DeleteIntervalRequest(annotation_id))

    assert isinstance(deleted, ActiveAnnotations)
    assert service.active is deleted
    assert deleted.state.annotations == ()
    assert len(storage.save_calls) == saves_before + 2
    missing = service.delete_interval(DeleteIntervalRequest(annotation_id))
    assert isinstance(missing, CommandRejected)
    assert missing.state is deleted.state and service.active is deleted
    assert len(storage.save_calls) == saves_before + 2

    fiducial_definition = service.create_marker_definition(
        CreateMarkerDefinition(MarkerKind.FIDUCIAL, "Pico", 3)
    )
    assert isinstance(fiducial_definition, ActiveAnnotations)
    fiducial = service.create_fiducial(
        CreateFiducialRequest(
            fiducial_definition.state.definitions[-1].type_id,
            0,
            1,
        )
    )
    assert isinstance(fiducial, ActiveAnnotations)
    saves_before_mismatch = len(storage.save_calls)
    mismatch = service.delete_interval(
        DeleteIntervalRequest(fiducial.state.annotations[0].annotation_id)
    )
    assert isinstance(mismatch, CommandRejected)
    assert mismatch.code is AnnotationErrorCode.ANNOTATION_KIND_MISMATCH
    assert mismatch.state is fiducial.state and service.active is fiducial
    assert len(storage.save_calls) == saves_before_mismatch
    with pytest.raises(TypeError, match="DeleteIntervalRequest"):
        service.delete_interval(object())
