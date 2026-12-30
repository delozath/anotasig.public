"""Borrador G07a: segundos, clics y confirmación semántica sin YAML."""

from collections.abc import Iterator
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QComboBox, QLabel, QLineEdit, QPushButton

from anotasig.adapters.inbound.qt.interval_editor import (
    IntervalDraftPreview,
    IntervalEditor,
    IntervalInteractionMode,
    _quantize_seconds,
)
from anotasig.domain import IntervalAnnotation
from anotasig.ports import ApplyIntervalToAllRequest, CreateIntervalRequest, UpdateIntervalRequest


def test_apply_all_requires_confirmed_unchanged_selection(editor):
    button = editor.findChild(QPushButton, "apply_interval_to_all")
    requests = []
    editor.apply_all_requested.connect(requests.append)
    assert not button.isEnabled()
    editor.load_interval(IntervalAnnotation("source", "interval", 1, 2, 7))
    assert button.isEnabled()
    button.click()
    assert requests == [ApplyIntervalToAllRequest("source")]
    editor.findChild(QLineEdit, "interval_end_seconds").setText("0.9")
    assert not button.isEnabled()
    button.click()
    assert len(requests) == 1
    editor.cancel_pending_edit()
    assert button.isEnabled()
    editor.begin_new()
    assert not button.isEnabled()
    editor.load_interval(IntervalAnnotation("source", "interval", 0, 2, 7))
    editor.set_context(1, 20, 10)
    assert not button.isEnabled()


def test_copy_limits_requires_confirmed_unchanged_selection(editor):
    button = editor.findChild(QPushButton, "copy_interval_limits")
    assert button is not None
    requests = []
    editor.copy_limits_requested.connect(requests.append)
    assert not button.isEnabled()
    editor.load_interval(IntervalAnnotation("target", "interval", 1, 2, 7))
    button.click()
    assert requests == ["target"]
    assert editor.mode == "copy"
    assert button.isChecked()
    assert not editor.findChild(QPushButton, "confirm_interval").isEnabled()
    assert not editor.findChild(QPushButton, "apply_interval_to_all").isEnabled()
    editor.findChild(QLineEdit, "interval_end_seconds").setText("invalid")
    assert not button.isEnabled()
    button.click()
    assert requests == ["target"]
    editor.cancel_pending_edit()
    assert button.isEnabled()
    editor.begin_new()
    assert not button.isEnabled()
    editor.load_interval(IntervalAnnotation("target", "interval", 0, 2, 7))
    editor.set_context(1, 20, 10)
    assert button.isEnabled()
    editor.set_type(None)
    button.click()
    assert requests == ["target"]


@pytest.fixture(scope="session")
def application() -> Iterator[QApplication]:
    app = QApplication.instance() or QApplication([])
    yield app
    app.processEvents()


@pytest.fixture
def editor(application: QApplication) -> Iterator[IntervalEditor]:
    widget = IntervalEditor()
    widget.resize(520, 280)
    widget.set_context(3, 20, 10)
    widget.set_type("interval")
    yield widget
    widget.close()
    widget.deleteLater()
    application.processEvents()


def test_seconds_quantization_uses_half_up_and_rejects_invalid_or_outside():
    assert _quantize_seconds("0", 10, 20) == 0
    assert _quantize_seconds("0.05", 10, 20) == 1
    assert _quantize_seconds("0.149", 10, 20) == 1
    assert _quantize_seconds("0.15", 10, 20) == 2
    assert _quantize_seconds("2", 10, 20) == 20
    for value in ("", "-1", "nan", "inf", "2.01", "1 2"):
        with pytest.raises(ValueError):
            _quantize_seconds(value, 10, 20)


def test_channel_selector_uses_names_and_keeps_indices_with_exact_fallback(
    editor: IntervalEditor,
) -> None:
    editor.set_context(3, 20, 10, ("ECG", None, ""))
    channel = editor.findChild(QComboBox, "interval_channel")

    assert [channel.itemText(index) for index in range(3)] == [
        "ECG", "Canal 2 · índice 1", "Canal 3 · índice 2",
    ]
    assert [channel.itemData(index) for index in range(3)] == [0, 1, 2]


def test_text_preview_and_explicit_confirmation_emit_one_create_request(
    editor: IntervalEditor,
):
    start = editor.findChild(QLineEdit, "interval_start_seconds")
    end = editor.findChild(QLineEdit, "interval_end_seconds")
    confirm = editor.findChild(QPushButton, "confirm_interval")
    preview = editor.findChild(QLabel, "interval_preview")
    requests: list[CreateIntervalRequest] = []
    drafts: list[IntervalDraftPreview | None] = []
    editor.create_requested.connect(requests.append)
    editor.draft_changed.connect(drafts.append)

    start.setText("0.05")
    assert drafts[-1] == IntervalDraftPreview("interval", 0, None, 1, None)
    end.setText("0.15")

    assert preview.text() == "[1, 2) · 1 muestras"
    assert confirm.isEnabled()
    assert requests == []
    assert drafts[-1] == IntervalDraftPreview("interval", 0, None, 1, 2)
    confirm.click()
    assert requests == [CreateIntervalRequest("interval", 0, 1, 2)]

    end.setText("0.05")
    assert not confirm.isEnabled()
    assert "inicio debe ser menor" in preview.text()
    assert drafts[-1] == IntervalDraftPreview("interval", 0, None, 1, 1)
    confirm.click()
    assert len(requests) == 1


def test_click_boundary_synchronizes_channel_text_and_mode(
    editor: IntervalEditor,
):
    modes: list[IntervalInteractionMode] = []
    editor.interaction_changed.connect(modes.append)
    start = editor.findChild(QLineEdit, "interval_start_seconds")
    end = editor.findChild(QLineEdit, "interval_end_seconds")

    editor.apply_boundary(2, 3)
    assert editor.mode == "end"
    assert editor.findChild(QPushButton, "select_interval_end").isChecked()
    editor.apply_boundary(2, 8)

    assert editor.channel_index == 2
    assert start.text() == "0.3"
    assert end.text() == "0.8"
    assert editor.mode == "end"
    assert modes[-1] == IntervalInteractionMode("end", None, None)


def test_focused_or_edited_field_implicitly_activates_its_endpoint(
    editor: IntervalEditor, application: QApplication,
) -> None:
    editor.load_interval(IntervalAnnotation("int-1", "interval", 1, 2, 7))
    start = editor.findChild(QLineEdit, "interval_start_seconds")
    end = editor.findChild(QLineEdit, "interval_end_seconds")
    select = editor.findChild(QPushButton, "select_interval_mode")
    modes: list[IntervalInteractionMode] = []
    editor.interaction_changed.connect(modes.append)

    QTest.mouseClick(start, Qt.MouseButton.LeftButton)
    application.processEvents()
    assert editor.mode == "start"
    assert modes[-1] == IntervalInteractionMode("start", 1, "int-1")

    select.click()
    QTest.mouseClick(end, Qt.MouseButton.LeftButton)
    end.selectAll()
    QTest.keyClicks(end, "0.9")

    assert editor.mode == "end"
    assert end.text() == "0.9"
    assert modes[-1] == IntervalInteractionMode("end", 1, "int-1")


def test_existing_interval_locks_channel_and_confirms_update(
    editor: IntervalEditor,
):
    annotation = IntervalAnnotation("int-1", "interval", 1, 2, 7)
    editor.load_interval(annotation)
    updates: list[UpdateIntervalRequest] = []
    editor.update_requested.connect(updates.append)
    confirm = editor.findChild(QPushButton, "confirm_interval")

    assert editor.annotation_id == "int-1"
    assert editor.channel_index == 1
    assert editor.mode == "select"
    editor.activate_endpoint("end")
    editor.apply_boundary(2, 9)
    assert editor.findChild(QLineEdit, "interval_end_seconds").text() == "0.7"
    editor.apply_boundary(1, 9)
    assert editor.findChild(QLineEdit, "interval_end_seconds").text() == "0.9"

    confirm.click()

    assert updates == [UpdateIntervalRequest("int-1", 2, 9)]


def test_escape_or_select_mode_restores_confirmed_interval_without_request(
    editor: IntervalEditor, application: QApplication,
) -> None:
    annotation = IntervalAnnotation("int-1", "interval", 1, 2, 7)
    editor.load_interval(annotation)
    start = editor.findChild(QLineEdit, "interval_start_seconds")
    end = editor.findChild(QLineEdit, "interval_end_seconds")
    select = editor.findChild(QPushButton, "select_interval_mode")
    drafts: list[IntervalDraftPreview | None] = []
    modes: list[IntervalInteractionMode] = []
    updates: list[UpdateIntervalRequest] = []
    editor.draft_changed.connect(drafts.append)
    editor.interaction_changed.connect(modes.append)
    editor.update_requested.connect(updates.append)
    editor.show()
    editor.activateWindow()
    application.processEvents()

    QTest.mouseClick(end, Qt.MouseButton.LeftButton)
    end.selectAll()
    QTest.keyClicks(end, "0.9")
    assert drafts[-1] == IntervalDraftPreview("interval", 1, "int-1", 2, 9)

    QTest.keyClick(end, Qt.Key.Key_Escape)
    application.processEvents()

    assert (start.text(), end.text()) == ("0.2", "0.7")
    assert editor.mode == "select"
    assert modes[-1] == IntervalInteractionMode("select", None, "int-1")
    assert drafts[-1] is None
    assert updates == []

    editor.activate_endpoint("start")
    editor.apply_boundary(1, 4)
    assert start.text() == "0.4"
    select.click()

    assert (start.text(), end.text()) == ("0.2", "0.7")
    assert editor.mode == "select"
    assert modes[-1] == IntervalInteractionMode("select", None, "int-1")
    assert drafts[-1] is None
    assert updates == []


def test_escape_discards_new_interval_and_returns_to_clean_selection(
    editor: IntervalEditor, application: QApplication,
) -> None:
    start = editor.findChild(QLineEdit, "interval_start_seconds")
    end = editor.findChild(QLineEdit, "interval_end_seconds")
    drafts: list[IntervalDraftPreview | None] = []
    creates: list[CreateIntervalRequest] = []
    editor.draft_changed.connect(drafts.append)
    editor.create_requested.connect(creates.append)
    editor.show()
    editor.activateWindow()
    application.processEvents()

    editor.apply_boundary(2, 3)
    editor.apply_boundary(2, 8)
    application.processEvents()
    assert (start.text(), end.text()) == ("0.3", "0.8")

    QTest.keyClick(end, Qt.Key.Key_Escape)
    application.processEvents()

    assert (start.text(), end.text()) == ("", "")
    assert editor.annotation_id is None
    assert editor.mode == "select"
    assert drafts[-1] is None
    assert creates == []
