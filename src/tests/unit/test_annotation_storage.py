"""Contrato sustituible del documento y puerto de almacenamiento G02."""

from dataclasses import FrozenInstanceError

import pytest

from anotasig.domain import AnnotationState
from anotasig.ports import (
    SCHEMA_VERSION,
    AnnotationDocument,
    AnnotationStorage,
    AnnotationStorageError,
    AnnotationStorageErrorKind,
)


SHA256 = "ab" * 32


def _state() -> AnnotationState:
    return AnnotationState(channel_count=2, sample_count=5)


def test_document_exposes_version_identity_limits_and_immutable_state():
    state = _state()
    document = AnnotationDocument(SHA256, 1000, state, 250)

    assert document.schema_version == SCHEMA_VERSION == 2
    assert document.study_sha256 == SHA256
    assert document.sampling_rate == 1000
    assert document.previous_sampling_rate == 250
    assert document.state is state
    assert (document.n_channels, document.n_samples) == (2, 5)
    assert document.visible_channel_indices == (0, 1)
    with pytest.raises(FrozenInstanceError):
        document.sampling_rate = 500


@pytest.mark.parametrize(
    "kwargs,error",
    [
        ({"study_sha256": 1}, TypeError),
        ({"study_sha256": "A" * 64}, ValueError),
        ({"study_sha256": "a" * 63}, ValueError),
        ({"sampling_rate": True}, TypeError),
        ({"sampling_rate": "1000"}, TypeError),
        ({"sampling_rate": 0}, ValueError),
        ({"sampling_rate": float("nan")}, ValueError),
        ({"sampling_rate": float("inf")}, ValueError),
        ({"state": object()}, TypeError),
        ({"previous_sampling_rate": False}, TypeError),
        ({"previous_sampling_rate": -1}, ValueError),
        ({"schema_version": True}, TypeError),
        ({"schema_version": 1}, ValueError),
        ({"visible_channel_indices": []}, TypeError),
        ({"visible_channel_indices": ()}, ValueError),
        ({"visible_channel_indices": (0, 0)}, ValueError),
        ({"visible_channel_indices": (1, 0)}, ValueError),
        ({"visible_channel_indices": (2,)}, ValueError),
        ({"visible_channel_indices": (True,)}, TypeError),
    ],
)
def test_document_rejects_invalid_schema_values(kwargs, error):
    values = {
        "study_sha256": SHA256,
        "sampling_rate": 1000,
        "state": _state(),
    }
    values.update(kwargs)
    with pytest.raises(error):
        AnnotationDocument(**values)


def test_protocol_accepts_injected_storage_and_errors_are_typed():
    document = AnnotationDocument(SHA256, 1000, _state())
    expected_error = AnnotationStorageError(
        AnnotationStorageErrorKind.WRITE_FAILED,
        "active.yaml",
        "save",
        "injected",
    )

    class FakeStorage:
        def load(self, path):
            return document

        def save(self, path, candidate):
            assert candidate is document
            return expected_error

        def create(self, path, candidate):
            assert candidate is document
            return expected_error

    storage: AnnotationStorage = FakeStorage()
    assert storage.load("active.yaml") is document
    assert storage.save("active.yaml", document) is expected_error
    assert storage.create("active.yaml", document) is expected_error
    assert expected_error.kind is AnnotationStorageErrorKind.WRITE_FAILED
