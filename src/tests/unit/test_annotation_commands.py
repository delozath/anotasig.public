"""Aplicación pura de comandos de anotación, sin persistencia ni GUI."""

from dataclasses import FrozenInstanceError

import pytest

from anotasig.domain import (
    ApplyIntervalToAll,
    ApplyPointEventToAll,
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
    apply_annotation_command,
)


@pytest.mark.parametrize("channel_count", [1, 2, 6, 20])
def test_apply_point_event_to_all_keeps_source_and_independent_copies(channel_count):
    source = FiducialAnnotation("source", "event", channel_count - 1, 4)
    existing = FiducialAnnotation("existing", "event", 0, 4)
    initial = _state(channel_count=channel_count, annotations=(source, existing))
    ids = tuple(f"copy-{i}" for i in range(channel_count - 1))

    copied = _accepted(
        apply_annotation_command(initial, ApplyPointEventToAll("source", ids))
    )

    assert copied.annotations[:2] == (source, existing)
    assert copied.annotations[0] is source
    assert len(copied.annotations) == channel_count + 1
    assert [
        (annotation.channel_index, annotation.type_id, annotation.sample_index)
        for annotation in copied.annotations[2:]
    ] == [(channel, "event", 4) for channel in range(channel_count - 1)]
    if ids:
        changed = _accepted(
            apply_annotation_command(copied, MoveFiducial(ids[0], 3))
        )
        assert changed.annotations[:2] == initial.annotations
        assert changed.annotations[3:] == copied.annotations[3:]
        assert changed.annotations[2].sample_index == 3
        repeated_ids = tuple(
            f"repeat-{index}" for index in range(channel_count - 1)
        )
        repeated = _accepted(
            apply_annotation_command(
                changed,
                ApplyPointEventToAll("source", repeated_ids),
            )
        )
        assert repeated.annotations[: len(changed.annotations)] == changed.annotations
        assert [
            (annotation.channel_index, annotation.sample_index)
            for annotation in repeated.annotations[len(changed.annotations):]
        ] == [(channel, 4) for channel in range(channel_count - 1)]
    assert initial.annotations == (source, existing)


@pytest.mark.parametrize("target,ids,code", [
    ("", ("a", "b"), AnnotationErrorCode.EMPTY_ANNOTATION_ID),
    ("missing", ("a", "b"), AnnotationErrorCode.ANNOTATION_NOT_FOUND),
    ("interval", ("a", "b"), AnnotationErrorCode.ANNOTATION_KIND_MISMATCH),
    ("fiducial", ("a", "b"), AnnotationErrorCode.ANNOTATION_KIND_MISMATCH),
    ("event", ("a", "event"), AnnotationErrorCode.DUPLICATE_ANNOTATION_ID),
    ("event", ("a", "a"), AnnotationErrorCode.DUPLICATE_ANNOTATION_ID),
    ("event", ("a", ""), AnnotationErrorCode.EMPTY_ANNOTATION_ID),
])
def test_apply_point_event_to_all_rejects_entire_candidate(target, ids, code):
    initial = _state(channel_count=3, annotations=(
        FiducialAnnotation("event", "event", 1, 4),
        FiducialAnnotation("fiducial", "fid-peak", 0, 1),
        IntervalAnnotation("interval", "int-artifact", 0, 0, 5),
    ))

    result = apply_annotation_command(initial, ApplyPointEventToAll(target, ids))

    assert isinstance(result, CommandRejected)
    assert result.code is code
    assert result.state is initial
    assert len(initial.annotations) == 3


@pytest.mark.parametrize("ids,error", [([], TypeError), ((1,), TypeError), ((), ValueError)])
def test_apply_point_event_to_all_rejects_malformed_copy_ids(ids, error):
    initial = _state(
        channel_count=2,
        annotations=(FiducialAnnotation("event", "event", 0, 4),),
    )
    with pytest.raises(error):
        apply_annotation_command(initial, ApplyPointEventToAll("event", ids))


@pytest.mark.parametrize("channel_count", [1, 2, 6, 20])
def test_apply_interval_to_all_keeps_source_and_independent_copies(channel_count):
    source = IntervalAnnotation("source", "int-artifact", channel_count - 1, 0, 5)
    existing = IntervalAnnotation("existing", "int-artifact", 0, 1, 3)
    initial = _state(channel_count=channel_count, annotations=(source, existing))
    ids = tuple(f"copy-{i}" for i in range(channel_count - 1))
    copied = _accepted(apply_annotation_command(initial, ApplyIntervalToAll("source", ids)))

    assert copied.annotations[:2] == (source, existing)
    assert copied.annotations[0] is source
    assert len(copied.annotations) == channel_count + 1
    assert [(a.channel_index, a.start_index, a.end_exclusive) for a in copied.annotations[2:]] == [
        (channel, 0, 5) for channel in range(channel_count - 1)
    ]
    if ids:
        changed = _accepted(apply_annotation_command(copied, UpdateInterval(ids[0], 2, 4)))
        assert changed.annotations[:2] == initial.annotations
        assert changed.annotations[3:] == copied.annotations[3:]
        assert (changed.annotations[2].start_index, changed.annotations[2].end_exclusive) == (2, 4)
    assert initial.annotations == (source, existing)


@pytest.mark.parametrize("target,ids,code", [
    ("", ("a", "b"), AnnotationErrorCode.EMPTY_ANNOTATION_ID),
    ("missing", ("a", "b"), AnnotationErrorCode.ANNOTATION_NOT_FOUND),
    ("point", ("a", "b"), AnnotationErrorCode.ANNOTATION_KIND_MISMATCH),
    ("source", ("a", "source"), AnnotationErrorCode.DUPLICATE_ANNOTATION_ID),
    ("source", ("a", "a"), AnnotationErrorCode.DUPLICATE_ANNOTATION_ID),
    ("source", ("a", ""), AnnotationErrorCode.EMPTY_ANNOTATION_ID),
])
def test_apply_interval_to_all_rejects_entire_candidate(target, ids, code):
    initial = _state(channel_count=3, annotations=(
        IntervalAnnotation("source", "int-artifact", 1, 0, 5),
        FiducialAnnotation("point", "fid-peak", 0, 1),
    ))
    result = apply_annotation_command(initial, ApplyIntervalToAll(target, ids))
    assert isinstance(result, CommandRejected)
    assert result.code is code
    assert result.state is initial
    assert len(initial.annotations) == 2


@pytest.mark.parametrize("ids,error", [([], TypeError), ((1,), TypeError), ((), ValueError)])
def test_apply_interval_to_all_rejects_malformed_copy_ids(ids, error):
    initial = _state(channel_count=2, annotations=(IntervalAnnotation("source", "int-artifact", 0, 0, 5),))
    with pytest.raises(error):
        apply_annotation_command(initial, ApplyIntervalToAll("source", ids))


DEFINITIONS = (
    MarkerDefinition("fid-peak", MarkerKind.FIDUCIAL, "Pico", 1),
    MarkerDefinition("event", MarkerKind.POINT_EVENT, "Evento", 3),
    MarkerDefinition("int-artifact", MarkerKind.INTERVAL, "Artefacto", 2.5),
)


def _state(
    *,
    channel_count: int = 1,
    sample_count: int = 5,
    annotations=(),
) -> AnnotationState:
    return AnnotationState(
        channel_count=channel_count,
        sample_count=sample_count,
        definitions=DEFINITIONS,
        annotations=annotations,
    )


def _populated_state() -> AnnotationState:
    return _state(
        annotations=(
            FiducialAnnotation("fid-1", "fid-peak", 0, 0),
            IntervalAnnotation("int-1", "int-artifact", 0, 1, 3),
        )
    )


def _accepted(result) -> AnnotationState:
    assert isinstance(result, AnnotationState)
    return result


@pytest.mark.parametrize("channel_count", [1, 6, 20])
def test_create_commands_accept_edges_and_return_new_immutable_states(channel_count):
    initial = _state(channel_count=channel_count)

    with_first = _accepted(
        apply_annotation_command(
            initial, CreateFiducial("fid-first", "fid-peak", 0, 0)
        )
    )
    with_last = _accepted(
        apply_annotation_command(
            with_first,
            CreateFiducial("fid-last", "fid-peak", channel_count - 1, 4),
        )
    )
    with_one_sample = _accepted(
        apply_annotation_command(
            with_last,
            CreateInterval("int-one", "int-artifact", 0, 0, 1),
        )
    )
    complete = _accepted(
        apply_annotation_command(
            with_one_sample,
            CreateInterval(
                "int-last", "int-artifact", channel_count - 1, 4, 5
            ),
        )
    )

    assert initial.annotations == ()
    assert len(with_first.annotations) == 1
    assert len(with_last.annotations) == 2
    assert len(with_one_sample.annotations) == 3
    assert tuple(annotation.annotation_id for annotation in complete.annotations) == (
        "fid-first",
        "fid-last",
        "int-one",
        "int-last",
    )
    assert complete.annotations[-1].channel_index == channel_count - 1
    assert complete.annotations[-1].end_exclusive == complete.sample_count


def test_point_event_reuses_create_move_and_delete_point_commands():
    initial = AnnotationState(
        channel_count=1,
        sample_count=5,
        definitions=(
            MarkerDefinition(
                "event-stimulus",
                MarkerKind.POINT_EVENT,
                "Inicio de estímulo",
                3,
            ),
        ),
    )

    created = _accepted(
        apply_annotation_command(
            initial,
            CreateFiducial("event-1", "event-stimulus", 0, 1),
        )
    )
    moved = _accepted(
        apply_annotation_command(created, MoveFiducial("event-1", 4))
    )
    deleted = _accepted(
        apply_annotation_command(moved, DeleteAnnotation("event-1"))
    )

    assert isinstance(created.annotations[0], FiducialAnnotation)
    assert created.annotations[0].sample_index == 1
    assert moved.annotations[0].sample_index == 4
    assert deleted.annotations == ()


def test_multiple_and_overlapping_annotations_are_allowed():
    state = _state()
    for command in (
        CreateFiducial("fid-a", "fid-peak", 0, 2),
        CreateFiducial("fid-b", "fid-peak", 0, 2),
        CreateInterval("int-a", "int-artifact", 0, 1, 4),
        CreateInterval("int-b", "int-artifact", 0, 2, 5),
    ):
        state = _accepted(apply_annotation_command(state, command))

    assert len(state.annotations) == 4
    assert state.annotations[0].sample_index == state.annotations[1].sample_index
    assert state.annotations[2].end_exclusive > state.annotations[3].start_index


def test_move_fiducial_preserves_identity_type_channel_and_previous_state():
    previous = _populated_state()
    previous_fiducial = previous.annotations[0]

    current = _accepted(
        apply_annotation_command(previous, MoveFiducial("fid-1", sample_index=4))
    )
    moved = current.annotations[0]

    assert current is not previous
    assert previous.annotations[0] is previous_fiducial
    assert previous.annotations[0].sample_index == 0
    assert isinstance(moved, FiducialAnnotation)
    assert moved.annotation_id == previous_fiducial.annotation_id
    assert moved.type_id == previous_fiducial.type_id
    assert moved.channel_index == previous_fiducial.channel_index
    assert moved.sample_index == 4
    assert current.annotations[1] is previous.annotations[1]


def test_update_interval_preserves_identity_type_channel_and_previous_state():
    previous = _populated_state()
    previous_interval = previous.annotations[1]

    current = _accepted(
        apply_annotation_command(
            previous, UpdateInterval("int-1", start_index=3, end_exclusive=5)
        )
    )
    updated = current.annotations[1]

    assert current is not previous
    assert previous.annotations[1] is previous_interval
    previous_bounds = (
        previous.annotations[1].start_index,
        previous.annotations[1].end_exclusive,
    )
    assert previous_bounds == (1, 3)
    assert isinstance(updated, IntervalAnnotation)
    assert updated.annotation_id == previous_interval.annotation_id
    assert updated.type_id == previous_interval.type_id
    assert updated.channel_index == previous_interval.channel_index
    assert (updated.start_index, updated.end_exclusive) == (3, 5)
    assert current.annotations[0] is previous.annotations[0]


def test_delete_removes_only_the_requested_annotation_from_a_new_state():
    previous = _populated_state()

    current = _accepted(
        apply_annotation_command(previous, DeleteAnnotation("fid-1"))
    )

    assert current is not previous
    assert tuple(annotation.annotation_id for annotation in previous.annotations) == (
        "fid-1",
        "int-1",
    )
    assert current.annotations == (previous.annotations[1],)


@pytest.mark.parametrize(
    "command,code",
    [
        (
            CreateFiducial("", "fid-peak", 0, 0),
            AnnotationErrorCode.EMPTY_ANNOTATION_ID,
        ),
        (CreateFiducial("new", "", 0, 0), AnnotationErrorCode.EMPTY_TYPE_ID),
        (
            CreateFiducial("fid-1", "fid-peak", 0, 0),
            AnnotationErrorCode.DUPLICATE_ANNOTATION_ID,
        ),
        (
            CreateFiducial("new", "missing", 0, 0),
            AnnotationErrorCode.UNKNOWN_TYPE_ID,
        ),
        (
            CreateFiducial("new", "int-artifact", 0, 0),
            AnnotationErrorCode.GEOMETRY_MISMATCH,
        ),
        (
            CreateFiducial("new", "fid-peak", -1, 0),
            AnnotationErrorCode.CHANNEL_OUT_OF_RANGE,
        ),
        (
            CreateFiducial("new", "fid-peak", 1, 0),
            AnnotationErrorCode.CHANNEL_OUT_OF_RANGE,
        ),
        (
            CreateFiducial("new", "fid-peak", 0, -1),
            AnnotationErrorCode.SAMPLE_OUT_OF_RANGE,
        ),
        (
            CreateFiducial("new", "fid-peak", 0, 5),
            AnnotationErrorCode.SAMPLE_OUT_OF_RANGE,
        ),
        (
            CreateInterval("", "int-artifact", 0, 0, 1),
            AnnotationErrorCode.EMPTY_ANNOTATION_ID,
        ),
        (
            CreateInterval("new", "", 0, 0, 1),
            AnnotationErrorCode.EMPTY_TYPE_ID,
        ),
        (
            CreateInterval("new", "missing", 0, 0, 1),
            AnnotationErrorCode.UNKNOWN_TYPE_ID,
        ),
        (
            CreateInterval("new", "fid-peak", 0, 0, 1),
            AnnotationErrorCode.GEOMETRY_MISMATCH,
        ),
        (
            CreateInterval("new", "int-artifact", 1, 0, 1),
            AnnotationErrorCode.CHANNEL_OUT_OF_RANGE,
        ),
        (
            CreateInterval("new", "int-artifact", 0, 1, 1),
            AnnotationErrorCode.INVALID_INTERVAL,
        ),
        (
            CreateInterval("new", "int-artifact", 0, 3, 2),
            AnnotationErrorCode.INVALID_INTERVAL,
        ),
        (
            CreateInterval("new", "int-artifact", 0, -1, 1),
            AnnotationErrorCode.SAMPLE_OUT_OF_RANGE,
        ),
        (
            CreateInterval("new", "int-artifact", 0, 4, 6),
            AnnotationErrorCode.SAMPLE_OUT_OF_RANGE,
        ),
        (MoveFiducial("", 1), AnnotationErrorCode.EMPTY_ANNOTATION_ID),
        (MoveFiducial("missing", 1), AnnotationErrorCode.ANNOTATION_NOT_FOUND),
        (
            MoveFiducial("int-1", 1),
            AnnotationErrorCode.ANNOTATION_KIND_MISMATCH,
        ),
        (MoveFiducial("fid-1", 5), AnnotationErrorCode.SAMPLE_OUT_OF_RANGE),
        (UpdateInterval("", 0, 1), AnnotationErrorCode.EMPTY_ANNOTATION_ID),
        (
            UpdateInterval("missing", 0, 1),
            AnnotationErrorCode.ANNOTATION_NOT_FOUND,
        ),
        (
            UpdateInterval("fid-1", 0, 1),
            AnnotationErrorCode.ANNOTATION_KIND_MISMATCH,
        ),
        (UpdateInterval("int-1", 2, 2), AnnotationErrorCode.INVALID_INTERVAL),
        (UpdateInterval("int-1", -1, 2), AnnotationErrorCode.SAMPLE_OUT_OF_RANGE),
        (UpdateInterval("int-1", 4, 6), AnnotationErrorCode.SAMPLE_OUT_OF_RANGE),
        (DeleteAnnotation(""), AnnotationErrorCode.EMPTY_ANNOTATION_ID),
        (
            DeleteAnnotation("missing"),
            AnnotationErrorCode.ANNOTATION_NOT_FOUND,
        ),
    ],
)
def test_domain_rejections_are_typed_and_preserve_exact_previous_state(command, code):
    state = _populated_state()
    definitions_before = state.definitions
    annotations_before = state.annotations

    result = apply_annotation_command(state, command)

    assert isinstance(result, CommandRejected)
    assert result.code is code
    assert result.state is state
    assert state.definitions is definitions_before
    assert state.annotations is annotations_before


@pytest.mark.parametrize(
    "command",
    [
        CreateFiducial(1, "fid-peak", 0, 0),
        CreateFiducial("new", 1, 0, 0),
        CreateFiducial("new", "fid-peak", True, 0),
        CreateFiducial("new", "fid-peak", 0, 0.5),
        CreateInterval("new", "int-artifact", 0, True, 1),
        CreateInterval("new", "int-artifact", 0, 0, 1.5),
        MoveFiducial("fid-1", False),
        UpdateInterval("int-1", "0", 1),
        DeleteAnnotation(1),
    ],
)
def test_malformed_command_field_types_raise_type_error_without_mutation(command):
    state = _populated_state()
    annotations_before = state.annotations

    with pytest.raises(TypeError):
        apply_annotation_command(state, command)

    assert state.annotations is annotations_before


def test_unsupported_state_or_command_is_a_programming_type_error():
    state = _populated_state()

    with pytest.raises(TypeError):
        apply_annotation_command(object(), DeleteAnnotation("fid-1"))
    with pytest.raises(TypeError):
        apply_annotation_command(state, object())


def test_new_annotation_ids_are_required_explicit_command_arguments():
    with pytest.raises(TypeError):
        CreateFiducial(type_id="fid-peak", channel_index=0, sample_index=0)
    with pytest.raises(TypeError):
        CreateInterval(
            type_id="int-artifact", channel_index=0, start_index=0, end_exclusive=1
        )


def test_commands_and_rejections_are_immutable():
    state = _populated_state()
    command = MoveFiducial("missing", 1)
    rejection = apply_annotation_command(state, command)
    assert isinstance(rejection, CommandRejected)

    with pytest.raises(FrozenInstanceError):
        command.sample_index = 2
    with pytest.raises(FrozenInstanceError):
        rejection.message = "cambiado"
