"""Invariantes de modelos de anotación inmutables, sin GUI ni E/S."""

from dataclasses import FrozenInstanceError

import pytest

from anotasig.domain import (
    AnnotationErrorCode,
    AnnotationState,
    AnnotationValidationError,
    Channel,
    FiducialAnnotation,
    IntervalAnnotation,
    MarkerDefinition,
    MarkerKind,
    Study,
)


def _definition(
    type_id: str, kind: MarkerKind, label: str, numeric_value: int | float
) -> MarkerDefinition:
    return MarkerDefinition(type_id, kind, label, numeric_value)


def _definitions() -> tuple[MarkerDefinition, MarkerDefinition]:
    return (
        _definition("fid-peak", MarkerKind.FIDUCIAL, "Pico", 1),
        _definition("int-artifact", MarkerKind.INTERVAL, "Artefacto", 2.5),
    )


def _study(channel_count: int, sample_count: int = 5) -> Study[int]:
    return Study(
        source_file="synthetic.signals",
        source_format="synthetic",
        file_sha256="a" * 64,
        channels=[
            Channel(range(sample_count), fs_hz=1000)
            for _ in range(channel_count)
        ],
    )


def _assert_validation_error(code: AnnotationErrorCode, factory) -> None:
    with pytest.raises(AnnotationValidationError) as caught:
        factory()
    assert caught.value.code is code


@pytest.mark.parametrize("channel_count", [1, 6, 20])
def test_state_for_study_accepts_canonical_edges_and_copies_inputs(channel_count):
    definitions = list(_definitions())
    annotations = [
        FiducialAnnotation("fid-first", "fid-peak", 0, 0),
        FiducialAnnotation("fid-last", "fid-peak", channel_count - 1, 4),
        IntervalAnnotation("int-one", "int-artifact", 0, 0, 1),
        IntervalAnnotation(
            "int-last", "int-artifact", channel_count - 1, 4, 5
        ),
        IntervalAnnotation("int-all", "int-artifact", 0, 0, 5),
    ]

    state = AnnotationState.for_study(
        _study(channel_count), definitions=definitions, annotations=annotations
    )
    definitions.clear()
    annotations.clear()

    assert state.channel_count == channel_count
    assert state.sample_count == 5
    assert tuple(definition.type_id for definition in state.definitions) == (
        "fid-peak",
        "int-artifact",
    )
    assert tuple(annotation.annotation_id for annotation in state.annotations) == (
        "fid-first",
        "fid-last",
        "int-one",
        "int-last",
        "int-all",
    )
    assert state.annotations[1].channel_index == channel_count - 1
    assert state.annotations[1].sample_index == 4
    assert state.annotations[3].end_exclusive == state.sample_count
    assert state.annotations[4].end_exclusive == state.sample_count


def test_numeric_values_preserve_finite_integer_and_fractional_inputs():
    huge_integer = 10**400
    integer_definition = _definition(
        "integer", MarkerKind.FIDUCIAL, "Entero", huge_integer
    )
    fractional_definition = _definition(
        "fraction", MarkerKind.INTERVAL, "Fracción", 3.5
    )

    assert integer_definition.numeric_value is huge_integer
    assert fractional_definition.numeric_value == 3.5


def test_point_event_definition_reuses_valid_point_annotation_geometry():
    definition = _definition(
        "event-stimulus",
        MarkerKind.POINT_EVENT,
        "Inicio de estímulo",
        3,
    )
    annotation = FiducialAnnotation("event-1", definition.type_id, 0, 4)

    state = AnnotationState(
        channel_count=1,
        sample_count=5,
        definitions=(definition,),
        annotations=(annotation,),
    )

    assert state.definitions == (definition,)
    assert state.annotations == (annotation,)
    assert state.definitions[0].kind is MarkerKind.POINT_EVENT


def test_label_uniqueness_is_exact_and_does_not_normalize_text():
    state = AnnotationState(
        channel_count=1,
        sample_count=1,
        definitions=[
            _definition("upper", MarkerKind.FIDUCIAL, "Pico", 1),
            _definition("lower", MarkerKind.FIDUCIAL, "pico", 2),
        ],
    )

    assert tuple(definition.label for definition in state.definitions) == (
        "Pico",
        "pico",
    )


def test_models_state_and_containers_are_immutable():
    definition = _definitions()[0]
    fiducial = FiducialAnnotation("fid", "fid-peak", 0, 0)
    interval = IntervalAnnotation("int", "int-artifact", 0, 0, 1)
    state = AnnotationState(
        channel_count=1,
        sample_count=2,
        definitions=_definitions(),
        annotations=(fiducial, interval),
    )

    for instance, attribute, value in (
        (definition, "label", "Otro"),
        (fiducial, "sample_index", 1),
        (interval, "end_exclusive", 2),
        (state, "sample_count", 3),
    ):
        with pytest.raises(FrozenInstanceError):
            setattr(instance, attribute, value)
    with pytest.raises(TypeError):
        state.definitions[0] = definition
    with pytest.raises(TypeError):
        state.annotations[0] = fiducial


@pytest.mark.parametrize(
    "factory",
    [
        lambda: MarkerDefinition(1, MarkerKind.FIDUCIAL, "Pico", 1),
        lambda: MarkerDefinition("fid", "fiducial", "Pico", 1),
        lambda: MarkerDefinition("fid", MarkerKind.FIDUCIAL, 1, 1),
        lambda: MarkerDefinition("fid", MarkerKind.FIDUCIAL, "Pico", True),
        lambda: MarkerDefinition("fid", MarkerKind.FIDUCIAL, "Pico", "1"),
        lambda: FiducialAnnotation(1, "fid", 0, 0),
        lambda: FiducialAnnotation("a", 1, 0, 0),
        lambda: FiducialAnnotation("a", "fid", True, 0),
        lambda: FiducialAnnotation("a", "fid", 0, 0.5),
        lambda: IntervalAnnotation("a", "int", 0, True, 1),
        lambda: IntervalAnnotation("a", "int", 0, 0, 1.5),
        lambda: AnnotationState(channel_count=True, sample_count=1),
        lambda: AnnotationState(channel_count=1, sample_count=1.0),
        lambda: AnnotationState(
            channel_count=1, sample_count=1, definitions=[object()]
        ),
        lambda: AnnotationState(
            channel_count=1, sample_count=1, annotations=[object()]
        ),
        lambda: AnnotationState.for_study(object()),
    ],
)
def test_programming_type_errors_are_type_errors(factory):
    with pytest.raises(TypeError):
        factory()


@pytest.mark.parametrize(
    "code,factory",
    [
        (
            AnnotationErrorCode.EMPTY_TYPE_ID,
            lambda: MarkerDefinition("", MarkerKind.FIDUCIAL, "Pico", 1),
        ),
        (
            AnnotationErrorCode.EMPTY_LABEL,
            lambda: MarkerDefinition("fid", MarkerKind.FIDUCIAL, "", 1),
        ),
        *[
            (
                AnnotationErrorCode.NON_FINITE_NUMERIC_VALUE,
                lambda value=value: MarkerDefinition(
                    "fid", MarkerKind.FIDUCIAL, "Pico", value
                ),
            )
            for value in (float("nan"), float("inf"), -float("inf"))
        ],
        (
            AnnotationErrorCode.EMPTY_ANNOTATION_ID,
            lambda: FiducialAnnotation("", "fid", 0, 0),
        ),
        (
            AnnotationErrorCode.EMPTY_TYPE_ID,
            lambda: FiducialAnnotation("a", "", 0, 0),
        ),
        (
            AnnotationErrorCode.CHANNEL_OUT_OF_RANGE,
            lambda: FiducialAnnotation("a", "fid", -1, 0),
        ),
        (
            AnnotationErrorCode.SAMPLE_OUT_OF_RANGE,
            lambda: FiducialAnnotation("a", "fid", 0, -1),
        ),
        (
            AnnotationErrorCode.SAMPLE_OUT_OF_RANGE,
            lambda: IntervalAnnotation("a", "int", 0, -1, 1),
        ),
        (
            AnnotationErrorCode.INVALID_INTERVAL,
            lambda: IntervalAnnotation("a", "int", 0, 1, 1),
        ),
        (
            AnnotationErrorCode.INVALID_INTERVAL,
            lambda: IntervalAnnotation("a", "int", 0, 2, 1),
        ),
        (
            AnnotationErrorCode.INVALID_STUDY_LIMITS,
            lambda: AnnotationState(channel_count=0, sample_count=1),
        ),
        (
            AnnotationErrorCode.INVALID_STUDY_LIMITS,
            lambda: AnnotationState(channel_count=21, sample_count=1),
        ),
        (
            AnnotationErrorCode.INVALID_STUDY_LIMITS,
            lambda: AnnotationState(channel_count=1, sample_count=0),
        ),
    ],
)
def test_well_typed_invalid_models_report_domain_codes(code, factory):
    _assert_validation_error(code, factory)


@pytest.mark.parametrize(
    "code,definitions,annotations",
    [
        (
            AnnotationErrorCode.DUPLICATE_TYPE_ID,
            (
                _definition("same", MarkerKind.FIDUCIAL, "Uno", 1),
                _definition("same", MarkerKind.INTERVAL, "Dos", 2),
            ),
            (),
        ),
        (
            AnnotationErrorCode.DUPLICATE_LABEL,
            (
                _definition("one", MarkerKind.FIDUCIAL, "Misma", 1),
                _definition("two", MarkerKind.INTERVAL, "Misma", 2),
            ),
            (),
        ),
        (
            AnnotationErrorCode.DUPLICATE_ANNOTATION_ID,
            _definitions(),
            (
                FiducialAnnotation("same", "fid-peak", 0, 0),
                IntervalAnnotation("same", "int-artifact", 0, 0, 1),
            ),
        ),
        (
            AnnotationErrorCode.UNKNOWN_TYPE_ID,
            _definitions(),
            (FiducialAnnotation("a", "missing", 0, 0),),
        ),
        (
            AnnotationErrorCode.CHANNEL_OUT_OF_RANGE,
            _definitions(),
            (FiducialAnnotation("a", "fid-peak", 1, 0),),
        ),
        (
            AnnotationErrorCode.SAMPLE_OUT_OF_RANGE,
            _definitions(),
            (FiducialAnnotation("a", "fid-peak", 0, 5),),
        ),
        (
            AnnotationErrorCode.SAMPLE_OUT_OF_RANGE,
            _definitions(),
            (IntervalAnnotation("a", "int-artifact", 0, 4, 6),),
        ),
        (
            AnnotationErrorCode.GEOMETRY_MISMATCH,
            _definitions(),
            (FiducialAnnotation("a", "int-artifact", 0, 0),),
        ),
        (
            AnnotationErrorCode.GEOMETRY_MISMATCH,
            _definitions(),
            (IntervalAnnotation("a", "fid-peak", 0, 0, 1),),
        ),
    ],
)
def test_state_rejects_broken_uniqueness_references_bounds_and_geometry(
    code, definitions, annotations
):
    _assert_validation_error(
        code,
        lambda: AnnotationState(
            channel_count=1,
            sample_count=5,
            definitions=definitions,
            annotations=annotations,
        ),
    )
