"""Esquema YAML estricto de plantillas G04d."""

from pathlib import Path

import pytest

from anotasig.adapters import YamlMarkerDefinitionTemplateStorage
from anotasig.adapters import yaml_marker_definition_templates
from anotasig.domain import MarkerDefinition, MarkerKind
from anotasig.ports import (
    MarkerDefinitionTemplate,
    MarkerDefinitionTemplateStorageError,
    MarkerDefinitionTemplateStorageErrorKind,
)


def _definitions():
    return (
        MarkerDefinition('t-"uno"', MarkerKind.FIDUCIAL, "Pico Ω\nexacto", 7),
        MarkerDefinition("intervalo\\dos", MarkerKind.INTERVAL, "Reposo", -2.5),
    )


def _load_text(tmp_path: Path, text: str):
    path = tmp_path / "template.yaml"
    path.write_text(text, encoding="utf-8")
    return YamlMarkerDefinitionTemplateStorage().load(str(path))


def _assert_error(result, kind):
    assert isinstance(result, MarkerDefinitionTemplateStorageError)
    assert result.kind is kind
    assert result.path and result.operation and result.message


def test_round_trip_is_stable_and_contains_only_version_and_definitions(tmp_path):
    path = tmp_path / "catalog.yaml"
    second = tmp_path / "catalog-copy.yaml"
    template = MarkerDefinitionTemplate(_definitions())
    storage = YamlMarkerDefinitionTemplateStorage()

    assert storage.save(str(path), template) is None
    text = path.read_text(encoding="utf-8")
    assert text.startswith("template_version: 1\ndefinitions:\n")
    assert set(
        line.split(":", 1)[0]
        for line in text.splitlines()
        if line and not line.startswith(" ")
    ) == {"template_version", "definitions"}
    assert "annotations" not in text
    assert "study_sha256" not in text
    assert "sampling_rate" not in text
    assert "n_channels" not in text and "n_samples" not in text
    assert 'type_id: "t-\\\"uno\\\""' in text
    assert "Pico Ω\\nexacto" in text

    loaded = storage.load(str(path))
    assert loaded == template
    assert storage.save(str(second), loaded) is None
    assert second.read_bytes() == path.read_bytes()


def test_empty_template_round_trip(tmp_path):
    path = tmp_path / "empty.yaml"
    storage = YamlMarkerDefinitionTemplateStorage()
    template = MarkerDefinitionTemplate(())
    assert storage.save(str(path), template) is None
    assert path.read_text(encoding="utf-8") == (
        "template_version: 1\ndefinitions: []\n"
    )
    assert storage.load(str(path)) == template


def test_point_event_definition_round_trip_preserves_semantic_kind(tmp_path):
    path = tmp_path / "point-event-template.yaml"
    definition = MarkerDefinition(
        "event-stimulus",
        MarkerKind.POINT_EVENT,
        "Inicio de estímulo",
        3,
    )
    template = MarkerDefinitionTemplate((definition,))
    storage = YamlMarkerDefinitionTemplateStorage()

    assert storage.save(str(path), template) is None
    assert 'kind: "point_event"' in path.read_text(encoding="utf-8")
    assert storage.load(str(path)) == template


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("template_version: 1\ndefinitions: [bad]\n", MarkerDefinitionTemplateStorageErrorKind.INVALID_YAML),
        ("template_version: 2\ndefinitions: []\n", MarkerDefinitionTemplateStorageErrorKind.INVALID_SCHEMA),
        ("template_version: 1\ndefinitions: []\nannotations: []\n", MarkerDefinitionTemplateStorageErrorKind.INVALID_SCHEMA),
        ("template_version: 1\ndefinitions: []\nstudy_sha256: \"x\"\n", MarkerDefinitionTemplateStorageErrorKind.INVALID_SCHEMA),
        ("schema_version: 1\ndefinitions: []\n", MarkerDefinitionTemplateStorageErrorKind.INVALID_SCHEMA),
        ("template_version: 1.0\ndefinitions: []\n", MarkerDefinitionTemplateStorageErrorKind.INVALID_SCHEMA),
        ("template_version: 1\ndefinitions:\n  - type_id: \"a\"\n    kind: \"unknown\"\n    label: \"A\"\n    numeric_value: 1\n", MarkerDefinitionTemplateStorageErrorKind.INVALID_SCHEMA),
    ],
)
def test_rejects_non_template_yaml_extra_marks_and_invalid_schema(
    tmp_path, text, kind
):
    _assert_error(_load_text(tmp_path, text), kind)


def test_missing_and_invalid_utf8_are_typed(tmp_path):
    storage = YamlMarkerDefinitionTemplateStorage()
    _assert_error(
        storage.load(str(tmp_path / "missing.yaml")),
        MarkerDefinitionTemplateStorageErrorKind.NOT_FOUND,
    )
    path = tmp_path / "bad.yaml"
    path.write_bytes(b"\xff")
    _assert_error(
        storage.load(str(path)),
        MarkerDefinitionTemplateStorageErrorKind.INVALID_YAML,
    )


@pytest.mark.parametrize("failure", ["temporary", "sync", "replace"])
def test_write_failure_never_replaces_existing_template(
    tmp_path, monkeypatch, failure
):
    path = tmp_path / "catalog.yaml"
    original = b"original\n"
    path.write_bytes(original)

    def fail(*args, **kwargs):
        raise OSError("fallo inyectado")

    if failure == "temporary":
        monkeypatch.setattr(yaml_marker_definition_templates.tempfile, "mkstemp", fail)
    elif failure == "sync":
        monkeypatch.setattr(yaml_marker_definition_templates.os, "fsync", fail)
    else:
        monkeypatch.setattr(yaml_marker_definition_templates.os, "replace", fail)

    result = YamlMarkerDefinitionTemplateStorage().save(
        str(path), MarkerDefinitionTemplate(_definitions())
    )
    _assert_error(result, MarkerDefinitionTemplateStorageErrorKind.WRITE_FAILED)
    assert path.read_bytes() == original
    assert sorted(item.name for item in tmp_path.iterdir()) == ["catalog.yaml"]
