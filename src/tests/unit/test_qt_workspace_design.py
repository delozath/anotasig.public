"""Menús G14-R1: delegación a operaciones existentes y contexto compacto."""

import os
from pathlib import Path
import shutil

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QCoreApplication, QEvent, QPoint, Qt
from PyQt6.QtGui import QAction
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import (
    QAbstractButton, QApplication, QFileDialog, QLineEdit, QMenu, QPushButton,
    QScrollArea, QTabWidget,
)

from anotasig.adapters.csv_decoder import CsvDecoder
from anotasig.adapters.inbound.qt.app import StudyAppWindow
from anotasig.adapters.yaml_annotation_storage import YamlAnnotationStorage
from anotasig.application.annotation_application import AnnotationApplicationService
from anotasig.application.opening import OpenStudy
from anotasig.domain import AnnotationState, MarkerDefinition, MarkerKind, Study
from anotasig.ports import AnnotationDocument


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    data = Path(__file__).parents[1] / "data"
    source = tmp_path / "study.csv"
    shutil.copyfile(data / "test_B.csv", source)
    source.with_suffix(".hea").write_text(
        "# anotasig-csv-hea 1\n"
        "anotasig 6 256 7680\n"
        + "".join(
            f"{source.name} csv:{index} mV {name}\n"
            for index, name in enumerate(
                ("I", "II", "III", "aVR", "aVL", "aVF")
            )
        ),
        encoding="utf-8",
    )
    opener = OpenStudy({".csv": CsvDecoder()})
    study = opener.open(str(source), None)
    assert isinstance(study, Study)
    storage = YamlAnnotationStorage()
    path = source.with_suffix(".yaml")
    assert storage.save(str(path), AnnotationDocument(
        study.file_sha256, study.fs_hz,
        AnnotationState(
            channel_count=study.channel_count, sample_count=study.sample_count,
            definitions=(MarkerDefinition("interval", MarkerKind.INTERVAL, "Artefacto", 1),),
        ),
    )) is None
    writes = []
    save = storage.save

    def track(target, document):
        writes.append(target)
        return save(target, document)

    monkeypatch.setattr(storage, "save", track)
    window = StudyAppWindow(opener, annotation_application=AnnotationApplicationService(storage))
    window.resize(1024, 700)
    window.show()
    assert isinstance(window.open_source(str(source)), Study)
    window.study_view.set_visible_range(0, int(4 * study.fs_hz))
    app.processEvents()
    assert writes == []
    yield app, window, study, path, writes
    window.close()
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


def _action(window, name):
    action = window.findChild(QAction, "menu_" + name)
    assert action is not None
    return action


def test_explicit_menus_and_compact_primary_workspace(workspace):
    app, window, _study, path, writes = workspace
    assert [action.text() for action in window.menuBar().actions()] == [
        "Estudio", "Navegación", "Anotaciones", "Vista",
    ]
    assert window.findChild(QAction, "menu_finish_annotation_editing") is None
    navigate = window.findChild(QPushButton, "finish_annotation_editing")
    assert navigate is not None and navigate.text() == "Navegar"
    assert all(not action.shortcut().toString() for action in window.findChildren(QAction))
    assert window.study_view.width() >= 650
    dock = window.marker_types_dock
    assert dock.width() <= 350
    tabs = dock.findChild(QTabWidget, "annotation_workspace_tabs")
    assert [tabs.tabText(i) for i in range(tabs.count())] == ["Anotar", "Tipos y archivo"]
    scroll = dock.findChild(QScrollArea, "marker_types_scroll")
    assert scroll.verticalScrollBar().maximum() == 0
    assert dock.findChild(QPushButton, "confirm_interval").isVisible()
    assert not dock.findChild(QLineEdit, "marker_type_id").isVisible()
    before = path.read_bytes()
    window.resize(1280, 900)
    app.processEvents()
    assert (window.width(), window.height()) == (1280, 900)
    assert path.read_bytes() == before and writes == []


def test_navigation_menu_calls_original_button_once_without_writing(workspace):
    _app, window, _study, path, writes = workspace
    before = path.read_bytes()
    button = window.findChild(QPushButton, "zoom_in")
    clicks = []
    button.clicked.connect(lambda: clicks.append(True))
    old_range = window.study_view.visible_range
    _action(window, "zoom_in").trigger()
    assert clicks == [True]
    assert window.study_view.visible_range != old_range
    _action(window, "zoom_all").trigger()
    assert window.study_view.visible_range == (0, window.study_view._study.sample_count - 1)
    for name in ("zoom_in", "zoom_out", "zoom_all", "time_previous", "time_next"):
        assert _action(window, name).isEnabled() == window.findChild(QAbstractButton, name).isEnabled()
    assert "25 %" not in _action(window, "time_previous").text()
    assert "25 %" not in _action(window, "time_next").text()
    assert path.read_bytes() == before and writes == []


def test_disabled_menu_action_cannot_confirm_or_duplicate_a_command(workspace):
    _app, window, _study, path, writes = workspace
    before = path.read_bytes()
    confirm = _action(window, "confirm_interval")
    assert not confirm.isEnabled()
    clicks = []
    window.findChild(QPushButton, "confirm_interval").clicked.connect(lambda: clicks.append(True))
    confirm.trigger()
    assert clicks == [] and writes == [] and path.read_bytes() == before


def test_menu_confirmation_uses_original_transaction_and_exact_indices(workspace):
    _app, window, study, path, writes = workspace
    window.findChild(QLineEdit, "interval_start_seconds").setText("1")
    window.findChild(QLineEdit, "interval_end_seconds").setText("2")
    confirm = _action(window, "confirm_interval")
    assert confirm.isEnabled()
    confirm.trigger()
    assert writes == [str(path)]
    saved = YamlAnnotationStorage().load(str(path))
    assert len(saved.state.annotations) == 1
    annotation = saved.state.annotations[0]
    assert (annotation.type_id, annotation.channel_index, annotation.start_index,
            annotation.end_exclusive) == ("interval", 0, int(study.fs_hz), int(2 * study.fs_hz))


def test_checkable_menu_tracks_original_exclusive_buttons(workspace):
    _app, window, _study, path, writes = workspace
    before = path.read_bytes()
    action = _action(window, "select_interval_mode")
    assert action.isCheckable()
    action.trigger()
    button = window.findChild(QPushButton, "select_interval_mode")
    assert action.isChecked() == button.isChecked()
    assert action.isChecked()
    window.findChild(QPushButton, "select_interval_start").click()
    assert not action.isChecked() and not button.isChecked()
    assert path.read_bytes() == before and writes == []


def test_create_type_menu_opens_its_editor_and_cancel_keeps_yaml(workspace):
    app, window, _study, path, writes = workspace
    before = path.read_bytes()
    window.marker_types_dock.toggleViewAction().trigger()
    assert window.marker_types_dock.isHidden()
    _action(window, "new_marker_type").trigger()
    app.processEvents()
    assert window.marker_types_dock.isVisible()
    tabs = window.findChild(QTabWidget, "annotation_workspace_tabs")
    assert tabs.currentIndex() == 1
    assert window.findChild(QPushButton, "cancel_new_marker_type").isVisible()
    window.findChild(QPushButton, "cancel_new_marker_type").click()
    assert path.read_bytes() == before and writes == []


def test_secondary_views_preserve_draft_and_never_persist(workspace):
    app, window, _study, path, writes = workspace
    before = path.read_bytes()
    start = window.findChild(QLineEdit, "interval_start_seconds")
    end = window.findChild(QLineEdit, "interval_end_seconds")
    start.setText("1")
    end.setText("2")
    window.findChild(QAction, "show_marker_properties").trigger()
    assert window.findChild(QTabWidget, "annotation_workspace_tabs").currentIndex() == 1
    dock = window.marker_types_dock
    dock.toggleViewAction().trigger()
    assert dock.isHidden()
    dock.toggleViewAction().trigger()
    app.processEvents()
    assert not dock.isHidden()
    assert window.study_view.annotation_mode_active
    window.findChild(QPushButton, "finish_annotation_editing").click()
    assert not window.study_view.annotation_mode_active
    assert (start.text(), end.text()) == ("1", "2")
    assert path.read_bytes() == before and writes == []


def test_annotation_file_menu_reuses_original_action_and_enabled_state(workspace, monkeypatch):
    _app, window, _study, path, writes = workspace
    original = window.findChild(QAction, "select_alternative_yaml_action")
    assert original.text() == "Seleccionar YAML alternativo…"
    proxy = _action(window, "select_alternative_yaml_action")
    assert proxy.text() == "Cargar otro archivo de anotaciones…"
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: ("", ""))
    calls = []
    original.triggered.connect(lambda: calls.append(True))
    before = path.read_bytes()
    proxy.trigger()
    assert calls == [True]
    original.setEnabled(False)
    assert not proxy.isEnabled()
    proxy.trigger()
    assert calls == [True] and writes == [] and path.read_bytes() == before


def test_menu_keyboard_activation_reaches_existing_navigation(workspace):
    app, window, _study, path, writes = workspace
    before = path.read_bytes()
    menu = window.findChild(QMenu, "navigation_menu")
    action = _action(window, "zoom_in")
    clicks = []
    window.findChild(QPushButton, "zoom_in").clicked.connect(lambda: clicks.append(True))
    menu.popup(window.menuBar().mapToGlobal(QPoint(0, window.menuBar().height())))
    menu.setActiveAction(action)
    app.processEvents()
    QTest.keyClick(menu, Qt.Key.Key_Return)
    app.processEvents()
    assert clicks == [True] and writes == [] and path.read_bytes() == before
