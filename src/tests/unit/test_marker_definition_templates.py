"""G04d: exportación e importación sin marcas, reemplazo ni fusión."""

from dataclasses import FrozenInstanceError
from hashlib import sha256

import pytest

from anotasig.application.annotation_application import AnnotationApplicationService
from anotasig.application.marker_definition_templates import (
    export_marker_definition_template,
    prepare_marker_definition_template_import,
)
from anotasig.domain import (
    AnnotationState,
    Channel,
    FiducialAnnotation,
    MarkerDefinition,
    MarkerKind,
    Study,
)
from anotasig.ports import (
    ActiveAnnotations,
    AnnotationDocument,
    AnnotationStorageError,
    AnnotationStorageErrorKind,
    MARKER_DEFINITION_TEMPLATE_VERSION,
    MarkerDefinitionTemplate,
    MarkerDefinitionTemplateImportErrorKind,
    MarkerDefinitionTemplateImportFailure,
    MarkerDefinitionTemplateStorageError,
    MarkerDefinitionTemplateStorageErrorKind,
)


class MemoryAnnotationStorage:
    def __init__(self) -> None:
        self.documents = {}
        self.load_calls = []
        self.save_calls = []
        self.create_calls = []
        self.create_error = None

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
        self.documents[path] = document
        return None

    def create(self, path, document):
        self.create_calls.append((path, document))
        if self.create_error is not None:
            return self.create_error
        if path in self.documents:
            return AnnotationStorageError(
                AnnotationStorageErrorKind.ALREADY_EXISTS,
                path,
                "create_yaml_exclusively",
                "exists",
            )
        self.documents[path] = document
        return None


class MemoryTemplateStorage:
    def __init__(self, loaded=None) -> None:
        self.loaded = loaded
        self.load_calls = []
        self.save_calls = []
        self.save_error = None

    def load(self, path):
        self.load_calls.append(path)
        return self.loaded

    def save(self, path, template):
        self.save_calls.append((path, template))
        return self.save_error


def _definitions():
    return (
        MarkerDefinition("t-a1b2c3d4e5f6", MarkerKind.FIDUCIAL, "Pico Ω", 1),
        MarkerDefinition("intervalo-largo", MarkerKind.INTERVAL, "Reposo", -2.5),
    )


def _study(tmp_path, stem="target", *, declared_sha=None):
    source = tmp_path / f"{stem}.csv"
    payload = b"1,2\n3,4\n"
    source.write_bytes(payload)
    return Study(
        source_file=str(source),
        source_format="csv",
        file_sha256=declared_sha or sha256(payload).hexdigest(),
        channels=(Channel((1.0, 3.0), 20), Channel((2.0, 4.0), 20)),
    )


def _active(tmp_path):
    study = _study(tmp_path, "active")
    state = AnnotationState.for_study(
        study,
        definitions=_definitions(),
        annotations=(FiducialAnnotation("mark-1", _definitions()[0].type_id, 0, 1),),
    )
    return ActiveAnnotations(
        str(tmp_path / "active.yaml"),
        AnnotationDocument(study.file_sha256, study.fs_hz, state),
    )


def test_template_is_immutable_versioned_and_reuses_catalog_invariants():
    template = MarkerDefinitionTemplate(_definitions())
    assert template.template_version == MARKER_DEFINITION_TEMPLATE_VERSION == 1
    with pytest.raises(FrozenInstanceError):
        template.definitions = ()
    with pytest.raises(TypeError, match="tupla"):
        MarkerDefinitionTemplate(list(_definitions()))
    with pytest.raises(ValueError, match="desconocida"):
        MarkerDefinitionTemplate((), template_version=2)
    duplicate = (_definitions()[0], _definitions()[0])
    with pytest.raises(ValueError, match="duplicado"):
        MarkerDefinitionTemplate(duplicate)


def test_export_passes_only_confirmed_definitions_and_never_changes_active(tmp_path):
    active = _active(tmp_path)
    storage = MemoryTemplateStorage()

    result = export_marker_definition_template(
        active, storage, str(tmp_path / "catalog.yaml")
    )

    assert result is None
    assert storage.save_calls == [
        (
            str(tmp_path / "catalog.yaml"),
            MarkerDefinitionTemplate(active.state.definitions),
        )
    ]
    assert active.state.annotations

    active_yaml = tmp_path / "active.yaml"
    active_yaml.write_bytes(b"documento-activo")
    conflict = export_marker_definition_template(
        active, storage, str(active_yaml)
    )
    assert isinstance(conflict, MarkerDefinitionTemplateStorageError)
    assert conflict.kind is (
        MarkerDefinitionTemplateStorageErrorKind.INVALID_DESTINATION
    )
    assert conflict.operation == "reject_active_yaml_destination"
    assert active_yaml.read_bytes() == b"documento-activo"
    assert not hasattr(storage.save_calls[0][1], "annotations")

    failure = MarkerDefinitionTemplateStorageError(
        MarkerDefinitionTemplateStorageErrorKind.WRITE_FAILED,
        str(tmp_path / "catalog.yaml"),
        "write_template_yaml_atomically",
        "fallo inyectado",
    )
    storage.save_error = failure
    assert export_marker_definition_template(
        active, storage, str(tmp_path / "catalog.yaml")
    ) is failure
    assert active.state.annotations


def test_import_creates_target_document_with_study_metadata_and_zero_marks(tmp_path):
    study = _study(tmp_path)
    annotations = MemoryAnnotationStorage()
    templates = MemoryTemplateStorage(MarkerDefinitionTemplate(_definitions()))

    result = prepare_marker_definition_template_import(
        study,
        annotations,
        templates,
        str(tmp_path / "template.yaml"),
    )

    assert isinstance(result, ActiveAnnotations)
    assert result.path == str(tmp_path / "target.yaml")
    assert result.document.study_sha256 == study.file_sha256
    assert result.document.sampling_rate == study.fs_hz
    assert (result.document.n_channels, result.document.n_samples) == (2, 2)
    assert result.state.definitions == _definitions()
    assert result.state.annotations == ()
    assert annotations.save_calls == []
    assert annotations.create_calls == [(result.path, result.document)]
    assert annotations.documents[result.path] is result.document


def test_existing_target_rejects_before_loading_template_without_merge(tmp_path):
    study = _study(tmp_path)
    current = _active(tmp_path)
    annotations = MemoryAnnotationStorage()
    target = str(tmp_path / "target.yaml")
    existing = AnnotationDocument(
        study.file_sha256,
        study.fs_hz,
        AnnotationState.for_study(study),
    )
    annotations.documents[target] = existing
    templates = MemoryTemplateStorage(MarkerDefinitionTemplate(_definitions()))

    result = prepare_marker_definition_template_import(
        study,
        annotations,
        templates,
        str(tmp_path / "template.yaml"),
        current=current,
    )

    assert isinstance(result, MarkerDefinitionTemplateImportFailure)
    assert result.error.kind is (
        MarkerDefinitionTemplateImportErrorKind.TARGET_DOCUMENT_EXISTS
    )
    assert result.active is current
    assert annotations.documents[target] is existing
    assert annotations.create_calls == []
    assert templates.load_calls == []


@pytest.mark.parametrize(
    ("template_result", "expected_kind"),
    [
        (
            MarkerDefinitionTemplateStorageError(
                MarkerDefinitionTemplateStorageErrorKind.INVALID_SCHEMA,
                "template.yaml",
                "validate_template_schema",
                "invalid",
            ),
            MarkerDefinitionTemplateImportErrorKind.TEMPLATE_STORAGE,
        ),
    ],
)
def test_template_failure_does_not_create_or_replace_active(
    tmp_path, template_result, expected_kind
):
    study = _study(tmp_path)
    current = _active(tmp_path)
    annotations = MemoryAnnotationStorage()
    templates = MemoryTemplateStorage(template_result)

    result = prepare_marker_definition_template_import(
        study, annotations, templates, "template.yaml", current=current
    )

    assert isinstance(result, MarkerDefinitionTemplateImportFailure)
    assert result.error.kind is expected_kind
    assert result.active is current
    assert annotations.create_calls == []


def test_concurrent_target_creation_is_typed_and_never_replaced(tmp_path):
    study = _study(tmp_path)
    current = _active(tmp_path)
    annotations = MemoryAnnotationStorage()
    annotations.create_error = AnnotationStorageError(
        AnnotationStorageErrorKind.ALREADY_EXISTS,
        str(tmp_path / "target.yaml"),
        "create_yaml_exclusively",
        "won by another actor",
    )
    templates = MemoryTemplateStorage(MarkerDefinitionTemplate(_definitions()))

    result = prepare_marker_definition_template_import(
        study, annotations, templates, "template.yaml", current=current
    )

    assert isinstance(result, MarkerDefinitionTemplateImportFailure)
    assert result.error.kind is (
        MarkerDefinitionTemplateImportErrorKind.TARGET_DOCUMENT_EXISTS
    )
    assert result.active is current
    assert len(annotations.create_calls) == 1


def test_target_write_failure_keeps_previous_active_and_no_document(tmp_path):
    study = _study(tmp_path)
    current = _active(tmp_path)
    annotations = MemoryAnnotationStorage()
    annotations.create_error = AnnotationStorageError(
        AnnotationStorageErrorKind.WRITE_FAILED,
        str(tmp_path / "target.yaml"),
        "create_yaml_exclusively",
        "fallo inyectado",
    )
    templates = MemoryTemplateStorage(MarkerDefinitionTemplate(_definitions()))

    result = prepare_marker_definition_template_import(
        study, annotations, templates, "template.yaml", current=current
    )

    assert isinstance(result, MarkerDefinitionTemplateImportFailure)
    assert result.error.kind is (
        MarkerDefinitionTemplateImportErrorKind.ANNOTATION_STORAGE
    )
    assert result.active is current
    assert str(tmp_path / "target.yaml") not in annotations.documents


def test_service_prepares_then_confirms_import_and_exports_from_confirmed_active(
    tmp_path,
):
    study = _study(tmp_path)
    annotations = MemoryAnnotationStorage()
    templates = MemoryTemplateStorage(MarkerDefinitionTemplate(_definitions()))
    service = AnnotationApplicationService(annotations, templates)

    candidate = service.prepare_activation_from_template(study, "template.yaml")
    assert isinstance(candidate, ActiveAnnotations)
    assert service.active is None
    assert service.confirm_activation(candidate) is candidate
    assert service.active is candidate

    assert service.export_marker_definition_template("export.yaml") is None
    assert templates.save_calls[-1] == (
        "export.yaml",
        MarkerDefinitionTemplate(_definitions()),
    )


def test_service_requires_configured_template_storage_and_confirmed_active(tmp_path):
    service = AnnotationApplicationService(MemoryAnnotationStorage())
    with pytest.raises(RuntimeError, match="plantillas"):
        service.prepare_activation_from_template(_study(tmp_path), "template.yaml")
    with pytest.raises(RuntimeError, match="activo confirmado"):
        service.export_marker_definition_template("export.yaml")
