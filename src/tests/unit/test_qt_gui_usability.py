"""Acceso real a controles G14 en ventanas pequeñas y panel desplazable."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QCoreApplication, QEvent, QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import (
    QApplication, QLineEdit, QMainWindow, QPushButton, QScrollArea, QTabWidget, QWidget,
)

from anotasig.adapters.inbound.qt.marker_types import MarkerTypesDock
from anotasig.adapters.inbound.qt.study_view import StudyView
from anotasig.domain import Channel, MarkerDefinition, MarkerKind, Study


@pytest.fixture
def desktop():
    application = QApplication.instance() or QApplication([])
    window = QMainWindow()
    view = StudyView()
    window.setCentralWidget(view)
    dock = MarkerTypesDock(window)
    window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
    dock.set_interval_context(6, 7680, 256)
    dock.set_catalog(
        "/tmp/estudios con una ruta larga/" * 3 + "señales.yaml",
        (MarkerDefinition("interval", MarkerKind.INTERVAL, "Artefacto", 1),),
    )
    yield application, window, view, dock
    window.close()
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    application.processEvents()


def _inside_viewport(scroll, widget):
    top_left = widget.mapTo(scroll.viewport(), QPoint(0, 0))
    return scroll.viewport().rect().contains(top_left) and scroll.viewport().rect().contains(
        top_left + QPoint(widget.width() - 1, widget.height() - 1)
    )


@pytest.mark.parametrize("size", [(1024, 700), (1280, 900)])
def test_every_editor_control_is_reachable_without_enlarging_window(desktop, size):
    application, window, view, dock = desktop
    window.resize(*size)
    window.show()
    application.processEvents()
    assert (window.width(), window.height()) == size
    scroll = dock.findChild(QScrollArea, "marker_types_scroll")
    assert scroll.horizontalScrollBar().maximum() == 0
    assert scroll.widget().width() <= scroll.viewport().width()
    assert view.width() >= 460
    for name in (
        "import_marker_template", "export_marker_template", "marker_type_list",
        "new_marker_type", "interval_channel", "interval_start_seconds",
        "interval_end_seconds", "select_interval_mode", "select_interval_start",
        "select_interval_end", "confirm_interval", "copy_interval_limits",
        "apply_interval_to_all", "marker_label", "marker_numeric_value", "save_marker_type",
    ):
        properties = name in {
            "import_marker_template", "export_marker_template", "marker_label",
            "marker_numeric_value", "save_marker_type",
        }
        dock.findChild(QTabWidget, "annotation_workspace_tabs").setCurrentIndex(int(properties))
        scroll = dock.findChild(QScrollArea, "marker_properties_scroll" if properties else "marker_types_scroll")
        application.processEvents()
        assert scroll.horizontalScrollBar().maximum() == 0
        control = dock.findChild(QWidget, name)
        assert control is not None and control.isVisible(), name
        if name in {"marker_type_list", "new_marker_type"}:
            point = control.mapTo(dock, QPoint(0, 0))
            assert dock.rect().contains(point)
            assert dock.rect().contains(point + QPoint(control.width() - 1, control.height() - 1))
            continue
        # QAbstractScrollArea editors expose a cursor rectangle to
        # ensureWidgetVisible; drag the outer scrollbar to inspect the whole field.
        scroll.verticalScrollBar().setValue(
            control.mapTo(scroll.widget(), QPoint(0, 0)).y()
        )
        application.processEvents()
        assert _inside_viewport(scroll, control), name


def test_keyboard_focus_reveals_properties_below_fold_and_preserves_draft(desktop):
    application, window, _view, dock = desktop
    window.resize(1024, 700)
    window.show()
    application.processEvents()
    start = dock.findChild(QLineEdit, "interval_start_seconds")
    end = dock.findChild(QLineEdit, "interval_end_seconds")
    start.setText("1")
    end.setText("2")
    numeric = dock.findChild(QLineEdit, "marker_numeric_value")
    numeric.setText("2")
    dock.findChild(QTabWidget, "annotation_workspace_tabs").setCurrentIndex(1)
    scroll = dock.findChild(QScrollArea, "marker_properties_scroll")
    application.processEvents()
    scroll.verticalScrollBar().setValue(0)
    numeric.setFocus(Qt.FocusReason.TabFocusReason)
    QTest.qWait(10)
    QTest.keyClick(numeric, Qt.Key.Key_Tab)
    application.processEvents()
    save = dock.findChild(QPushButton, "save_marker_type")
    assert window.focusWidget() is save
    assert _inside_viewport(scroll, save)
    assert (start.text(), end.text()) == ("1", "2")


def test_scrolled_confirmation_keeps_existing_semantic_request(desktop):
    application, window, _view, dock = desktop
    window.resize(1024, 700)
    window.show()
    application.processEvents()
    requests = []
    dock.interval_create_requested.connect(requests.append)
    dock.findChild(QLineEdit, "interval_start_seconds").setText("1")
    dock.findChild(QLineEdit, "interval_end_seconds").setText("2")
    confirm = dock.findChild(QPushButton, "confirm_interval")
    scroll = dock.findChild(QScrollArea, "marker_types_scroll")
    scroll.ensureWidgetVisible(confirm)
    application.processEvents()
    assert _inside_viewport(scroll, confirm) and confirm.isEnabled()
    QTest.mouseClick(confirm, Qt.MouseButton.LeftButton)
    assert len(requests) == 1
    assert (requests[0].type_id, requests[0].channel_index,
            requests[0].start_index, requests[0].end_exclusive) == ("interval", 0, 256, 512)


def test_navigation_buttons_fit_smallest_existing_study_view(desktop):
    application, _window, view, _dock = desktop
    view.setParent(None)
    try:
        view.set_study(Study(
            source_file="fixture", source_format="synthetic", file_sha256="",
            channels=(Channel(tuple(float(i) for i in range(100)), 10.),),
        ))
        view.resize(460, 320)
        view.show()
        application.processEvents()
        assert (view.width(), view.height()) == (460, 320)
        names = ("zoom_in", "zoom_out", "zoom_all", "finish_annotation_editing",
                 "time_previous", "time_next", "time_shift_label",
                 "time_shift_percentage", "zoom_range")
        controls = [view.findChild(QWidget, name) for name in names]
        for control in controls:
            assert view.rect().contains(control.geometry())
        for index, first in enumerate(controls):
            assert all(not first.geometry().intersects(other.geometry())
                       for other in controls[index + 1:])
        assert view.findChild(QScrollArea, "study_scroll_area").height() >= 150
    finally:
        view.close()
        view.deleteLater()
