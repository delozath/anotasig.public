"""Pruebas enfocadas del shell Qt sin extensiones de pytest."""

import os
from collections.abc import Iterator

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import QApplication, QFileDialog, QLabel, QMainWindow, QMenu

from anotasig.adapters.inbound.qt.shell import StudyWindow, main


@pytest.fixture(scope="session")
def application() -> Iterator[QApplication]:
    existing = QApplication.instance()
    app = existing if isinstance(existing, QApplication) else QApplication([])
    yield app
    app.processEvents()


@pytest.fixture
def window(application: QApplication) -> Iterator[StudyWindow]:
    study_window = StudyWindow()
    yield study_window
    study_window.close()
    study_window.deleteLater()
    application.processEvents()


def _open_action(window: StudyWindow) -> QAction:
    action = window.findChild(QAction, "open_source_action")
    assert action is not None
    return action


def test_window_has_minimal_structure(window: StudyWindow) -> None:
    assert isinstance(window, QMainWindow)
    assert window.windowTitle() == "Anotasig"

    file_menu = window.findChild(QMenu, "file_menu")
    assert file_menu is not None
    menu_titles = [action.text().replace("&", "") for action in window.menuBar().actions()]
    assert "Archivo" in menu_titles

    action = _open_action(window)
    assert action.text() == "Abrir…"
    assert action in file_menu.actions()

    region = window.findChild(QLabel, "signal_region")
    assert region is window.centralWidget()
    assert region.text() == "Área reservada para señales"


def test_selection_uses_acq_csv_filters_and_emits_exact_path_once(
    window: StudyWindow,
    application: QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    selected_path = "/ruta no existente/Señal elegida.acq"
    dialog_calls: list[tuple[object, str, str, str]] = []

    def fake_get_open_file_name(
        parent: object,
        caption: str,
        directory: str,
        filter_text: str,
    ) -> tuple[str, str]:
        dialog_calls.append((parent, caption, directory, filter_text))
        return selected_path, "Archivos ACQ (*.acq)"

    monkeypatch.setattr(QFileDialog, "getOpenFileName", fake_get_open_file_name)
    emitted: list[str] = []
    window.source_selected.connect(emitted.append)

    _open_action(window).trigger()
    application.processEvents()

    assert emitted == [selected_path]
    assert len(dialog_calls) == 1
    parent, caption, directory, filter_text = dialog_calls[0]
    assert parent is window
    assert caption == "Abrir estudio"
    assert directory == ""
    assert "*.acq" in filter_text
    assert "*.csv" in filter_text


def test_cancel_does_not_emit(
    window: StudyWindow,
    application: QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        QFileDialog,
        "getOpenFileName",
        lambda *_arguments: ("", ""),
    )
    emitted: list[str] = []
    window.source_selected.connect(emitted.append)

    _open_action(window).trigger()
    application.processEvents()

    assert emitted == []


def test_window_can_show_and_close_cleanly(
    window: StudyWindow,
    application: QApplication,
) -> None:
    window.show()
    application.processEvents()
    assert window.isVisible()

    assert window.close()
    application.processEvents()
    assert not window.isVisible()


def test_main_runs_event_loop_and_returns_cleanly(
    application: QApplication,
) -> None:
    QTimer.singleShot(0, application.quit)

    assert main() == 0
