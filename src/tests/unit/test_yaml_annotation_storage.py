"""Esquema YAML v2 compacto, rechazo de otras versiones y E/S atómica."""

from pathlib import Path

import pytest

from anotasig.adapters import YamlAnnotationStorage
from anotasig.adapters import yaml_annotation_storage
from anotasig.domain import (
    AnnotationState,
    FiducialAnnotation,
    IntervalAnnotation,
    MarkerDefinition,
    MarkerKind,
)
from anotasig.ports import (
    AnnotationDocument,
    AnnotationStorageError,
    AnnotationStorageErrorKind,
)


SHA256 = "0123456789abcdef" * 4
UNICODE_JSON_LINE_SEPARATOR_CASES = (
    pytest.param("\u0085", r"\u0085", id="U+0085-NEXT-LINE"),
    pytest.param("\u2028", r"\u2028", id="U+2028-LINE-SEPARATOR"),
    pytest.param("\u2029", r"\u2029", id="U+2029-PARAGRAPH-SEPARATOR"),
)


def _populated_document(previous=None) -> AnnotationDocument:
    definitions = (
        MarkerDefinition(
            'fid-"peak"', MarkerKind.FIDUCIAL, "Pico ñ\nsegunda línea", 7
        ),
        MarkerDefinition(
            "int-\\artefact", MarkerKind.INTERVAL, "Artefacto México", 2.5
        ),
    )
    state = AnnotationState(
        channel_count=2,
        sample_count=10,
        definitions=definitions,
        annotations=(
            FiducialAnnotation('fid-"1"', 'fid-"peak"', 0, 9),
            FiducialAnnotation('fid-"2"', 'fid-"peak"', 0, 4),
            IntervalAnnotation("intervalo-ñ", "int-\\artefact", 1, 3, 10),
        ),
    )
    return AnnotationDocument(SHA256, 1000.0, state, previous)


def _empty_yaml(**replacements) -> str:
    values = {
        "schema_version": "2",
        "study_sha256": f'"{SHA256}"',
        "sampling_rate": "1000",
        "n_channels": "1",
        "n_samples": "2",
        "visible_channel_indices": "\n  - 0",
        "definitions": "[]",
        "annotations": "[]",
    }
    values.update(replacements)
    return (
        f"schema_version: {values['schema_version']}\n"
        f"study_sha256: {values['study_sha256']}\n"
        f"sampling_rate: {values['sampling_rate']}\n"
        f"n_channels: {values['n_channels']}\n"
        f"n_samples: {values['n_samples']}\n"
        f"visible_channel_indices:{values['visible_channel_indices']}\n"
        f"definitions: {values['definitions']}\n"
        f"annotations: {values['annotations']}\n"
    )


def _load_text(tmp_path: Path, text: str):
    path = tmp_path / "candidate.yaml"
    path.write_text(text, encoding="utf-8")
    return YamlAnnotationStorage().load(str(path))


def _assert_error(result, kind):
    assert isinstance(result, AnnotationStorageError), result
    assert result.kind is kind
    assert result.path
    assert result.operation
    assert result.message


def _annotation_semantics(document: AnnotationDocument) -> tuple[tuple, ...]:
    result = []
    for annotation in document.state.annotations:
        if isinstance(annotation, FiducialAnnotation):
            geometry = ("fiducial", annotation.sample_index)
        else:
            geometry = (
                "interval",
                annotation.start_index,
                annotation.end_exclusive,
            )
        result.append((annotation.type_id, annotation.channel_index, *geometry))
    return tuple(result)


def _assert_same_semantics(
    actual: AnnotationDocument, expected: AnnotationDocument
) -> None:
    assert actual.study_sha256 == expected.study_sha256
    assert actual.sampling_rate == expected.sampling_rate
    assert actual.previous_sampling_rate == expected.previous_sampling_rate
    assert actual.schema_version == expected.schema_version == 2
    assert actual.visible_channel_indices == expected.visible_channel_indices
    assert actual.state.definitions == expected.state.definitions
    assert _annotation_semantics(actual) == _annotation_semantics(expected)
    ids = tuple(
        annotation.annotation_id for annotation in actual.state.annotations
    )
    assert all(identifier.startswith("a-v2-") for identifier in ids)
    assert len(ids) == len(set(ids))


def test_empty_document_round_trip_has_exact_block_schema_and_stable_order(tmp_path):
    path = tmp_path / "empty.yaml"
    state = AnnotationState(channel_count=1, sample_count=2)
    document = AnnotationDocument(SHA256, 1000, state)
    storage = YamlAnnotationStorage()

    assert storage.save(str(path), document) is None
    expected = _empty_yaml()
    assert path.read_text(encoding="utf-8") == expected
    assert storage.load(str(path)) == document


def test_selected_visible_channels_round_trip_and_missing_field_is_invalid(tmp_path):
    path = tmp_path / "selected.yaml"
    document = AnnotationDocument(
        SHA256,
        1000,
        AnnotationState(channel_count=3, sample_count=2),
        visible_channel_indices=(0, 2),
    )
    storage = YamlAnnotationStorage()

    assert storage.save(str(path), document) is None
    text = path.read_text(encoding="utf-8")
    assert "visible_channel_indices:\n  - 0\n  - 2\n" in text
    assert storage.load(str(path)) == document

    missing = text.replace("visible_channel_indices:\n  - 0\n  - 2\n", "")
    result = _load_text(tmp_path, missing)
    _assert_error(result, AnnotationStorageErrorKind.INVALID_SCHEMA)
    assert "visible_channel_indices" in result.message


def test_point_event_round_trip_uses_sample_indexes_without_new_schema(tmp_path):
    path = tmp_path / "point-event.yaml"
    definition = MarkerDefinition(
        "event-stimulus",
        MarkerKind.POINT_EVENT,
        "Inicio de estímulo",
        3,
    )
    document = AnnotationDocument(
        SHA256,
        1000,
        AnnotationState(
            channel_count=1,
            sample_count=5,
            definitions=(definition,),
            annotations=(
                FiducialAnnotation("event-1", definition.type_id, 0, 4),
            ),
        ),
    )
    storage = YamlAnnotationStorage()

    assert storage.save(str(path), document) is None
    text = path.read_text(encoding="utf-8")
    assert 'kind: "point_event"' in text
    assert "sample_indexes:\n      - 4" in text
    assert "sample_ranges" not in text
    loaded = storage.load(str(path))

    assert isinstance(loaded, AnnotationDocument)
    assert loaded.schema_version == 2
    assert loaded.state.definitions == (definition,)
    assert len(loaded.state.annotations) == 1
    assert isinstance(loaded.state.annotations[0], FiducialAnnotation)
    assert loaded.state.annotations[0].sample_index == 4


def test_create_is_exclusive_and_never_replaces_existing_document(tmp_path):
    path = tmp_path / "exclusive.yaml"
    storage = YamlAnnotationStorage()
    first = AnnotationDocument(
        SHA256,
        1000,
        AnnotationState(channel_count=1, sample_count=2),
    )
    second = _populated_document()

    assert storage.create(str(path), first) is None
    original = path.read_bytes()
    result = storage.create(str(path), second)

    _assert_error(result, AnnotationStorageErrorKind.ALREADY_EXISTS)
    assert result.operation == "create_yaml_exclusively"
    assert path.read_bytes() == original
    assert storage.load(str(path)) == first


def test_populated_round_trip_groups_geometry_and_preserves_unicode_and_numbers(tmp_path):
    first_path = tmp_path / "first.yaml"
    second_path = tmp_path / "second.yaml"
    document = _populated_document()
    storage = YamlAnnotationStorage()

    assert storage.save(str(first_path), document) is None
    text = first_path.read_text(encoding="utf-8")
    assert "Pico ñ\\nsegunda línea" in text
    assert 'type_id: "fid-\\\"peak\\\""' in text
    assert 'type_id: "int-\\\\artefact"' in text
    assert "numeric_value: 7\n" in text
    assert "numeric_value: 2.5\n" in text
    assert "annotation_id" not in text
    assert "geometry" not in text
    assert "sample_index:" not in text
    assert text.count("sample_indexes:") == 1
    assert "      - 9\n      - 4\n" in text
    assert "sample_ranges:\n      - start_index: 3\n        end_exclusive: 10" in text

    loaded = storage.load(str(first_path))
    assert isinstance(loaded, AnnotationDocument)
    _assert_same_semantics(loaded, document)
    assert storage.save(str(second_path), loaded) is None
    assert second_path.read_bytes() == first_path.read_bytes()
    assert storage.load(str(second_path)) == loaded


def test_v2_preserves_duplicate_samples_with_unique_deterministic_internal_ids(
    tmp_path,
):
    text = _semantic_yaml(
        FIDUCIAL_DEFINITION,
        "\n  - type_id: \"fid\"\n"
        "    channel_index: 0\n"
        "    sample_indexes:\n"
        "      - 1\n"
        "      - 1",
    ).replace("n_samples: 2", "n_samples: 3")

    first = _load_text(tmp_path, text)
    second = _load_text(tmp_path, text)

    assert isinstance(first, AnnotationDocument)
    assert second == first
    assert tuple(
        annotation.sample_index for annotation in first.state.annotations
    ) == (1, 1)
    ids = tuple(
        annotation.annotation_id for annotation in first.state.annotations
    )
    assert len(ids) == len(set(ids)) == 2


@pytest.fixture
def grouped_v2_path(tmp_path):
    # Entrada contractual independiente del escritor y de los YAML humanos.
    text = f'''schema_version: 2
study_sha256: "{SHA256}"
sampling_rate: 256
n_channels: 6
n_samples: 8000
visible_channel_indices:
  - 0
  - 1
  - 2
  - 3
  - 4
  - 5
definitions:
  - type_id: "interval"
    kind: "interval"
    label: "Artefacto"
    numeric_value: 1
  - type_id: "fid"
    kind: "fiducial"
    label: "Pico"
    numeric_value: 2
  - type_id: "event"
    kind: "point_event"
    label: "Estímulo"
    numeric_value: 3
annotations:
  - type_id: "interval"
    channel_index: 0
    sample_ranges:
      - start_index: 1259
        end_exclusive: 3788
  - type_id: "interval"
    channel_index: 1
    sample_ranges:
      - start_index: 4884
        end_exclusive: 7041
      - start_index: 1259
        end_exclusive: 3788
  - type_id: "interval"
    channel_index: 2
    sample_ranges:
      - start_index: 1259
        end_exclusive: 3788
      - start_index: 5406
        end_exclusive: 6498
  - type_id: "interval"
    channel_index: 3
    sample_ranges:
      - start_index: 1259
        end_exclusive: 3788
  - type_id: "interval"
    channel_index: 4
    sample_ranges:
      - start_index: 1259
        end_exclusive: 3788
  - type_id: "interval"
    channel_index: 5
    sample_ranges:
      - start_index: 1259
        end_exclusive: 3788
  - type_id: "fid"
    channel_index: 0
    sample_indexes:
      - 10
      - 10
      - 100
      - 7999
  - type_id: "event"
    channel_index: 5
    sample_indexes:
      - 0
      - 250
      - 250
      - 7999
'''
    path = tmp_path / "grouped.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_v2_groups_load_all_channels_points_duplicates_and_intervals(grouped_v2_path):
    loaded = YamlAnnotationStorage().load(str(grouped_v2_path))

    assert isinstance(loaded, AnnotationDocument)
    assert loaded.schema_version == 2
    assert (loaded.state.channel_count, loaded.state.sample_count) == (6, 8000)
    assert tuple(d.kind for d in loaded.state.definitions) == (
        MarkerKind.INTERVAL, MarkerKind.FIDUCIAL, MarkerKind.POINT_EVENT,
    )
    fiducials = tuple(
        a for a in loaded.state.annotations if isinstance(a, FiducialAnnotation)
    )
    intervals = tuple(
        a for a in loaded.state.annotations if isinstance(a, IntervalAnnotation)
    )
    assert tuple((a.type_id, a.channel_index, a.sample_index) for a in fiducials) == (
        ("fid", 0, 10), ("fid", 0, 10), ("fid", 0, 100), ("fid", 0, 7999),
        ("event", 5, 0), ("event", 5, 250), ("event", 5, 250), ("event", 5, 7999),
    )
    assert tuple((a.channel_index, a.start_index, a.end_exclusive) for a in intervals) == (
        (0, 1259, 3788), (1, 4884, 7041), (1, 1259, 3788),
        (2, 1259, 3788), (2, 5406, 6498), (3, 1259, 3788),
        (4, 1259, 3788), (5, 1259, 3788),
    )
    assert len({a.annotation_id for a in loaded.state.annotations}) == 16


def test_canonical_previous_rate_comment_survives_later_saves(tmp_path):
    first_path = tmp_path / "corrected.yaml"
    second_path = tmp_path / "later.yaml"
    document = _populated_document(previous=256)
    storage = YamlAnnotationStorage()

    assert storage.save(str(first_path), document) is None
    text = first_path.read_text(encoding="utf-8")
    assert "sampling_rate: 1000.0\n# previous_sampling_rate: 256\n" in text
    loaded = storage.load(str(first_path))
    assert isinstance(loaded, AnnotationDocument)
    _assert_same_semantics(loaded, document)
    assert storage.save(str(second_path), loaded) is None
    assert "# previous_sampling_rate: 256" in second_path.read_text(encoding="utf-8")


def test_other_full_line_comments_are_ignored_not_promised_preserved(tmp_path):
    text = _empty_yaml().replace(
        "sampling_rate: 1000\n",
        "sampling_rate: 1000\n# nota de usuario\n",
    ).replace("definitions: []\n", "# otra nota\ndefinitions: []\n")
    result = _load_text(tmp_path, text)
    assert isinstance(result, AnnotationDocument)
    assert result.previous_sampling_rate is None


@pytest.mark.parametrize(
    "text",
    [
        _empty_yaml(study_sha256=SHA256),
        "%YAML 1.2\n" + _empty_yaml(),
        "---\n" + _empty_yaml(),
        _empty_yaml(definitions="&defs []"),
        _empty_yaml(definitions="*defs"),
        _empty_yaml(definitions="!python/object []"),
        _empty_yaml(definitions="[{}]"),
        _empty_yaml(sampling_rate="true"),
        _empty_yaml(sampling_rate="false"),
        _empty_yaml(sampling_rate="null"),
        _empty_yaml(sampling_rate=".nan"),
        _empty_yaml(sampling_rate=".inf"),
        _empty_yaml(sampling_rate="1e999"),
        _empty_yaml().replace("definitions: []", "\tdefinitions: []"),
        _empty_yaml().replace("sampling_rate: 1000", "sampling_rate: 1000 # inline"),
        _empty_yaml() + "study_sha256: \"duplicate\"\n",
        _empty_yaml().replace("definitions: []", "definitions:\n# sólo comentario"),
        _empty_yaml().replace(
            "definitions: []",
            "definitions:\n"
            "  - type_id: \"fid\"\n"
            "    kind: \"fiducial\"\n"
            "    label: \"\\ud800\"\n"
            "    numeric_value: 1",
        ),
    ],
)
def test_rejects_malformed_or_unsupported_yaml_subset(tmp_path, text):
    _assert_error(
        _load_text(tmp_path, text), AnnotationStorageErrorKind.INVALID_YAML
    )


@pytest.mark.parametrize(
    "text",
    [
        _empty_yaml(schema_version="3"),
        _empty_yaml(schema_version="1.0"),
        _empty_yaml(study_sha256='"short"'),
        _empty_yaml(sampling_rate='"1000"'),
        _empty_yaml(sampling_rate="0"),
        _empty_yaml(n_channels="0"),
        _empty_yaml(n_channels="21"),
        _empty_yaml(n_samples="0"),
        _empty_yaml(n_samples="2.0"),
        _empty_yaml().replace("n_samples: 2\n", ""),
        _empty_yaml() + "extra: 1\n",
        _empty_yaml().replace(
            "definitions: []",
            "definitions:\n"
            "  - type_id: \"fid\"\n"
            "    kind: \"fiducial\"\n"
            "    label: \"Pico\"\n"
            "    numeric_value: 1\n"
            "    extra: 1",
        ),
    ],
)
def test_rejects_unknown_missing_extra_or_wrong_schema_values(tmp_path, text):
    _assert_error(
        _load_text(tmp_path, text), AnnotationStorageErrorKind.INVALID_SCHEMA
    )


def _semantic_yaml(definitions: str, annotations: str = "[]") -> str:
    return _empty_yaml(definitions=definitions, annotations=annotations)


FIDUCIAL_DEFINITION = (
    "\n  - type_id: \"fid\"\n"
    "    kind: \"fiducial\"\n"
    "    label: \"Pico\"\n"
    "    numeric_value: 1"
)


@pytest.mark.parametrize(
    ("character", "escaped"), UNICODE_JSON_LINE_SEPARATOR_CASES
)
def test_unicode_line_separator_model_save_load_round_trip(
    tmp_path, character, escaped
):
    path = tmp_path / "unicode-model.yaml"
    document = _populated_document()
    state = AnnotationState(
        channel_count=document.n_channels,
        sample_count=document.n_samples,
        definitions=(
            MarkerDefinition(
                'fid-"peak"',
                MarkerKind.FIDUCIAL,
                f"antes{character}después",
                7,
            ),
            document.state.definitions[1],
        ),
        annotations=document.state.annotations,
    )
    expected = AnnotationDocument(SHA256, 1000.0, state)
    storage = YamlAnnotationStorage()

    assert storage.save(str(path), expected) is None
    serialized = path.read_text(encoding="utf-8")
    assert f"antes{character}después" in serialized
    assert f"antes{escaped}después" not in serialized
    loaded = storage.load(str(path))
    assert isinstance(loaded, AnnotationDocument)
    _assert_same_semantics(loaded, expected)


@pytest.mark.parametrize(
    ("character", "escaped"), UNICODE_JSON_LINE_SEPARATOR_CASES
)
def test_loads_literal_unicode_line_separator_inside_json_string(
    tmp_path, character, escaped
):
    text = _semantic_yaml(
        FIDUCIAL_DEFINITION.replace(
            'label: "Pico"', f'label: "antes{character}después"'
        )
    )
    assert f"antes{escaped}después" not in text

    loaded = _load_text(tmp_path, text)

    assert isinstance(loaded, AnnotationDocument)
    assert loaded.state.definitions[0].label == f"antes{character}después"


@pytest.mark.parametrize(
    ("character", "escaped"), UNICODE_JSON_LINE_SEPARATOR_CASES
)
def test_escaped_unicode_line_separator_load_save_reload_round_trip(
    tmp_path, character, escaped
):
    text = _semantic_yaml(
        FIDUCIAL_DEFINITION.replace(
            'label: "Pico"', f'label: "antes{escaped}después"'
        )
    )
    loaded = _load_text(tmp_path, text)
    saved_path = tmp_path / "unicode-resaved.yaml"
    storage = YamlAnnotationStorage()

    assert isinstance(loaded, AnnotationDocument)
    assert loaded.state.definitions[0].label == f"antes{character}después"
    assert storage.save(str(saved_path), loaded) is None
    assert storage.load(str(saved_path)) == loaded


@pytest.mark.parametrize(
    "line_ending",
    (
        pytest.param("\n", id="LF"),
        pytest.param("\r\n", id="CRLF"),
        pytest.param("\r", id="CR"),
    ),
)
def test_loads_supported_physical_line_endings(tmp_path, line_ending):
    text = _empty_yaml().replace("\n", line_ending)

    loaded = _load_text(tmp_path, text)

    assert isinstance(loaded, AnnotationDocument)
    assert loaded == AnnotationDocument(
        SHA256, 1000, AnnotationState(channel_count=1, sample_count=2)
    )


def test_v2_grouped_save_reload_preserves_all_geometries_without_repeated_identity(
    grouped_v2_path, tmp_path,
):
    storage = YamlAnnotationStorage()
    loaded = storage.load(str(grouped_v2_path))
    assert isinstance(loaded, AnnotationDocument)
    destination = tmp_path / "saved.yaml"
    assert storage.save(str(destination), loaded) is None
    text = destination.read_text(encoding="utf-8")
    assert text.count("sample_indexes:") == 2
    assert text.count("sample_ranges:") == 6
    assert "annotation_id" not in text
    assert "geometry" not in text
    assert "sample_index:" not in text
    reloaded = storage.load(str(destination))
    assert isinstance(reloaded, AnnotationDocument)
    _assert_same_semantics(reloaded, loaded)
    assert len(reloaded.state.definitions) == 3
    assert len(reloaded.state.annotations) == 16


@pytest.mark.parametrize(
    "line_ending",
    (
        pytest.param("\n", id="LF"),
        pytest.param("\r\n", id="CRLF"),
        pytest.param("\r", id="CR"),
    ),
)
def test_rejects_physical_line_ending_inside_json_string(tmp_path, line_ending):
    text = _semantic_yaml(
        FIDUCIAL_DEFINITION.replace(
            'label: "Pico"', f'label: "antes{line_ending}después"'
        )
    )

    _assert_error(
        _load_text(tmp_path, text), AnnotationStorageErrorKind.INVALID_YAML
    )


@pytest.mark.parametrize(
    "text",
    [
        _semantic_yaml(
            FIDUCIAL_DEFINITION
            + "\n  - type_id: \"fid\"\n"
            "    kind: \"interval\"\n"
            "    label: \"Otro\"\n"
            "    numeric_value: 2"
        ),
        _semantic_yaml(
            FIDUCIAL_DEFINITION
            + "\n  - type_id: \"other\"\n"
            "    kind: \"interval\"\n"
            "    label: \"Pico\"\n"
            "    numeric_value: 2"
        ),
        _semantic_yaml(
            FIDUCIAL_DEFINITION,
            "\n  - type_id: \"missing\"\n"
            "    channel_index: 0\n"
            "    sample_indexes:\n"
            "      - 0",
        ),
        _semantic_yaml(
            FIDUCIAL_DEFINITION,
            "\n  - type_id: \"fid\"\n"
            "    channel_index: 0\n"
            "    sample_ranges:\n"
            "      - start_index: 0\n"
            "        end_exclusive: 1",
        ),
        _semantic_yaml(
            FIDUCIAL_DEFINITION,
            "\n  - type_id: \"fid\"\n"
            "    channel_index: 1\n"
            "    sample_indexes:\n"
            "      - 0",
        ),
        _semantic_yaml(
            FIDUCIAL_DEFINITION,
            "\n  - type_id: \"fid\"\n"
            "    channel_index: 0\n"
            "    sample_indexes:\n"
            "      - 2",
        ),
        _semantic_yaml(
            FIDUCIAL_DEFINITION,
            "\n  - type_id: \"fid\"\n"
            "    channel_index: 0\n"
            "    sample_indexes:\n"
            "      - -1",
        ),
        _semantic_yaml(
            FIDUCIAL_DEFINITION,
            "\n  - type_id: \"fid\"\n"
            "    channel_index: 0\n"
            "    sample_indexes:\n"
            "      - 0\n"
            "  - type_id: \"fid\"\n"
            "    channel_index: 0\n"
            "    sample_indexes:\n"
            "      - 1",
        ),
    ],
)
def test_rejects_duplicates_references_geometry_and_bounds(tmp_path, text):
    _assert_error(
        _load_text(tmp_path, text), AnnotationStorageErrorKind.INVALID_SCHEMA
    )


def test_rejects_duplicate_item_key_as_yaml_error(tmp_path):
    text = _semantic_yaml(
        FIDUCIAL_DEFINITION.replace(
            '    label: "Pico"',
            '    label: "Pico"\n    label: "Duplicada"',
        )
    )
    _assert_error(_load_text(tmp_path, text), AnnotationStorageErrorKind.INVALID_YAML)


def test_rejects_v1_without_compatibility_or_migration(tmp_path):
    legacy_annotations = (
        "\n  - annotation_id: \"legacy-a\"\n"
        "    type_id: \"fid\"\n"
        "    channel_index: 0\n"
        "    geometry: \"fiducial\"\n"
        "    sample_index: 0\n"
        "  - annotation_id: \"legacy-b\"\n"
        "    type_id: \"fid\"\n"
        "    channel_index: 0\n"
        "    geometry: \"fiducial\"\n"
        "    sample_index: 1"
    )
    legacy = _empty_yaml(
        schema_version="1",
        definitions=FIDUCIAL_DEFINITION,
        annotations=legacy_annotations,
    )
    result = _load_text(tmp_path, legacy)

    _assert_error(result, AnnotationStorageErrorKind.INVALID_SCHEMA)
    assert "schema_version desconocida: 1" in result.message


def test_missing_invalid_utf8_and_directory_return_typed_read_errors(tmp_path):
    storage = YamlAnnotationStorage()
    missing = tmp_path / "missing.yaml"
    _assert_error(storage.load(str(missing)), AnnotationStorageErrorKind.NOT_FOUND)

    invalid = tmp_path / "invalid.yaml"
    invalid.write_bytes(b"\xff")
    _assert_error(storage.load(str(invalid)), AnnotationStorageErrorKind.INVALID_YAML)
    _assert_error(storage.load(str(tmp_path)), AnnotationStorageErrorKind.READ_FAILED)


@pytest.mark.parametrize("failure_point", ["fsync", "replace"])
def test_atomic_failure_preserves_original_and_cleans_temporary(
    tmp_path, monkeypatch, failure_point
):
    target = tmp_path / "active.yaml"
    original = b"original bytes\n"
    target.write_bytes(original)

    def fail(*args, **kwargs):
        raise OSError(f"injected {failure_point}")

    monkeypatch.setattr(yaml_annotation_storage.os, failure_point, fail)
    result = YamlAnnotationStorage().save(str(target), _populated_document())

    _assert_error(result, AnnotationStorageErrorKind.WRITE_FAILED)
    assert target.read_bytes() == original
    assert list(tmp_path.iterdir()) == [target]


def test_success_uses_sibling_temporary_fsync_and_replace(tmp_path, monkeypatch):
    target = tmp_path / "active.yaml"
    real_fsync = yaml_annotation_storage.os.fsync
    real_replace = yaml_annotation_storage.os.replace
    fsync_calls = []
    replace_calls = []

    def tracked_fsync(descriptor):
        fsync_calls.append(descriptor)
        return real_fsync(descriptor)

    def tracked_replace(source, destination):
        replace_calls.append((Path(source), Path(destination)))
        return real_replace(source, destination)

    monkeypatch.setattr(yaml_annotation_storage.os, "fsync", tracked_fsync)
    monkeypatch.setattr(yaml_annotation_storage.os, "replace", tracked_replace)
    assert YamlAnnotationStorage().save(str(target), _populated_document()) is None

    assert len(fsync_calls) == 1
    assert len(replace_calls) == 1
    temporary, destination = replace_calls[0]
    assert temporary.parent == target.parent
    assert destination == target
    assert not temporary.exists()
    assert isinstance(YamlAnnotationStorage().load(str(target)), AnnotationDocument)


def test_programming_type_errors_are_not_hidden(tmp_path):
    storage = YamlAnnotationStorage()
    with pytest.raises(TypeError):
        storage.load(Path("candidate.yaml"))
    with pytest.raises(ValueError):
        storage.load("")
    with pytest.raises(TypeError):
        storage.save(str(tmp_path / "candidate.yaml"), object())
