"""Apertura real y flujos Qt acotados sin pytest-qt ni cambios al renderizador."""

import builtins
from collections.abc import Iterator
from hashlib import sha256
import os
from pathlib import Path
import re
import shutil
import tempfile
from uuid import UUID

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QPoint, Qt, QTimer
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QMessageBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
    QPlainTextEdit,
    QPushButton,
)
from PyQt6.QtTest import QTest

from anotasig.application.annotation_application import AnnotationApplicationService
from anotasig.adapters import csv_metadata
from anotasig.adapters.acq_decoder import AcqDecoder
from anotasig.adapters.csv_decoder import CsvDecoder
from anotasig.adapters.csv_metadata import CsvDimensions, CsvSamplingRate
from anotasig.adapters.yaml_annotation_storage import YamlAnnotationStorage
from anotasig.adapters.yaml_marker_definition_templates import (
    YamlMarkerDefinitionTemplateStorage,
)
from anotasig.domain import (
    AnnotationState,
    Channel,
    FiducialAnnotation,
    IntervalAnnotation,
    MarkerDefinition,
    MarkerKind,
    Study,
)
from anotasig.application.opening import OpenStudy
from anotasig.ports import (
    ActiveAnnotationFailure,
    ActiveAnnotations,
    AnnotationDocument,
    AnnotationTransactionFailure,
    AnnotationStorageError,
    AnnotationStorageErrorKind,
    DecodeError,
    DecodeErrorKind,
    MetadataProvided,
    MetadataRequest,
    MarkerDefinitionTemplate,
    MarkerDefinitionTemplateImportFailure,
)
from anotasig.adapters.inbound.qt.app import (
    ChannelVisibilityDialog, QtMetadataInputPort, SamplingRateDialog,
    StudyAppWindow, create_window, main,
)


DATA = Path(__file__).parents[1] / "data"


@pytest.fixture(scope="session")
def application() -> Iterator[QApplication]:
    app = QApplication.instance() or QApplication([])
    yield app
    app.processEvents()


@pytest.fixture
def task_tmp() -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="anotasig-g04b-test-") as directory:
        yield Path(directory)


@pytest.fixture
def windows(application):
    created = []

    def make(opener=None, port=None, storage=None, template_storage=None):
        if opener is None:
            opener = OpenStudy({".csv": CsvDecoder(), ".acq": AcqDecoder()})
        annotation_application = (
            AnnotationApplicationService(
                storage,
                template_storage or YamlMarkerDefinitionTemplateStorage(),
            )
            if storage is not None
            else None
        )
        window = StudyAppWindow(opener, port, annotation_application)
        created.append(window)
        return window

    yield make
    for window in created:
        window.close()
        window.deleteLater()
    application.processEvents()


def _study(source="previous.csv", fs=4):
    return Study(source_file=source, source_format="double", file_sha256="original-sha",
                 channels=(Channel((1.0, -2.0, 3.0), fs), Channel((9.0, 8.0, 7.0), fs)))


def _write_csv_study(
    directory: Path,
    stem: str,
    definitions: tuple[MarkerDefinition, ...] | None,
) -> tuple[Path, Path]:
    source = directory / f"{stem}.csv"
    source.write_text("1,2\n3,4\n5,6\n", encoding="utf-8")
    source.with_suffix(".hea").write_text(
        "# anotasig-csv-hea 1\nanotasig 2 4.0 3\n", encoding="utf-8"
    )
    yaml_path = source.with_suffix(".yaml")
    if definitions is not None:
        document = AnnotationDocument(
            study_sha256=sha256(source.read_bytes()).hexdigest(),
            sampling_rate=4.0,
            state=AnnotationState(
                channel_count=2,
                sample_count=3,
                definitions=definitions,
                annotations=(),
            ),
        )
        assert YamlAnnotationStorage().save(str(yaml_path), document) is None
    return source, yaml_path


def _mouse_copy_window(windows, directory, source_channel=1, only_target=False, extra_source=False):
    definitions = (
        MarkerDefinition("target-type", MarkerKind.INTERVAL, "Destino", 10),
        MarkerDefinition("source-type", MarkerKind.INTERVAL, "Origen", 20),
        MarkerDefinition("point", MarkerKind.POINT_EVENT, "Evento", 30),
        MarkerDefinition("fid", MarkerKind.FIDUCIAL, "Pico", 40),
    )
    source, path = _write_csv_study(directory, "copy-limits", definitions)
    storage = YamlAnnotationStorage()
    empty = storage.load(str(path))
    annotations = (IntervalAnnotation("target", "target-type", 0, 0, 1),)
    if not only_target:
        annotations += (
            IntervalAnnotation("source", "source-type", source_channel, 1, 3),
            FiducialAnnotation("event", "point", 1, 2),
            FiducialAnnotation("fiducial", "fid", 0, 2),
        )
    if extra_source:
        annotations += (IntervalAnnotation("other-source", "source-type", 0, 0, 2),)
    assert storage.save(str(path), AnnotationDocument(
        empty.study_sha256, empty.sampling_rate,
        AnnotationState(channel_count=2, sample_count=3,
                        definitions=definitions, annotations=annotations),
    )) is None
    window = windows(storage=storage)
    assert isinstance(window.open_source(str(source)), Study)
    target = next(a for a in window._active_annotations.state.annotations
                  if a.type_id == "target-type")
    window._edit_interval(target.annotation_id)
    return window, storage, path, target


def _answer_time_copy(application, observed, accept=True):
    def answer():
        message = application.activeModalWidget()
        if message is None:
            QTimer.singleShot(10, answer)
            return
        if isinstance(message, QMessageBox):
            observed.append({button.text() for button in message.buttons()})
            observed.append(len(message.findChildren(QComboBox)))
            button = next(button for button in message.buttons()
                          if button.text() == ("Aceptar" if accept else "Cancelar"))
            button.click()
    QTimer.singleShot(0, answer)


def _answer_apply_all(application, observed, accept=True):
    def answer():
        message = application.activeModalWidget()
        if message is None:
            QTimer.singleShot(10, answer)
            return
        if isinstance(message, QMessageBox):
            observed.extend((
                message.objectName(),
                message.windowTitle(),
                message.text(),
                message.informativeText(),
                message.icon(),
                {button.text() for button in message.buttons()},
                message.defaultButton().text(),
                message.escapeButton().text(),
            ))
            button = next(button for button in message.buttons()
                          if button.text() == ("Aceptar" if accept else "Cancelar"))
            button.click()
    QTimer.singleShot(0, answer)


def _dismiss_apply_all(application, action):
    def dismiss():
        message = application.activeModalWidget()
        if message is None:
            QTimer.singleShot(10, dismiss)
            return
        if isinstance(message, QMessageBox):
            if action == "escape":
                QTest.keyClick(message, Qt.Key.Key_Escape)
            else:
                message.close()

    QTimer.singleShot(0, dismiss)


def _click_copy_origin(window, channel, boundary, application):
    window.resize(1280, 900)
    window.show()
    application.processEvents()
    row = window.study_view._views[channel]
    QTest.mouseClick(row, Qt.MouseButton.LeftButton,
                    pos=QPoint(round(row._interval_boundary_x(boundary)),
                               round(row._plot_rect().center().y())))


@pytest.mark.parametrize("source_channel", [0, 1])
@pytest.mark.parametrize("accept", [False, True])
def test_mouse_copy_times_changes_only_destination_or_cancels(
    windows, task_tmp, application, monkeypatch, source_channel, accept,
):
    window, storage, path, target = _mouse_copy_window(windows, task_tmp, source_channel)
    before, bytes_before = window._active_annotations, path.read_bytes()
    writes = []
    save = storage.save
    def tracked_save(*values):
        writes.append(values)
        return save(*values)
    monkeypatch.setattr(storage, "save", tracked_save)
    button = window.marker_types_dock.findChild(QPushButton, "copy_interval_limits")
    button.click()
    assert window.marker_types_dock._interval_editor.mode == "copy"
    assert application.activeModalWidget() is None
    observed = []
    _answer_time_copy(application, observed, accept)
    _click_copy_origin(window, source_channel, 2, application)
    assert observed == [{"Aceptar", "Cancelar"}, 0]
    assert window.marker_types_dock._interval_editor.annotation_id == target.annotation_id
    assert window.marker_types_dock._interval_editor.mode == "select"
    if not accept:
        assert window._active_annotations is before
        assert path.read_bytes() == bytes_before
        assert writes == []
        return
    after = window._active_annotations
    assert len(writes) == 1
    assert [a.annotation_id for a in after.state.annotations] == [a.annotation_id for a in before.state.annotations]
    changed = next(a for a in after.state.annotations if a.annotation_id == target.annotation_id)
    assert (changed.type_id, changed.channel_index, changed.start_index, changed.end_exclusive) == (
        target.type_id, target.channel_index, 1, 3,
    )
    for old in before.state.annotations:
        if old is not target:
            assert next(a for a in after.state.annotations if a.annotation_id == old.annotation_id) is old
    loaded = storage.load(str(path))
    assert isinstance(loaded, AnnotationDocument)
    assert len(loaded.state.annotations) == len(before.state.annotations)
    persisted = next(a for a in loaded.state.annotations if a.type_id == target.type_id)
    assert (persisted.channel_index, persisted.start_index, persisted.end_exclusive) == (0, 1, 3)


def test_mouse_copy_times_write_failure_keeps_yaml_render_and_allows_retry(
    windows, task_tmp, application, monkeypatch,
):
    from anotasig.adapters import yaml_annotation_storage
    window, storage, path, target = _mouse_copy_window(windows, task_tmp)
    before, bytes_before = window._active_annotations, path.read_bytes()
    rendered_before = [tuple(row._intervals) for row in window.study_view._views]
    button = window.marker_types_dock.findChild(QPushButton, "copy_interval_limits")
    observed = []
    with monkeypatch.context() as failure:
        def fail_replace(*_args):
            raise OSError("fallo R1 inyectado")
        failure.setattr(yaml_annotation_storage.os, "replace", fail_replace)
        button.click()
        _answer_time_copy(application, observed)
        _click_copy_origin(window, 1, 2, application)
    assert observed
    assert window._active_annotations is before
    assert path.read_bytes() == bytes_before
    assert [tuple(row._intervals) for row in window.study_view._views] == rendered_before
    assert "Error al guardar" in window.statusBar().currentMessage()
    assert button.isEnabled()
    button.click()
    _answer_time_copy(application, observed)
    _click_copy_origin(window, 1, 2, application)
    changed = next(a for a in window._active_annotations.state.annotations if a.annotation_id == target.annotation_id)
    assert (changed.start_index, changed.end_exclusive) == (1, 3)


def test_mouse_copy_times_selects_band_under_target_without_dragging(
    windows, task_tmp, application,
):
    window, _storage, _path, target = _mouse_copy_window(windows, task_tmp, extra_source=True)
    window.marker_types_dock.findChild(QPushButton, "copy_interval_limits").click()
    observed = []
    _answer_time_copy(application, observed)
    _click_copy_origin(window, 0, .5, application)
    assert observed
    changed = next(a for a in window._active_annotations.state.annotations if a.annotation_id == target.annotation_id)
    assert (changed.start_index, changed.end_exclusive) == (0, 2)
    assert window.study_view._views[0]._dragging_interval_endpoint is None


def test_mouse_copy_times_repeated_click_reaches_other_overlapping_source(
    windows, task_tmp, application,
):
    window, _storage, path, target = _mouse_copy_window(windows, task_tmp, source_channel=0, extra_source=True)
    before = path.read_bytes()
    button = window.marker_types_dock.findChild(QPushButton, "copy_interval_limits")
    observed = []
    button.click()
    _answer_time_copy(application, observed, False)
    _click_copy_origin(window, 0, 1.5, application)
    assert path.read_bytes() == before
    button.click()
    _answer_time_copy(application, observed, True)
    _click_copy_origin(window, 0, 1.5, application)
    changed = next(a for a in window._active_annotations.state.annotations if a.annotation_id == target.annotation_id)
    assert (changed.start_index, changed.end_exclusive) == (0, 2)
    assert len(observed) == 4


def test_mouse_copy_times_without_other_intervals_does_not_arm_or_save(windows, task_tmp):
    window, _storage, path, _target = _mouse_copy_window(windows, task_tmp, only_target=True)
    before = path.read_bytes()
    window.marker_types_dock.findChild(QPushButton, "copy_interval_limits").click()
    assert "No hay otro intervalo" in window.statusBar().currentMessage()
    assert window.marker_types_dock._interval_editor.mode == "select"
    assert path.read_bytes() == before


@pytest.mark.parametrize("cancel", ["escape", "toggle", "type", "new", "field", "study"])
def test_mouse_copy_times_cancellation_and_context_changes_never_save(
    windows, task_tmp, application, cancel,
):
    window, _storage, path, _target = _mouse_copy_window(windows, task_tmp)
    before = path.read_bytes()
    panel = window.marker_types_dock
    button = panel.findChild(QPushButton, "copy_interval_limits")
    button.click()
    if cancel == "escape":
        # Punto/fiducial, destino y vacío no se toman como origen ni se mueven.
        _click_copy_origin(window, 0, 2, application)
        _click_copy_origin(window, 0, .5, application)
        _click_copy_origin(window, 1, 0, application)
        assert panel._interval_editor.mode == "copy"
        QTest.keyClick(window.study_view._views[1], Qt.Key.Key_Escape)
    elif cancel == "toggle":
        button.click()
    elif cancel == "type":
        listing = panel.findChild(QListWidget, "marker_type_list")
        listing.setCurrentRow(next(i for i in range(listing.count())
                                  if listing.item(i).data(Qt.ItemDataRole.UserRole) == "source-type"))
    elif cancel == "new":
        panel.findChild(QPushButton, "new_interval").click()
    elif cancel == "field":
        panel.findChild(QLineEdit, "interval_end_seconds").setText("0.5")
    else:
        assert isinstance(window.open_source(str(path.with_suffix(".csv"))), Study)
    assert panel._interval_editor.mode != "copy"
    assert all(row._interval_mode != "copy" for row in window.study_view._views)
    assert not button.isChecked()
    assert "Haz clic" not in panel.findChild(QLabel, "interval_validation").text()
    assert path.read_bytes() == before


@pytest.mark.parametrize("fail_first", [False, True])
def test_apply_selected_interval_to_all_is_atomic_independent_and_logged_once(
    windows, task_tmp, application, monkeypatch, fail_first,
):
    definitions = (MarkerDefinition("interval", MarkerKind.INTERVAL, "Artefacto", 2),)
    source, path = _write_csv_study(task_tmp, "apply-to-all", definitions)
    storage = YamlAnnotationStorage()
    empty = storage.load(str(path))
    source_interval = IntervalAnnotation("source", "interval", 1, 0, 3)
    existing = IntervalAnnotation("existing", "interval", 0, 0, 1)
    document = AnnotationDocument(empty.study_sha256, empty.sampling_rate,
        AnnotationState(channel_count=2, sample_count=3, definitions=definitions,
                        annotations=(source_interval, existing)))
    assert storage.save(str(path), document) is None
    window = windows(storage=storage)
    assert isinstance(window.open_source(str(source)), Study)
    window.show()
    application.processEvents()
    panel = window.marker_types_dock
    button = panel.findChild(QPushButton, "apply_interval_to_all")
    assert not button.isEnabled()
    panel.findChild(QPushButton, "select_interval_mode").click()
    row = window.study_view._views[1]
    QTest.mouseClick(row, Qt.MouseButton.LeftButton,
        pos=QPoint(round(row._interval_boundary_x(1)), round(row._plot_rect().center().y())))
    original = window._active_annotations.state.annotations[0]
    assert panel._interval_editor.annotation_id == original.annotation_id
    assert button.isEnabled()
    before = path.read_bytes()
    active_before = window._active_annotations
    calls = []
    save = storage.save
    def tracked_save(*args):
        calls.append(args)
        return save(*args)
    monkeypatch.setattr(storage, "save", tracked_save)
    observed = []
    _answer_apply_all(application, observed, accept=False)
    button.click()
    assert observed == [
        "confirm_apply_interval_to_all",
        "Aplicar a todos los canales",
        "¿Aplicar el intervalo de tiempo seleccionado a todos los canales?",
        ("Se creará 1 copia independiente en los canales restantes y el "
         "YAML activo se guardará inmediatamente."),
        QMessageBox.Icon.Warning,
        {"Aceptar", "Cancelar"},
        "Cancelar",
        "Cancelar",
    ]
    assert window._active_annotations is active_before
    assert path.read_bytes() == before
    assert calls == []
    if fail_first:
        from anotasig.adapters import yaml_annotation_storage
        with monkeypatch.context() as failure:
            def fail_replace(*_args):
                raise OSError("fallo G10 inyectado")
            failure.setattr(yaml_annotation_storage.os, "replace", fail_replace)
            _answer_apply_all(application, [], accept=True)
            button.click()
        assert window._active_annotations is active_before
        assert path.read_bytes() == before
        assert window.findChild(QPlainTextEdit, "annotation_log").toPlainText() == ""
        assert "Error al guardar" in window.statusBar().currentMessage()
        assert len(calls) == 1
        assert button.isEnabled()
        calls.clear()
    _answer_apply_all(application, [], accept=True)
    button.click()
    assert len(calls) == 1
    active = window._active_annotations
    assert len(active.state.annotations) == 3
    assert active.state.annotations[0] is original
    copy = active.state.annotations[-1]
    assert (copy.channel_index, copy.start_index, copy.end_exclusive) == (0, 0, 3)
    assert copy.annotation_id != original.annotation_id
    assert active.state.annotations[1] is active_before.state.annotations[1]
    assert [len(row._intervals) for row in window.study_view._views] == [2, 1]
    log = window.findChild(QPlainTextEdit, "annotation_log")
    explanation = log.toPlainText()
    assert "independientes" in explanation
    assert window._log_dock.isVisible()
    # Editar la copia de canal 0 desde selección global conserva el original.
    application.processEvents()
    row = window.study_view._views[0]
    QTest.mouseClick(row, Qt.MouseButton.LeftButton,
        pos=QPoint(round(row._interval_boundary_x(2)), round(row._plot_rect().center().y())))
    assert panel._interval_editor.annotation_id == copy.annotation_id
    panel.findChild(QLineEdit, "interval_end_seconds").setText("0.5")
    assert not button.isEnabled()
    panel.findChild(QPushButton, "confirm_interval").click()
    assert window._active_annotations.state.annotations[0] is original
    loaded = storage.load(str(path))
    assert isinstance(loaded, AnnotationDocument)
    assert sorted((a.channel_index, a.start_index, a.end_exclusive) for a in loaded.state.annotations) == [
        (0, 0, 1), (0, 0, 2), (1, 0, 3),
    ]
    _answer_apply_all(application, [], accept=True)
    button.click()
    assert len(window._active_annotations.state.annotations) == 4
    assert log.toPlainText() == explanation
    assert len(calls) == 3


def test_apply_selected_point_event_to_all_reuses_button_confirmation_and_transaction(
    windows, task_tmp, application, monkeypatch,
):
    definitions = (
        MarkerDefinition("event", MarkerKind.POINT_EVENT, "Inicio", 2),
        MarkerDefinition("fid", MarkerKind.FIDUCIAL, "Pico", 3),
    )
    source, path = _write_csv_study(task_tmp, "apply-point-to-all", definitions)
    storage = YamlAnnotationStorage()
    empty = storage.load(str(path))
    document = AnnotationDocument(
        empty.study_sha256,
        empty.sampling_rate,
        AnnotationState(
            channel_count=2,
            sample_count=3,
            definitions=definitions,
            annotations=(
                FiducialAnnotation("source", "event", 1, 2),
                FiducialAnnotation("amplitude", "fid", 0, 1),
            ),
        ),
    )
    assert storage.save(str(path), document) is None
    window = windows(storage=storage)
    assert isinstance(window.open_source(str(source)), Study)
    window.resize(1280, 900)
    window.show()
    application.processEvents()
    panel = window.marker_types_dock
    buttons = panel.findChildren(QPushButton, "apply_interval_to_all")
    assert len(buttons) == 1
    button = buttons[0]
    assert not button.isEnabled()

    row = window.study_view._views[1]
    area = row._plot_rect()
    QTest.mouseClick(
        row,
        Qt.MouseButton.LeftButton,
        pos=QPoint(
            round(row._x(2 / window.study_view._study.fs_hz, area)),
            round(area.center().y()),
        ),
    )
    assert button.isEnabled()
    active_before = window._active_annotations
    original = next(
        value
        for value in active_before.state.annotations
        if isinstance(value, FiducialAnnotation)
        and value.type_id == "event"
        and value.channel_index == 1
        and value.sample_index == 2
    )
    bytes_before = path.read_bytes()
    calls = []
    save = storage.save

    def tracked_save(*args):
        calls.append(args)
        return save(*args)

    monkeypatch.setattr(storage, "save", tracked_save)
    observed = []
    _answer_apply_all(application, observed, accept=False)
    button.click()
    assert observed == [
        "confirm_apply_point_event_to_all",
        "Aplicar a todos los canales",
        "¿Aplicar la marca de tiempo puntual seleccionada a todos los canales?",
        ("Se creará 1 copia independiente en los canales restantes y el "
         "YAML activo se guardará inmediatamente."),
        QMessageBox.Icon.Warning,
        {"Aceptar", "Cancelar"},
        "Cancelar",
        "Cancelar",
    ]
    assert window._active_annotations is active_before
    assert path.read_bytes() == bytes_before
    assert calls == []

    for dismissal in ("escape", "close"):
        _dismiss_apply_all(application, dismissal)
        button.click()
        assert window._active_annotations is active_before
        assert path.read_bytes() == bytes_before
        assert calls == []

    _answer_apply_all(application, [], accept=True)
    button.click()
    assert len(calls) == 1
    active = window._active_annotations
    assert len(active.state.annotations) == 3
    assert active.state.annotations[0] is original
    copied = active.state.annotations[-1]
    assert isinstance(copied, FiducialAnnotation)
    assert (
        copied.type_id,
        copied.channel_index,
        copied.sample_index,
    ) == ("event", 0, 2)
    assert copied.annotation_id != original.annotation_id
    assert [len(row._fiducials) for row in window.study_view._views] == [2, 1]
    loaded = storage.load(str(path))
    assert isinstance(loaded, AnnotationDocument)
    persisted = [
        value
        for value in loaded.state.annotations
        if isinstance(value, FiducialAnnotation) and value.type_id == "event"
    ]
    assert sorted((value.channel_index, value.sample_index) for value in persisted) == [
        (0, 2),
        (1, 2),
    ]
    assert "independientes" in window.findChild(
        QPlainTextEdit, "annotation_log"
    ).toPlainText()

    amplitude_row = window.study_view._views[0]
    amplitude_area = amplitude_row._plot_rect()
    QTest.mouseClick(
        amplitude_row,
        Qt.MouseButton.LeftButton,
        pos=QPoint(
            round(amplitude_row._x(1 / window.study_view._study.fs_hz, amplitude_area)),
            round(amplitude_row._y(
                window.study_view._study.channels[0].samples[1], amplitude_area
            )),
        ),
    )
    assert not button.isEnabled()


class FailingSaveStorage:
    def __init__(self, delegate: YamlAnnotationStorage) -> None:
        self.delegate = delegate
        self.save_calls = 0

    def load(self, path):
        return self.delegate.load(path)

    def save(self, path, document):
        self.save_calls += 1
        return AnnotationStorageError(
            AnnotationStorageErrorKind.WRITE_FAILED,
            path,
            "write_yaml_atomically",
            "Fallo de escritura inyectado.",
        )


class DecoderDouble:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def decode(self, source_file, metadata_input_port):
        self.calls.append((source_file, metadata_input_port))
        return self.result


class ForbiddenMetadata:
    def request(self, request):
        raise AssertionError("La captura de metadatos no debe ser consultada")


def test_create_window_composes_real_yaml_storage_and_visible_accessible_dock(
    application: QApplication,
) -> None:
    window = create_window()
    try:
        assert isinstance(
            window._annotation_application, AnnotationApplicationService
        )
        assert isinstance(
            window._annotation_application._storage, YamlAnnotationStorage
        )
        assert isinstance(
            window._annotation_application._template_storage,
            YamlMarkerDefinitionTemplateStorage,
        )
        assert window._active_annotations is None
        alternative = window.findChild(QAction, "select_alternative_yaml_action")
        assert alternative is not None
        assert alternative.text() == "Seleccionar YAML alternativo…"
        assert not alternative.isEnabled()
        assert window.marker_types_dock.objectName() == "marker_types_dock"
        assert window.marker_types_dock.accessibleName() == "Panel de tipos de marcador"
        assert window.dockWidgetArea(window.marker_types_dock) is (
            Qt.DockWidgetArea.RightDockWidgetArea
        )
        window.show()
        application.processEvents()
        assert window.marker_types_dock.isVisible()
        assert "Sin estudio" in window.marker_types_dock.findChild(
            QLabel, "marker_types_state"
        ).text()
        assert window.marker_types_dock.findChild(
            QPushButton, "import_marker_template"
        ).isEnabled()
        assert not window.marker_types_dock.findChild(
            QPushButton, "export_marker_template"
        ).isEnabled()
    finally:
        window.close()
        window.deleteLater()
        application.processEvents()


def test_finish_editing_pans_without_writing_and_same_type_resumes_draft(
    windows, task_tmp, application, monkeypatch,
):
    definitions = (
        MarkerDefinition("interval", MarkerKind.INTERVAL, "Artefacto", 2),
    )
    source, path = _write_csv_study(task_tmp, "pan-mode", definitions)
    storage = YamlAnnotationStorage()
    window = windows(storage=storage)
    assert isinstance(window.open_source(str(source)), Study)
    window.resize(1280, 900)
    window.show()
    application.processEvents()
    panel = window.marker_types_dock
    start = panel.findChild(QLineEdit, "interval_start_seconds")
    end = panel.findChild(QLineEdit, "interval_end_seconds")
    start.setText("0")
    end.setText("0.5")
    draft = window.study_view._interval_draft
    assert draft is not None
    writes = []
    save = storage.save

    def tracked_save(*args):
        writes.append(args)
        return save(*args)

    monkeypatch.setattr(storage, "save", tracked_save)
    bytes_before = path.read_bytes()
    window.study_view.zoom(True)
    assert window.study_view.visible_range == (1, 2)
    finish = window.study_view.findChild(
        QPushButton, "finish_annotation_editing"
    )
    assert finish is not None and finish.isEnabled()
    QTest.mouseClick(finish, Qt.MouseButton.LeftButton)
    assert not window.study_view.annotation_mode_active
    assert panel._interval_editor.mode == "start"
    assert window.study_view._interval_draft == draft

    row = window.study_view._views[0]
    area = row._plot_rect()
    origin = area.center().toPoint()
    target = QPoint(row.width() + 20, origin.y())
    QTest.mousePress(row, Qt.MouseButton.LeftButton, pos=origin)
    QTest.mouseMove(row, target)
    QTest.mouseRelease(row, Qt.MouseButton.LeftButton, pos=target)
    assert window.study_view.visible_range == (0, 1)

    listing = panel.findChild(QListWidget, "marker_type_list")
    item = listing.currentItem()
    assert item is not None
    QTest.mouseClick(
        listing.viewport(),
        Qt.MouseButton.LeftButton,
        pos=listing.visualItemRect(item).center(),
    )
    assert window.study_view.annotation_mode_active
    assert panel._interval_editor.mode == "start"
    assert window.study_view._interval_draft == draft
    assert writes == []
    assert path.read_bytes() == bytes_before


def test_real_activation_creates_empty_yaml_then_persists_new_type(
    windows, task_tmp: Path,
) -> None:
    source, yaml_path = _write_csv_study(task_tmp, "vacío", None)
    storage = YamlAnnotationStorage()
    window = windows(storage=storage)
    result = window.open_source(str(source))
    assert isinstance(result, Study)
    assert yaml_path.exists()
    assert window._active_annotations is not None
    assert window._active_annotations.path == str(yaml_path)
    assert window._active_annotations.document.state.definitions == ()
    assert window.marker_types_dock.findChild(
        QLabel, "active_annotation_path"
    ).text() == str(yaml_path)
    assert "no contiene tipos" in window.marker_types_dock.findChild(
        QLabel, "marker_types_state"
    ).text()
    assert window.marker_types_dock.findChild(
        QListWidget, "marker_type_list"
    ).count() == 0
    assert storage.load(str(yaml_path)) == window._active_annotations.document

    panel = window.marker_types_dock
    panel.findChild(QPushButton, "new_marker_type").click()
    kind = panel.findChild(QComboBox, "new_marker_kind")
    label = panel.findChild(QPlainTextEdit, "marker_label")
    numeric = panel.findChild(QLineEdit, "marker_numeric_value")
    save = panel.findChild(QPushButton, "save_marker_type")
    kind.setCurrentIndex(kind.findData(MarkerKind.FIDUCIAL))
    label.setPlainText("Pico inicial Ω")
    numeric.setText("7")
    save.click()

    active = window._active_annotations
    assert active is not None
    assert len(active.state.definitions) == 1
    created = active.state.definitions[0]
    assert created.kind is MarkerKind.FIDUCIAL
    assert created.label == "Pico inicial Ω" and created.numeric_value == 7
    assert re.fullmatch(r"t-[0-9a-f]{12}", created.type_id)
    assert storage.load(str(yaml_path)) == active.document
    listing = panel.findChild(QListWidget, "marker_type_list")
    assert listing.count() == 1
    assert listing.currentItem().data(Qt.ItemDataRole.UserRole) == created.type_id
    assert not save.isEnabled()
    assert "creado y guardado" in window.statusBar().currentMessage()

    reopened = windows(storage=storage)
    assert isinstance(reopened.open_source(str(source)), Study)
    assert reopened._active_annotations.state.definitions == (created,)


def test_real_channel_click_persists_exact_fiducial_and_reopens_rendered(
    windows, task_tmp: Path, application: QApplication,
) -> None:
    definitions = (
        MarkerDefinition("interval", MarkerKind.INTERVAL, "Reposo", 0),
        MarkerDefinition("fid", MarkerKind.FIDUCIAL, "Pico", 1),
    )
    source, yaml_path = _write_csv_study(task_tmp, "click-fiducial", definitions)
    storage = YamlAnnotationStorage()
    window = windows(storage=storage)
    assert isinstance(window.open_source(str(source)), Study)
    window.show()
    application.processEvents()
    row = window.study_view._views[1]
    click = row._plot_rect().center().toPoint()
    before = yaml_path.read_bytes()

    # El primer tipo es intervalo: el mismo clic no crea nada.
    QTest.mouseClick(row, Qt.MouseButton.LeftButton, pos=click)
    assert window._active_annotations.state.annotations == ()
    assert yaml_path.read_bytes() == before

    listing = window.marker_types_dock.findChild(QListWidget, "marker_type_list")
    listing.setCurrentRow(1)
    QTest.mouseClick(row, Qt.MouseButton.LeftButton, pos=click)

    active = window._active_annotations
    assert active is not None and len(active.state.annotations) == 1
    created = active.state.annotations[0]
    assert UUID(created.annotation_id).version == 4
    assert (created.type_id, created.channel_index, created.sample_index) == (
        "fid",
        1,
        1,
    )
    persisted = storage.load(str(yaml_path))
    assert isinstance(persisted, AnnotationDocument)
    assert tuple(
        (annotation.type_id, annotation.channel_index, annotation.sample_index)
        for annotation in persisted.state.annotations
        if isinstance(annotation, FiducialAnnotation)
    ) == (("fid", 1, 1),)
    assert tuple(index for _id, index, _color, _style in row._fiducials) == (1,)
    assert "canal 1, muestra 1" in window.statusBar().currentMessage()

    reopened = windows(storage=storage)
    assert isinstance(reopened.open_source(str(source)), Study)
    assert reopened._active_annotations.document == persisted
    assert reopened.study_view._views[0]._fiducials == ()
    assert tuple(
        index
        for _id, index, _color, _style
        in reopened.study_view._views[1]._fiducials
    ) == (1,)


def test_point_event_persists_kind_reopens_as_bar_and_moves_from_full_height(
    windows, task_tmp: Path, application: QApplication,
) -> None:
    definitions = (
        MarkerDefinition(
            "event",
            MarkerKind.POINT_EVENT,
            "Inicio de estímulo",
            2,
        ),
    )
    source, yaml_path = _write_csv_study(task_tmp, "point-event", definitions)
    storage = YamlAnnotationStorage()
    window = windows(storage=storage)
    assert isinstance(window.open_source(str(source)), Study)
    window.show()
    application.processEvents()
    row = window.study_view._views[0]
    area = row._plot_rect()
    initial = QPoint(
        round(row._x(1 / 4.0, area)),
        round(area.center().y()),
    )

    QTest.mouseClick(row, Qt.MouseButton.LeftButton, pos=initial)

    active = window._active_annotations
    assert active is not None
    assert active.state.definitions[0].kind is MarkerKind.POINT_EVENT
    annotation = active.state.annotations[0]
    assert isinstance(annotation, FiducialAnnotation)
    assert annotation.sample_index == 1
    assert row._fiducials[0][3] is True

    top_of_bar = QPoint(round(row._x(1 / 4.0, area)), round(area.top() + 4))
    destination = QPoint(round(row._x(2 / 4.0, area)), round(area.top() + 4))
    QTest.mousePress(row, Qt.MouseButton.LeftButton, pos=top_of_bar)
    QTest.mouseMove(row, destination)
    QTest.mouseRelease(row, Qt.MouseButton.LeftButton, pos=destination)

    moved = window._active_annotations
    assert moved is not None
    assert moved.state.annotations[0].sample_index == 2
    assert "Evento temporal puntual movido y guardado" in (
        window.statusBar().currentMessage()
    )
    persisted = storage.load(str(yaml_path))
    assert isinstance(persisted, AnnotationDocument)
    assert persisted.state.definitions[0].kind is MarkerKind.POINT_EVENT
    assert persisted.state.annotations[0].sample_index == 2

    reopened = windows(storage=storage)
    assert isinstance(reopened.open_source(str(source)), Study)
    assert reopened.study_view._views[0]._fiducials[0][1:] == (
        2,
        row._fiducials[0][2],
        True,
    )


def test_interval_click_text_overlap_drag_confirm_and_reopen(
    windows, task_tmp: Path, application: QApplication,
) -> None:
    definitions = (
        MarkerDefinition("interval", MarkerKind.INTERVAL, "Artefacto", 2),
    )
    source, yaml_path = _write_csv_study(task_tmp, "interval-flow", definitions)
    storage = YamlAnnotationStorage()
    window = windows(storage=storage)
    assert isinstance(window.open_source(str(source)), Study)
    window.show()
    application.processEvents()
    panel = window.marker_types_dock
    row = window.study_view._views[0]
    area = row._plot_rect()
    start = panel.findChild(QLineEdit, "interval_start_seconds")
    end = panel.findChild(QLineEdit, "interval_end_seconds")
    confirm = panel.findChild(QPushButton, "confirm_interval")

    QTest.mouseClick(
        row,
        Qt.MouseButton.LeftButton,
        pos=QPoint(round(area.left()), round(area.center().y())),
    )
    assert row._interval_draft[:2] == (0, None)
    assert panel._interval_editor.mode == "end"
    assert panel.findChild(QPushButton, "select_interval_end").isChecked()
    QTest.mouseClick(
        row,
        Qt.MouseButton.LeftButton,
        pos=QPoint(round(row._x(1 / 4.0, area)), round(area.center().y())),
    )
    assert (start.text(), end.text()) == ("0.0", "0.25")
    assert row._interval_draft[:2] == (0, 1)
    end.setText("0.5")
    assert row._interval_draft[:2] == (0, 2)
    assert window._active_annotations is not None
    assert window._active_annotations.state.annotations == ()
    confirm.click()

    first_active = window._active_annotations
    assert first_active is not None
    first = first_active.state.annotations[0]
    assert isinstance(first, IntervalAnnotation)
    assert (first.channel_index, first.start_index, first.end_exclusive) == (0, 0, 2)

    panel.findChild(QPushButton, "new_interval").click()
    start.setText("0.25")
    end.setText("0.75")
    assert row._interval_draft[:2] == (1, 3)
    assert len(window._active_annotations.state.annotations) == 1
    confirm.click()
    active = window._active_annotations
    assert active is not None
    assert [
        (value.start_index, value.end_exclusive)
        for value in active.state.annotations
        if isinstance(value, IntervalAnnotation)
    ] == [(0, 2), (1, 3)]
    assert len(row._intervals) == 2

    panel.findChild(QPushButton, "select_interval_mode").click()
    overlap = QPoint(
        round(
            (
                row._interval_boundary_x(1)
                + row._interval_boundary_x(2)
            )
            / 2
        ),
        round(area.center().y()),
    )
    QTest.mouseClick(row, Qt.MouseButton.LeftButton, pos=overlap)
    assert panel._interval_editor.annotation_id == first.annotation_id

    QTest.mouseClick(end, Qt.MouseButton.LeftButton)
    end.selectAll()
    QTest.keyClicks(end, "0.75")
    assert row._interval_draft[:2] == (0, 3)
    unchanged_before_escape = next(
        value
        for value in window._active_annotations.state.annotations
        if value.annotation_id == first.annotation_id
    )
    assert unchanged_before_escape.end_exclusive == 2

    QTest.keyClick(end, Qt.Key.Key_Escape)
    application.processEvents()
    assert panel._interval_editor.mode == "select"
    assert (start.text(), end.text()) == ("0.0", "0.5")
    assert row._interval_draft is None
    assert next(
        value
        for value in window._active_annotations.state.annotations
        if value.annotation_id == first.annotation_id
    ).end_exclusive == 2

    source_boundary = QPoint(
        round(row._interval_boundary_x(2)),
        round(area.center().y()),
    )
    destination = QPoint(round(area.right()), round(area.center().y()))
    QTest.mousePress(row, Qt.MouseButton.LeftButton, pos=source_boundary)
    assert panel._interval_editor.mode == "end"
    assert panel.findChild(QPushButton, "select_interval_end").isChecked()
    QTest.mouseMove(row, destination)
    assert row._effective_interval_draft()[:2] == (0, 3)
    unchanged = next(
        value
        for value in window._active_annotations.state.annotations
        if value.annotation_id == first.annotation_id
    )
    assert unchanged.end_exclusive == 2
    QTest.keyClick(row, Qt.Key.Key_Escape)
    application.processEvents()
    assert panel._interval_editor.mode == "select"
    assert row._dragging_interval_endpoint is None
    assert row._interval_draft is None
    QTest.mouseRelease(row, Qt.MouseButton.LeftButton, pos=destination)
    assert end.text() == "0.5"
    assert next(
        value
        for value in window._active_annotations.state.annotations
        if value.annotation_id == first.annotation_id
    ).end_exclusive == 2

    QTest.mousePress(row, Qt.MouseButton.LeftButton, pos=source_boundary)
    QTest.mouseMove(row, destination)
    QTest.mouseRelease(row, Qt.MouseButton.LeftButton, pos=destination)
    assert panel._interval_editor.mode == "end"
    assert end.text() == "0.75"
    confirm.click()

    updated = window._active_annotations
    assert updated is not None
    first_updated = next(
        value
        for value in updated.state.annotations
        if value.annotation_id == first.annotation_id
    )
    assert isinstance(first_updated, IntervalAnnotation)
    assert (first_updated.start_index, first_updated.end_exclusive) == (0, 3)
    persisted = storage.load(str(yaml_path))
    assert isinstance(persisted, AnnotationDocument)
    assert len(persisted.state.annotations) == 2

    reopened = windows(storage=storage)
    assert isinstance(reopened.open_source(str(source)), Study)
    assert len(reopened.study_view._views[0]._intervals) == 2


def test_new_interval_visible_drag_updates_draft_and_persists_only_on_confirm(
    windows, task_tmp: Path, application: QApplication,
) -> None:
    definitions = (
        MarkerDefinition("interval", MarkerKind.INTERVAL, "Artefacto", 2),
    )
    source, yaml_path = _write_csv_study(
        task_tmp, "interval-visible-drag", definitions
    )
    storage = YamlAnnotationStorage()
    window = windows(storage=storage)
    assert isinstance(window.open_source(str(source)), Study)
    window.show()
    application.processEvents()
    panel = window.marker_types_dock
    row = window.study_view._views[0]
    area = row._plot_rect()
    start = panel.findChild(QLineEdit, "interval_start_seconds")
    end = panel.findChild(QLineEdit, "interval_end_seconds")
    confirm = panel.findChild(QPushButton, "confirm_interval")
    before = yaml_path.read_bytes()
    origin = QPoint(round(area.left()), round(area.center().y()))
    target = QPoint(round(area.right()), round(area.center().y()))

    QTest.mousePress(row, Qt.MouseButton.LeftButton, pos=origin)
    QTest.mouseMove(row, target)

    assert row._effective_interval_draft()[:2] == (0, 3)
    assert window.study_view.visible_range == (0, 2)
    assert window._active_annotations is not None
    assert window._active_annotations.state.annotations == ()
    assert yaml_path.read_bytes() == before

    QTest.mouseRelease(row, Qt.MouseButton.LeftButton, pos=target)
    application.processEvents()

    assert (start.text(), end.text()) == ("0.0", "0.75")
    assert panel._interval_editor.mode == "end"
    assert confirm.isEnabled()
    assert window._active_annotations.state.annotations == ()
    assert yaml_path.read_bytes() == before

    confirm.click()

    active = window._active_annotations
    assert active is not None
    assert len(active.state.annotations) == 1
    interval = active.state.annotations[0]
    assert isinstance(interval, IntervalAnnotation)
    assert (interval.channel_index, interval.start_index, interval.end_exclusive) == (
        0,
        0,
        3,
    )
    persisted = storage.load(str(yaml_path))
    assert isinstance(persisted, AnnotationDocument)
    persisted_interval = persisted.state.annotations[0]
    assert isinstance(persisted_interval, IntervalAnnotation)
    assert (
        persisted_interval.type_id,
        persisted_interval.channel_index,
        persisted_interval.start_index,
        persisted_interval.end_exclusive,
    ) == ("interval", 0, 0, 3)


@pytest.mark.parametrize("direction", [-1, 1])
def test_new_interval_autoscroll_updates_all_channels_and_saves_once_on_confirm(
    windows, task_tmp, application, monkeypatch, direction,
):
    source = task_tmp / "autoscroll.csv"
    source.write_text("".join(f"{i % 11},{i % 13}\n" for i in range(101)), encoding="utf-8")
    source.with_suffix(".hea").write_text(
        "# anotasig-csv-hea 1\nanotasig 2 10.0 101\n", encoding="utf-8"
    )
    path = source.with_suffix(".yaml")
    storage = YamlAnnotationStorage()
    document = AnnotationDocument(
        sha256(source.read_bytes()).hexdigest(), 10.0,
        AnnotationState(
            channel_count=2, sample_count=101,
            definitions=(MarkerDefinition("interval", MarkerKind.INTERVAL, "Artefacto", 2),),
            annotations=(),
        ),
    )
    assert storage.save(str(path), document) is None
    window = windows(storage=storage)
    window.open_source(str(source))
    window.show()
    application.processEvents()
    window.study_view.set_visible_range(30, 50)
    row = window.study_view._views[0]
    area = row._plot_rect()
    y = round(area.center().y())
    middle = QPoint(round(area.center().x()), y)
    outside = QPoint(row.width() + 30 if direction > 0 else -30, y)
    saved = []
    original_save = storage.save
    def tracked_save(path, updated):
        saved.append(updated)
        return original_save(path, updated)
    monkeypatch.setattr(storage, "save", tracked_save)
    before = path.read_bytes()
    QTest.mousePress(row, Qt.MouseButton.LeftButton, pos=middle)
    QTest.mouseMove(row, outside)
    for _ in range(100):
        row._autoscroll_interval()
    expected_range = (80, 100) if direction > 0 else (0, 20)
    expected_boundaries = (40, 101) if direction > 0 else (0, 40)
    assert window.study_view.visible_range == expected_range
    assert all(item.visible_range == expected_range for item in window.study_view._views)
    assert window._active_annotations.state.annotations == ()
    assert saved == []
    assert path.read_bytes() == before
    QTest.mouseRelease(row, Qt.MouseButton.LeftButton, pos=outside)
    assert saved == []
    assert path.read_bytes() == before
    confirm = window.marker_types_dock.findChild(QPushButton, "confirm_interval")
    assert confirm.isEnabled()
    confirm.click()
    assert len(saved) == 1
    persisted = storage.load(str(path))
    assert isinstance(persisted, AnnotationDocument)
    assert len(persisted.state.annotations) == 1
    interval = persisted.state.annotations[0]
    assert (interval.start_index, interval.end_exclusive) == expected_boundaries
    assert interval.channel_index == 0
    assert all(item.visible_range == expected_range for item in window.study_view._views)


@pytest.mark.parametrize("gesture", ["new", "start", "end"])
def test_main_window_routes_drag_and_autoscroll_for_creation_and_existing_edges(
    windows, task_tmp, application, monkeypatch, gesture,
):
    source = task_tmp / "window-route.csv"
    source.write_text("".join(f"{i % 11},{i % 13}\n" for i in range(101)), encoding="utf-8")
    source.with_suffix(".hea").write_text(
        "# anotasig-csv-hea 1\nanotasig 2 10.0 101\n", encoding="utf-8"
    )
    path = source.with_suffix(".yaml")
    storage = YamlAnnotationStorage()
    initial = () if gesture == "new" else (IntervalAnnotation("existing", "interval", 0, 35, 45),)
    document = AnnotationDocument(
        sha256(source.read_bytes()).hexdigest(), 10.0,
        AnnotationState(
            channel_count=2, sample_count=101,
            definitions=(MarkerDefinition("interval", MarkerKind.INTERVAL, "Artefacto", 2),),
            annotations=initial,
        ),
    )
    assert storage.save(str(path), document) is None
    window = windows(storage=storage)
    window.open_source(str(source))
    window.show()
    application.processEvents()
    window.study_view.set_visible_range(30, 50)
    row = window.study_view._views[0]
    area = row._plot_rect()
    y = round(area.center().y())
    surface = window.windowHandle()
    if gesture != "new":
        window.marker_types_dock.findChild(QPushButton, "select_interval_mode").click()
        middle = QPoint(round(row._interval_boundary_x(40)), y)
        QTest.mouseClick(surface, Qt.MouseButton.LeftButton, pos=row.mapTo(window, middle))
        assert row._selected_interval_id is not None
    origin_index = 40 if gesture == "new" else 35 if gesture == "start" else 45
    origin = QPoint(round(row._interval_boundary_x(origin_index)), y)
    outside = QPoint(-20 if gesture == "start" else row.width()+20, y)
    writes = []
    original_save = storage.save
    def tracked_save(path, updated):
        writes.append(updated)
        return original_save(path, updated)
    monkeypatch.setattr(storage, "save", tracked_save)
    before = path.read_bytes()
    QTest.mousePress(surface, Qt.MouseButton.LeftButton, pos=row.mapTo(window, origin))
    QTest.mouseMove(surface, row.mapTo(window, outside))
    assert row._interval_autoscroll_timer.isActive()
    QTest.qWait(160)
    after = window.study_view.visible_range
    if gesture == "start":
        assert after[0] < 30
    else:
        assert after[0] > 30
    assert all(item.visible_range == after for item in window.study_view._views)
    draft = row._effective_interval_draft()[:2]
    if gesture == "start":
        assert draft[1] == 45
    else:
        assert draft[0] == (origin_index if gesture == "new" else 35)
    assert writes == []
    assert path.read_bytes() == before
    QTest.mouseRelease(surface, Qt.MouseButton.LeftButton, pos=row.mapTo(window, outside))
    assert not row._interval_autoscroll_timer.isActive()
    assert writes == []
    assert path.read_bytes() == before
    confirm = window.marker_types_dock.findChild(QPushButton, "confirm_interval")
    assert confirm.isEnabled()
    confirm.click()
    assert len(writes) == 1
    loaded = storage.load(str(path))
    assert isinstance(loaded, AnnotationDocument)
    assert len(loaded.state.annotations) == 1
    interval = loaded.state.annotations[0]
    assert (interval.start_index, interval.end_exclusive) == draft


@pytest.mark.parametrize("endpoint", ["start", "end"])
@pytest.mark.parametrize("finish", ["confirm", "cancel"])
def test_existing_interval_can_resume_draft_edge_drag_after_release_without_confirm(
    windows, task_tmp, application, monkeypatch, endpoint, finish,
):
    source = task_tmp / "resume-interval.csv"
    source.write_text("".join(f"{i % 11},{i % 13}\n" for i in range(201)), encoding="utf-8")
    source.with_suffix(".hea").write_text(
        "# anotasig-csv-hea 1\nanotasig 2 10.0 201\n", encoding="utf-8"
    )
    path = source.with_suffix(".yaml")
    storage = YamlAnnotationStorage()
    document = AnnotationDocument(
        sha256(source.read_bytes()).hexdigest(), 10.0,
        AnnotationState(
            channel_count=2, sample_count=201,
            definitions=(MarkerDefinition("interval", MarkerKind.INTERVAL, "Artefacto", 2),),
            annotations=(IntervalAnnotation("existing", "interval", 0, 60, 80),),
        ),
    )
    assert storage.save(str(path), document) is None
    window = windows(storage=storage)
    window.open_source(str(source))
    window.show()
    application.processEvents()
    window.study_view.set_visible_range(50, 90)
    panel = window.marker_types_dock
    row = window.study_view._views[0]
    area = row._plot_rect()
    y = round(area.center().y())
    surface = window.windowHandle()
    panel.findChild(QPushButton, "select_interval_mode").click()
    QTest.mouseClick(surface, Qt.MouseButton.LeftButton, pos=row.mapTo(window, QPoint(round(row._interval_boundary_x(70)), y)))
    selected_id = row._selected_interval_id
    assert selected_id is not None
    before = path.read_bytes()
    writes = []
    original_save = storage.save
    def tracked_save(path, updated):
        writes.append(updated)
        return original_save(path, updated)
    monkeypatch.setattr(storage, "save", tracked_save)
    draft = (60, 80)
    boundary_position = 0 if endpoint == "start" else 1
    for gesture in range(2):
        origin = QPoint(round(row._interval_boundary_x(draft[boundary_position])), y)
        outside = QPoint(-20 if endpoint == "start" else row.width()+20, y)
        previous_range = window.study_view.visible_range
        QTest.mousePress(surface, Qt.MouseButton.LeftButton, pos=row.mapTo(window, origin))
        assert row._dragging_interval_endpoint == endpoint, (
            f"gesto {gesture + 1}: no se reconoce el extremo provisional {draft}"
        )
        QTest.mouseMove(surface, row.mapTo(window, outside))
        assert row._interval_autoscroll_timer.isActive()
        QTest.qWait(160)
        current_range = window.study_view.visible_range
        if endpoint == "start":
            assert current_range[0] < previous_range[0]
        else:
            assert current_range[0] > previous_range[0]
        assert all(item.visible_range == current_range for item in window.study_view._views)
        draft = row._effective_interval_draft()[:2]
        assert draft[1 - boundary_position] == (80 if endpoint == "start" else 60)
        assert writes == []
        assert path.read_bytes() == before
        QTest.mouseRelease(surface, Qt.MouseButton.LeftButton, pos=row.mapTo(window, outside))
        assert row._selected_interval_id == selected_id
        assert not row._interval_autoscroll_timer.isActive()
        assert row._effective_interval_draft()[:2] == draft
        assert writes == []
        assert path.read_bytes() == before

    if finish == "confirm":
        panel.findChild(QPushButton, "confirm_interval").click()
        assert len(writes) == 1
        loaded = storage.load(str(path))
        assert isinstance(loaded, AnnotationDocument)
        assert len(loaded.state.annotations) == 1
        value = loaded.state.annotations[0]
        assert (value.start_index, value.end_exclusive) == draft
    else:
        QTest.keyClick(surface, Qt.Key.Key_Escape)
        assert panel._interval_editor.mode == "select"
        assert row._interval_draft is None
        assert writes == []
        assert path.read_bytes() == before
        value = window._active_annotations.state.annotations[0]
        assert (value.start_index, value.end_exclusive) == (60, 80)


def test_changing_interval_type_cancels_autoscroll_and_does_not_save(
    windows, task_tmp, application,
):
    source, path = _write_csv_study(task_tmp, "change-type-during-drag", (
        MarkerDefinition("first", MarkerKind.INTERVAL, "Primero", 1),
        MarkerDefinition("second", MarkerKind.INTERVAL, "Segundo", 2),
    ))
    window = windows(storage=YamlAnnotationStorage())
    window.open_source(str(source))
    window.show()
    application.processEvents()
    window.study_view.set_visible_range(0, 1)
    row = window.study_view._views[0]
    area = row._plot_rect()
    middle = QPoint(round(area.center().x()), round(area.center().y()))
    outside = QPoint(row.width() + 20, middle.y())
    before = path.read_bytes()
    QTest.mousePress(row, Qt.MouseButton.LeftButton, pos=middle)
    QTest.mouseMove(row, outside)
    assert row._interval_autoscroll_timer.isActive()
    listing = window.marker_types_dock.findChild(QListWidget, "marker_type_list")
    listing.setCurrentRow(1)
    assert not row._interval_autoscroll_timer.isActive()
    assert row._new_interval_drag_anchor is None
    QTest.mouseRelease(row, Qt.MouseButton.LeftButton, pos=middle)
    assert path.read_bytes() == before
    assert window._active_annotations.state.annotations == ()


def test_cancelled_interval_can_select_another_channel_without_persisting(
    windows, task_tmp: Path, application: QApplication,
) -> None:
    definitions = (
        MarkerDefinition("interval", MarkerKind.INTERVAL, "Artefacto", 2),
    )
    source, yaml_path = _write_csv_study(
        task_tmp, "interval-cross-channel", definitions
    )
    storage = YamlAnnotationStorage()
    initial = storage.load(str(yaml_path))
    assert isinstance(initial, AnnotationDocument)
    document = AnnotationDocument(
        study_sha256=initial.study_sha256,
        sampling_rate=initial.sampling_rate,
        state=AnnotationState(
            channel_count=2,
            sample_count=3,
            definitions=definitions,
            annotations=(
                IntervalAnnotation("int-0", "interval", 0, 0, 2),
                IntervalAnnotation("int-1", "interval", 1, 1, 3),
            ),
        ),
    )
    assert storage.save(str(yaml_path), document) is None
    before = yaml_path.read_bytes()
    window = windows(storage=storage)
    assert isinstance(window.open_source(str(source)), Study)
    window.show()
    application.processEvents()
    assert window._active_annotations is not None
    confirmed_before = window._active_annotations.state.annotations
    first_id = next(
        value.annotation_id
        for value in confirmed_before
        if isinstance(value, IntervalAnnotation) and value.channel_index == 0
    )
    second_id = next(
        value.annotation_id
        for value in confirmed_before
        if isinstance(value, IntervalAnnotation) and value.channel_index == 1
    )
    panel = window.marker_types_dock
    rows = window.study_view._views
    end = panel.findChild(QLineEdit, "interval_end_seconds")
    channel = panel.findChild(QComboBox, "interval_channel")

    panel.findChild(QPushButton, "select_interval_mode").click()
    first_position = QPoint(
        round(rows[0]._interval_boundary_x(1)),
        round(rows[0]._plot_rect().center().y()),
    )
    QTest.mouseClick(rows[0], Qt.MouseButton.LeftButton, pos=first_position)
    assert panel._interval_editor.annotation_id == first_id

    QTest.mouseClick(end, Qt.MouseButton.LeftButton)
    end.selectAll()
    QTest.keyClicks(end, "0.75")
    QTest.keyClick(end, Qt.Key.Key_Escape)
    application.processEvents()

    assert panel._interval_editor.mode == "select"
    assert all(row._interval_mode == "select" for row in rows)
    second_position = QPoint(
        round(rows[1]._interval_boundary_x(2)),
        round(rows[1]._plot_rect().center().y()),
    )
    QTest.mouseClick(rows[1], Qt.MouseButton.LeftButton, pos=second_position)
    application.processEvents()

    assert panel._interval_editor.annotation_id == second_id
    assert channel.currentIndex() == 1
    assert yaml_path.read_bytes() == before
    assert window._active_annotations is not None
    assert window._active_annotations.state.annotations == confirmed_before

    QTest.mouseClick(end, Qt.MouseButton.LeftButton)
    application.processEvents()
    assert rows[0]._interval_mode is None
    assert rows[1]._interval_mode == "end"


def test_delete_interval_blocks_pending_edit_then_persists_and_reopens(
    windows, task_tmp: Path, application: QApplication, monkeypatch,
) -> None:
    definitions = (
        MarkerDefinition("interval", MarkerKind.INTERVAL, "Artefacto", 2),
    )
    source, yaml_path = _write_csv_study(
        task_tmp, "delete-interval", definitions
    )
    storage = YamlAnnotationStorage()
    initial = storage.load(str(yaml_path))
    assert isinstance(initial, AnnotationDocument)
    document = AnnotationDocument(
        initial.study_sha256,
        initial.sampling_rate,
        AnnotationState(
            channel_count=2,
            sample_count=3,
            definitions=definitions,
            annotations=(
                IntervalAnnotation("int-1", "interval", 0, 0, 2),
            ),
        ),
    )
    assert storage.save(str(yaml_path), document) is None
    before = yaml_path.read_bytes()
    window = windows(storage=storage)
    assert isinstance(window.open_source(str(source)), Study)
    window.show()
    application.processEvents()
    active = window._active_annotations
    assert active is not None
    interval = active.state.annotations[0]
    assert isinstance(interval, IntervalAnnotation)
    annotation_id = interval.annotation_id
    window._edit_interval(annotation_id)
    row = window.study_view._views[0]
    writes: list[AnnotationDocument] = []
    original_save = storage.save

    def tracked_save(path, updated):
        writes.append(updated)
        return original_save(path, updated)

    monkeypatch.setattr(storage, "save", tracked_save)
    window.marker_types_dock.activate_interval_endpoint("end")

    QTest.keyClick(row, Qt.Key.Key_Delete)

    assert writes == []
    assert window._active_annotations is active
    assert yaml_path.read_bytes() == before
    assert row._intervals[0][0] == annotation_id
    assert window.study_view._selected_interval_id == annotation_id
    assert "confirma los límites pendientes" in (
        window.statusBar().currentMessage()
    )

    window.marker_types_dock.cancel_interval_edit()
    QTest.keyClick(row, Qt.Key.Key_Delete)

    assert len(writes) == 1
    deleted = window._active_annotations
    assert deleted is not None and deleted.state.annotations == ()
    persisted = storage.load(str(yaml_path))
    assert isinstance(persisted, AnnotationDocument)
    assert persisted.state.annotations == ()
    assert yaml_path.read_bytes() != before
    assert row._intervals == ()
    assert window.study_view._selected_interval_id is None
    assert window.marker_types_dock._interval_editor.annotation_id is None
    assert window.marker_types_dock._interval_editor.mode == "select"
    assert "Intervalo eliminado y guardado" in (
        window.statusBar().currentMessage()
    )

    reopened = windows(storage=storage)
    assert isinstance(reopened.open_source(str(source)), Study)
    assert reopened._active_annotations.state.annotations == ()
    assert reopened.study_view._views[0]._intervals == ()


def test_delete_interval_write_failure_keeps_active_selection_editor_and_yaml(
    windows, task_tmp: Path, application: QApplication,
) -> None:
    definitions = (
        MarkerDefinition("interval", MarkerKind.INTERVAL, "Artefacto", 2),
    )
    source, yaml_path = _write_csv_study(
        task_tmp, "delete-interval-failure", definitions
    )
    storage = YamlAnnotationStorage()
    initial = storage.load(str(yaml_path))
    assert isinstance(initial, AnnotationDocument)
    document = AnnotationDocument(
        initial.study_sha256,
        initial.sampling_rate,
        AnnotationState(
            channel_count=2,
            sample_count=3,
            definitions=definitions,
            annotations=(
                IntervalAnnotation("int-1", "interval", 0, 0, 2),
            ),
        ),
    )
    assert storage.save(str(yaml_path), document) is None
    window = windows(storage=storage)
    assert isinstance(window.open_source(str(source)), Study)
    window.show()
    application.processEvents()
    active = window._active_annotations
    assert active is not None
    interval = active.state.annotations[0]
    assert isinstance(interval, IntervalAnnotation)
    annotation_id = interval.annotation_id
    window._edit_interval(annotation_id)
    row = window.study_view._views[0]
    before = yaml_path.read_bytes()
    failing = FailingSaveStorage(storage)
    window._annotation_application._storage = failing

    QTest.keyClick(row, Qt.Key.Key_Delete)

    assert failing.save_calls == 1
    assert window._active_annotations is active
    assert yaml_path.read_bytes() == before
    assert row._intervals[0][0] == annotation_id
    assert window.study_view._selected_interval_id == annotation_id
    assert window.marker_types_dock._interval_editor.annotation_id == annotation_id
    assert "Error al guardar intervalo" in window.statusBar().currentMessage()


def test_successful_delete_requires_another_explicit_selection_before_next_delete(
    windows, task_tmp: Path, application: QApplication, monkeypatch,
) -> None:
    definitions = (
        MarkerDefinition("interval", MarkerKind.INTERVAL, "Artefacto", 2),
        MarkerDefinition("fiducial", MarkerKind.FIDUCIAL, "Pico", 3),
    )
    source, yaml_path = _write_csv_study(
        task_tmp, "delete-consumes-selection", definitions
    )
    storage = YamlAnnotationStorage()
    initial = storage.load(str(yaml_path))
    assert isinstance(initial, AnnotationDocument)
    document = AnnotationDocument(
        initial.study_sha256,
        initial.sampling_rate,
        AnnotationState(
            channel_count=2,
            sample_count=3,
            definitions=definitions,
            annotations=(
                IntervalAnnotation("interval", "interval", 0, 0, 2),
                FiducialAnnotation("fiducial", "fiducial", 0, 2),
            ),
        ),
    )
    assert storage.save(str(yaml_path), document) is None
    window = windows(storage=storage)
    assert isinstance(window.open_source(str(source)), Study)
    window.show()
    application.processEvents()
    active = window._active_annotations
    assert active is not None
    interval = next(
        value
        for value in active.state.annotations
        if isinstance(value, IntervalAnnotation)
    )
    fiducial = next(
        value
        for value in active.state.annotations
        if isinstance(value, FiducialAnnotation)
    )
    row = window.study_view._views[0]
    window._edit_interval(interval.annotation_id)
    window.study_view._select_fiducial(fiducial.annotation_id)
    writes: list[AnnotationDocument] = []
    original_save = storage.save

    def tracked_save(path, updated):
        writes.append(updated)
        return original_save(path, updated)

    monkeypatch.setattr(storage, "save", tracked_save)

    QTest.keyClick(row, Qt.Key.Key_Delete)

    after_point = window._active_annotations
    assert after_point is not None
    assert len(writes) == 1
    assert after_point.state.annotations == (interval,)
    assert window.study_view._selected_fiducial_id is None
    assert window.study_view._selected_interval_id is None
    assert row._selected_fiducial_id is None
    assert row._selected_interval_id is None

    QTest.keyClick(row, Qt.Key.Key_Delete)

    assert len(writes) == 1
    assert window._active_annotations is after_point
    assert storage.load(str(yaml_path)).state.annotations == (interval,)

    window.study_view._select_interval(interval.annotation_id)
    QTest.keyClick(row, Qt.Key.Key_Delete)

    assert len(writes) == 2
    assert window._active_annotations.state.annotations == ()
    assert storage.load(str(yaml_path)).state.annotations == ()


def test_fiducial_write_failure_keeps_yaml_active_and_render_unchanged(
    windows, task_tmp: Path, application: QApplication,
) -> None:
    definitions = (MarkerDefinition("fid", MarkerKind.FIDUCIAL, "Pico", 1),)
    source, yaml_path = _write_csv_study(task_tmp, "fiducial-failure", definitions)
    storage = YamlAnnotationStorage()
    failing = FailingSaveStorage(storage)
    window = windows(storage=failing)
    assert isinstance(window.open_source(str(source)), Study)
    window.show()
    application.processEvents()
    active = window._active_annotations
    before = yaml_path.read_bytes()
    row = window.study_view._views[0]

    QTest.mouseClick(
        row,
        Qt.MouseButton.LeftButton,
        pos=row._plot_rect().center().toPoint(),
    )

    assert failing.save_calls == 1
    assert window._active_annotations is active
    assert yaml_path.read_bytes() == before
    assert row._fiducials == ()
    assert "Error al guardar fiducial" in window.statusBar().currentMessage()


def test_drag_move_and_delete_fiducial_persist_then_reopen(
    windows, task_tmp: Path, application: QApplication,
) -> None:
    definitions = (MarkerDefinition("fid", MarkerKind.FIDUCIAL, "Pico", 1),)
    source, yaml_path = _write_csv_study(task_tmp, "move-delete", definitions)
    storage = YamlAnnotationStorage()
    window = windows(storage=storage)
    assert isinstance(window.open_source(str(source)), Study)
    window.show()
    application.processEvents()
    row = window.study_view._views[0]
    area = row._plot_rect()
    source_point = QPoint(
        round(row._x(1 / 4.0, area)),
        round(row._y(3.0, area)),
    )
    target_point = QPoint(
        round(row._x(2 / 4.0, area)),
        round(row._y(5.0, area)),
    )

    QTest.mouseClick(row, Qt.MouseButton.LeftButton, pos=source_point)
    created = window._active_annotations
    assert created is not None
    annotation_id = created.state.annotations[0].annotation_id
    QTest.mousePress(row, Qt.MouseButton.LeftButton, pos=source_point)
    QTest.mouseMove(row, target_point)
    QTest.mouseRelease(row, Qt.MouseButton.LeftButton, pos=target_point)

    moved = window._active_annotations
    assert moved is not None
    assert moved.state.annotations[0].annotation_id == annotation_id
    assert moved.state.annotations[0].sample_index == 2
    assert storage.load(str(yaml_path)).state.annotations[0].sample_index == 2
    assert window.study_view._selected_fiducial_id == annotation_id
    assert "Fiducial movido y guardado" in window.statusBar().currentMessage()

    QTest.keyClick(row, Qt.Key.Key_Delete)
    deleted = window._active_annotations
    assert deleted is not None and deleted.state.annotations == ()
    assert storage.load(str(yaml_path)).state.annotations == ()
    assert window.study_view._selected_fiducial_id is None
    assert row._fiducials == ()
    assert "Fiducial eliminado y guardado" in window.statusBar().currentMessage()

    reopened = windows(storage=storage)
    assert isinstance(reopened.open_source(str(source)), Study)
    assert reopened._active_annotations.state.annotations == ()
    assert reopened.study_view._views[0]._fiducials == ()


def test_delete_failure_keeps_selected_fiducial_yaml_and_render(
    windows, task_tmp: Path, application: QApplication,
) -> None:
    definitions = (MarkerDefinition("fid", MarkerKind.FIDUCIAL, "Pico", 1),)
    source, yaml_path = _write_csv_study(task_tmp, "delete-failure", definitions)
    storage = YamlAnnotationStorage()
    window = windows(storage=storage)
    assert isinstance(window.open_source(str(source)), Study)
    window.show()
    application.processEvents()
    row = window.study_view._views[0]
    area = row._plot_rect()
    point = QPoint(
        round(row._x(1 / 4.0, area)),
        round(row._y(3.0, area)),
    )
    QTest.mouseClick(row, Qt.MouseButton.LeftButton, pos=point)
    active = window._active_annotations
    assert active is not None
    annotation_id = active.state.annotations[0].annotation_id
    QTest.mouseClick(row, Qt.MouseButton.LeftButton, pos=point)
    before = yaml_path.read_bytes()
    failing = FailingSaveStorage(storage)
    window._annotation_application._storage = failing

    QTest.keyClick(row, Qt.Key.Key_Delete)

    assert failing.save_calls == 1
    assert window._active_annotations is active
    assert yaml_path.read_bytes() == before
    assert row._fiducials[0][0] == annotation_id
    assert window.study_view._selected_fiducial_id == annotation_id
    assert "Error al guardar borrado de fiducial" in (
        window.statusBar().currentMessage()
    )


def test_real_template_export_import_rejects_existing_target_without_merge(
    windows, task_tmp: Path, monkeypatch,
) -> None:
    definitions = (
        MarkerDefinition("t-0123456789ab", MarkerKind.FIDUCIAL, "Pico Ω", 7),
        MarkerDefinition("interval-long", MarkerKind.INTERVAL, "Reposo", -2.5),
    )
    source, yaml_path = _write_csv_study(task_tmp, "template-source", definitions)
    storage = YamlAnnotationStorage()
    document = storage.load(str(yaml_path))
    assert isinstance(document, AnnotationDocument)
    with_mark = AnnotationDocument(
        document.study_sha256,
        document.sampling_rate,
        AnnotationState(
            channel_count=document.n_channels,
            sample_count=document.n_samples,
            definitions=definitions,
            annotations=(FiducialAnnotation("mark-1", definitions[0].type_id, 0, 1),),
        ),
    )
    assert storage.save(str(yaml_path), with_mark) is None

    target_source, target_yaml = _write_csv_study(
        task_tmp, "template-target", None
    )
    template_path = task_tmp / "catalog.template.yaml"
    window = windows(storage=storage)
    assert isinstance(window.open_source(str(source)), Study)

    monkeypatch.setattr(
        QFileDialog,
        "getSaveFileName",
        lambda *_: (str(template_path), "YAML"),
    )
    window.marker_types_dock.findChild(
        QPushButton, "export_marker_template"
    ).click()
    template_text = template_path.read_text(encoding="utf-8")
    assert "annotations" not in template_text
    assert "study_sha256" not in template_text
    assert YamlMarkerDefinitionTemplateStorage().load(str(template_path)) == (
        MarkerDefinitionTemplate(definitions)
    )
    persisted = storage.load(str(yaml_path))
    assert isinstance(persisted, AnnotationDocument)
    assert tuple(
        (annotation.type_id, annotation.channel_index, annotation.sample_index)
        for annotation in persisted.state.annotations
        if isinstance(annotation, FiducialAnnotation)
    ) == ((definitions[0].type_id, 0, 1),)

    selections = iter(
        ((str(target_source), "CSV"), (str(template_path), "YAML"))
    )
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: next(selections))
    window.marker_types_dock.findChild(
        QPushButton, "import_marker_template"
    ).click()

    imported = window._active_annotations
    assert imported is not None and imported.path == str(target_yaml)
    assert imported.state.definitions == definitions
    assert imported.state.annotations == ()
    assert storage.load(str(target_yaml)) == imported.document
    assert "Plantilla importada" in window.statusBar().currentMessage()
    assert window.marker_types_dock.findChild(
        QListWidget, "marker_type_list"
    ).count() == 2

    target_bytes = target_yaml.read_bytes()
    previous_study = window.study_view._study
    previous_active = window._active_annotations
    rejected = window.open_source(str(target_source), str(template_path))
    assert isinstance(rejected, MarkerDefinitionTemplateImportFailure)
    assert target_yaml.read_bytes() == target_bytes
    assert window._active_annotations is previous_active
    assert window.study_view._study is previous_study
    assert "no fusiona ni reemplaza" in window.statusBar().currentMessage()


def test_template_dialog_cancellation_never_decodes_or_creates_yaml(
    windows, task_tmp: Path, monkeypatch,
) -> None:
    source, yaml_path = _write_csv_study(task_tmp, "cancel-template", None)
    decoder = DecoderDouble(_study(str(source)))
    window = windows(OpenStudy({".csv": decoder}), storage=YamlAnnotationStorage())
    button = window.marker_types_dock.findChild(
        QPushButton, "import_marker_template"
    )

    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: ("", ""))
    button.click()
    assert decoder.calls == [] and not yaml_path.exists()

    selections = iter(((str(source), "CSV"), ("", "")))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: next(selections))
    button.click()
    assert decoder.calls == [] and not yaml_path.exists()


def test_alternative_yaml_action_replaces_without_merge_rolls_back_and_returns(
    windows, task_tmp: Path, monkeypatch,
) -> None:
    definitions_a = (
        MarkerDefinition("a-interval", MarkerKind.INTERVAL, "Intervalo A", 1),
        MarkerDefinition("a-fiducial", MarkerKind.FIDUCIAL, "Pico A", 2),
    )
    source, default_path = _write_csv_study(
        task_tmp, "alternative-active", definitions_a
    )
    storage = YamlAnnotationStorage()
    default_document = storage.load(str(default_path))
    assert isinstance(default_document, AnnotationDocument)
    default_document = AnnotationDocument(
        default_document.study_sha256,
        default_document.sampling_rate,
        AnnotationState(
            channel_count=2,
            sample_count=3,
            definitions=definitions_a,
            annotations=(
                IntervalAnnotation("interval-a", "a-interval", 0, 0, 2),
                FiducialAnnotation("fiducial-a", "a-fiducial", 1, 1),
            ),
        ),
    )
    assert storage.save(str(default_path), default_document) is None
    default_document = storage.load(str(default_path))
    assert isinstance(default_document, AnnotationDocument)
    definitions_b = (
        MarkerDefinition("b-point", MarkerKind.POINT_EVENT, "Evento B", 7),
        MarkerDefinition("b-interval", MarkerKind.INTERVAL, "Intervalo B", 8),
    )
    alternative_path = task_tmp / "alternative-b.yaml"
    alternative_document = AnnotationDocument(
        default_document.study_sha256,
        default_document.sampling_rate,
        AnnotationState(
            channel_count=2,
            sample_count=3,
            definitions=definitions_b,
            annotations=(
                FiducialAnnotation("point-b", "b-point", 0, 2),
                IntervalAnnotation("interval-b", "b-interval", 1, 1, 3),
            ),
        ),
    )
    assert storage.save(str(alternative_path), alternative_document) is None
    alternative_document = storage.load(str(alternative_path))
    assert isinstance(alternative_document, AnnotationDocument)
    default_bytes = default_path.read_bytes()
    alternative_bytes = alternative_path.read_bytes()

    window = windows(storage=storage)
    opened = window.open_source(str(source))
    assert isinstance(opened, Study)
    action = window.findChild(QAction, "select_alternative_yaml_action")
    assert action is not None and action.isEnabled()
    original_active = window._active_annotations
    original_annotations = window.study_view._annotations
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: ("", ""))
    action.trigger()
    assert window._active_annotations is original_active
    assert window.study_view._annotations is original_annotations

    monkeypatch.setattr(
        QFileDialog,
        "getOpenFileName",
        lambda *_: (str(alternative_path), "YAML"),
    )
    action.trigger()

    active_b = window._active_annotations
    assert active_b is not None and active_b.path == str(alternative_path)
    assert active_b.document == alternative_document
    assert window._active_study is opened
    assert window.study_view._study is opened
    assert window.study_view._annotations == alternative_document.state.annotations
    assert set(window.study_view._marker_color_by_type) >= {
        "b-point", "b-interval"
    }
    assert window.marker_types_dock.findChild(
        QLabel, "active_annotation_path"
    ).text() == str(alternative_path)
    listing = window.marker_types_dock.findChild(QListWidget, "marker_type_list")
    assert [listing.item(row).text() for row in range(listing.count())] == [
        "Evento B", "Intervalo B"
    ]
    assert default_path.read_bytes() == default_bytes
    assert alternative_path.read_bytes() == alternative_bytes
    assert "YAML alternativo activo" in window.statusBar().currentMessage()

    listing.setCurrentRow(0)
    label = window.marker_types_dock.findChild(QPlainTextEdit, "marker_label")
    label.setPlainText("Evento B modificado")
    window.marker_types_dock.findChild(QPushButton, "save_marker_type").click()
    modified_alternative_bytes = alternative_path.read_bytes()
    assert modified_alternative_bytes != alternative_bytes
    assert default_path.read_bytes() == default_bytes

    invalid_path = task_tmp / "wrong-study.yaml"
    invalid_document = AnnotationDocument(
        "0" * 64,
        default_document.sampling_rate,
        alternative_document.state,
    )
    assert storage.save(str(invalid_path), invalid_document) is None
    invalid_bytes = invalid_path.read_bytes()
    active_before_failure = window._active_annotations
    annotations_before_failure = window.study_view._annotations
    panel_definitions_before_failure = window.marker_types_dock._definitions
    failed = window._activate_alternative_yaml(str(invalid_path))

    assert isinstance(failed, ActiveAnnotationFailure)
    assert failed.active is active_before_failure
    assert window._active_annotations is active_before_failure
    assert window.study_view._annotations is annotations_before_failure
    assert window.marker_types_dock._definitions is panel_definitions_before_failure
    assert invalid_path.read_bytes() == invalid_bytes
    assert alternative_path.read_bytes() == modified_alternative_bytes
    assert default_path.read_bytes() == default_bytes
    assert "No se activó" in window.statusBar().currentMessage()

    returned = window._activate_alternative_yaml(str(default_path))
    assert isinstance(returned, ActiveAnnotations)
    assert window._active_annotations is returned
    assert returned.path == str(default_path)
    assert returned.document == default_document
    assert window.study_view._annotations == default_document.state.annotations
    assert set(window.study_view._marker_color_by_type) >= {
        "a-interval", "a-fiducial"
    }
    assert [listing.item(row).text() for row in range(listing.count())] == [
        "Intervalo A", "Pico A"
    ]
    assert default_path.read_bytes() == default_bytes
    assert alternative_path.read_bytes() == modified_alternative_bytes

def test_real_yaml_edit_reload_reopen_replace_and_activation_failure_is_transactional(
    windows, task_tmp: Path,
) -> None:
    definitions = (
        MarkerDefinition("reposo", MarkerKind.INTERVAL, "Reposo", 0),
        MarkerDefinition("pico", MarkerKind.FIDUCIAL, "Pico", 1),
    )
    source, yaml_path = _write_csv_study(task_tmp, "primero", definitions)
    storage = YamlAnnotationStorage()
    inactive = task_tmp / "inactivo.yaml"
    initial_document = storage.load(str(yaml_path))
    assert isinstance(initial_document, AnnotationDocument)
    assert storage.save(str(inactive), initial_document) is None
    inactive_bytes = inactive.read_bytes()
    initial_bytes = yaml_path.read_bytes()

    window = windows(storage=storage)
    opened = window.open_source(str(source))
    assert isinstance(opened, Study)
    first_active = window._active_annotations
    assert first_active is not None and first_active.path == str(yaml_path)
    listing = window.marker_types_dock.findChild(QListWidget, "marker_type_list")
    label = window.marker_types_dock.findChild(QPlainTextEdit, "marker_label")
    numeric = window.marker_types_dock.findChild(QLineEdit, "marker_numeric_value")
    save = window.marker_types_dock.findChild(QPushButton, "save_marker_type")
    listing.setCurrentRow(1)
    label.setPlainText("Pico Ω\nsegunda línea")
    numeric.setText("-2.5e1")
    assert save.isEnabled()
    save.click()

    confirmed = window._active_annotations
    assert confirmed is not None and confirmed is not first_active
    assert confirmed.document.state.definitions[1] == MarkerDefinition(
        "pico", MarkerKind.FIDUCIAL, "Pico Ω\nsegunda línea", -25.0
    )
    assert yaml_path.read_bytes() != initial_bytes
    assert inactive.read_bytes() == inactive_bytes
    assert storage.load(str(yaml_path)) == confirmed.document
    assert not save.isEnabled()
    assert "actualizado y guardado" in window.statusBar().currentMessage()

    reopened = windows(storage=storage)
    assert isinstance(reopened.open_source(str(source)), Study)
    assert reopened._active_annotations.document == confirmed.document
    assert reopened.marker_types_dock.findChild(
        QPlainTextEdit, "marker_label"
    ).toPlainText() == "Reposo"
    reopened.marker_types_dock.findChild(
        QListWidget, "marker_type_list"
    ).setCurrentRow(1)
    assert reopened.marker_types_dock.findChild(
        QPlainTextEdit, "marker_label"
    ).toPlainText() == "Pico Ω\nsegunda línea"

    replacement_definition = (
        MarkerDefinition("artefacto", MarkerKind.INTERVAL, "Artefacto", 99),
    )
    replacement_source, _replacement_yaml = _write_csv_study(
        task_tmp, "segundo", replacement_definition
    )
    assert isinstance(window.open_source(str(replacement_source)), Study)
    assert listing.count() == 1
    assert listing.item(0).data(Qt.ItemDataRole.UserRole) == "artefacto"
    assert window._active_annotations.document.state.definitions == replacement_definition

    invalid_source, invalid_yaml = _write_csv_study(task_tmp, "inválido", None)
    invalid_yaml.write_text("esto: no es el esquema G02\n", encoding="utf-8")
    previous_study = window.study_view._study
    previous_content = window.study_view._scroll.widget()
    previous_rows = window.study_view._views
    previous_active = window._active_annotations
    previous_path = window.marker_types_dock.findChild(
        QLabel, "active_annotation_path"
    ).text()
    previous_items = [listing.item(row).text() for row in range(listing.count())]
    previous_label = label.toPlainText()
    failure = window.open_source(str(invalid_source))
    assert isinstance(failure, ActiveAnnotationFailure)
    assert window.study_view._study is previous_study
    assert window.study_view._scroll.widget() is previous_content
    assert window.study_view._views is previous_rows
    assert window._active_annotations is previous_active
    assert window.marker_types_dock.findChild(
        QLabel, "active_annotation_path"
    ).text() == previous_path
    assert [listing.item(row).text() for row in range(listing.count())] == previous_items
    assert label.toPlainText() == previous_label
    message = window.statusBar().currentMessage()
    assert failure.error.operation in message and failure.error.message in message
    assert inactive.read_bytes() == inactive_bytes
    assert not [path for path in task_tmp.iterdir() if ".tmp" in path.name]


def test_rejection_and_write_failure_keep_active_bytes_and_pending_editor(
    windows, task_tmp: Path,
) -> None:
    definitions = (
        MarkerDefinition("reposo", MarkerKind.INTERVAL, "Reposo", 0),
        MarkerDefinition("pico", MarkerKind.FIDUCIAL, "Pico", 1),
    )
    source, yaml_path = _write_csv_study(task_tmp, "rechazos", definitions)
    storage = YamlAnnotationStorage()
    window = windows(storage=storage)
    assert isinstance(window.open_source(str(source)), Study)
    listing = window.marker_types_dock.findChild(QListWidget, "marker_type_list")
    label = window.marker_types_dock.findChild(QPlainTextEdit, "marker_label")
    numeric = window.marker_types_dock.findChild(QLineEdit, "marker_numeric_value")
    save = window.marker_types_dock.findChild(QPushButton, "save_marker_type")
    error = window.marker_types_dock.findChild(QLabel, "marker_types_error")
    active_before = window._active_annotations
    bytes_before = yaml_path.read_bytes()

    window.marker_types_dock.findChild(QPushButton, "new_marker_type").click()
    create_kind = window.marker_types_dock.findChild(QComboBox, "new_marker_kind")
    create_kind.setCurrentIndex(create_kind.findData(MarkerKind.INTERVAL))
    label.setPlainText("Reposo")
    numeric.setText("5")
    save.click()
    assert window._active_annotations is active_before
    assert yaml_path.read_bytes() == bytes_before
    assert label.toPlainText() == "Reposo" and numeric.text() == "5"
    assert create_kind.currentData() is MarkerKind.INTERVAL
    assert save.isEnabled() and save.text() == "Crear tipo"
    assert "duplicate_label" in error.text()
    assert "Alta de tipo rechazada" in window.statusBar().currentMessage()
    window.marker_types_dock.findChild(
        QPushButton, "cancel_new_marker_type"
    ).click()

    listing.setCurrentRow(1)
    label.setPlainText("Reposo")
    numeric.setText("5")
    save.click()
    assert window._active_annotations is active_before
    assert yaml_path.read_bytes() == bytes_before
    assert label.toPlainText() == "Reposo" and numeric.text() == "5"
    assert save.isEnabled()
    assert "duplicate_label" in error.text()
    assert "rechazado" in window.statusBar().currentMessage()

    failing_storage = FailingSaveStorage(storage)
    failed_window = windows(storage=failing_storage)
    assert isinstance(failed_window.open_source(str(source)), Study)
    failed_listing = failed_window.marker_types_dock.findChild(
        QListWidget, "marker_type_list"
    )
    failed_listing.setCurrentRow(1)
    failed_label = failed_window.marker_types_dock.findChild(
        QPlainTextEdit, "marker_label"
    )
    failed_numeric = failed_window.marker_types_dock.findChild(
        QLineEdit, "marker_numeric_value"
    )
    failed_save = failed_window.marker_types_dock.findChild(
        QPushButton, "save_marker_type"
    )
    failed_error = failed_window.marker_types_dock.findChild(
        QLabel, "marker_types_error"
    )
    failed_active = failed_window._active_annotations
    failed_label.setPlainText("Pico pendiente")
    failed_numeric.setText("8.5")
    failed_save.click()
    assert failing_storage.save_calls == 1
    assert failed_window._active_annotations is failed_active
    assert yaml_path.read_bytes() == bytes_before
    assert failed_label.toPlainText() == "Pico pendiente"
    assert failed_numeric.text() == "8.5" and failed_save.isEnabled()
    assert "write_yaml_atomically" in failed_error.text()
    assert "Error al guardar" in failed_window.statusBar().currentMessage()


def test_render_failure_after_prepare_keeps_core_active_and_panel(
    windows, task_tmp: Path, monkeypatch,
) -> None:
    first_definition = (
        MarkerDefinition("first", MarkerKind.FIDUCIAL, "Primero", 1),
    )
    first_source, _first_yaml = _write_csv_study(
        task_tmp, "render-first", first_definition
    )
    second_source, second_yaml = _write_csv_study(
        task_tmp,
        "render-second",
        (MarkerDefinition("second", MarkerKind.INTERVAL, "Segundo", 2),),
    )
    storage = YamlAnnotationStorage()
    window = windows(storage=storage)
    assert isinstance(window.open_source(str(first_source)), Study)
    previous = window._active_annotations
    listing = window.marker_types_dock.findChild(QListWidget, "marker_type_list")
    previous_items = [listing.item(row).text() for row in range(listing.count())]

    monkeypatch.setattr(
        window.study_view,
        "set_study",
        lambda _study: (_ for _ in ()).throw(ValueError("render inyectado")),
    )
    failed = window.open_source(str(second_source))

    assert isinstance(failed, DecodeError)
    assert window._active_annotations is previous
    assert window._annotation_application.active is previous
    assert [listing.item(row).text() for row in range(listing.count())] == previous_items
    assert isinstance(storage.load(str(second_yaml)), AnnotationDocument)


def _with_dialog(application, operation, action):
    """Ejecutar interacción dentro del loop modal, con timeout y errores recuperables."""
    errors = []
    watchdog = QTimer()
    watchdog.setSingleShot(True)

    def timeout():
        errors.append("Timeout del diálogo")
        modal = application.activeModalWidget()
        if isinstance(modal, QDialog):
            modal.reject()

    def interact():
        modal = application.activeModalWidget()
        try:
            assert isinstance(modal, SamplingRateDialog)
            action(modal)
        except Exception as error:
            errors.append(repr(error))
            if isinstance(modal, QDialog):
                modal.reject()

    watchdog.timeout.connect(timeout)
    watchdog.start(5000)
    QTimer.singleShot(0, interact)
    try:
        result = operation()
    finally:
        watchdog.stop()
    assert not errors
    return result


def test_open_action_runs_exact_route_through_use_case_decoder_and_original_view(
    windows, application, monkeypatch,
):
    source = "./datos relativos/Señal elegida.CSV"
    study = _study(source)
    decoder = DecoderDouble(study)
    port = ForbiddenMetadata()
    window = windows(OpenStudy({".csv": decoder}), port)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (source, "CSV"))
    window.show()
    action = window.findChild(QAction, "open_source_action")
    assert action is not None
    action.trigger()
    application.processEvents()

    assert decoder.calls == [(source, port)]
    assert window.study_view._study is study
    assert tuple(row._channel for row in window.study_view._views) == study.channels
    assert all(row._channel.samples is channel.samples
               for row, channel in zip(window.study_view._views, study.channels))
    assert all(row._time_ticks()[-1] == 0.5 for row in window.study_view._views)
    assert "Abierto:" in window.statusBar().currentMessage()
    assert source in window.statusBar().currentMessage()
    replacement = _study("second.csv", fs=8)
    decoder.result = replacement
    assert window.open_source("second.csv") is replacement
    assert window.study_view._study is replacement


def test_csv_channel_names_reach_signal_rows_and_interval_selector(
    windows, task_tmp,
):
    definitions = (MarkerDefinition("interval", MarkerKind.INTERVAL, "Reposo", 0),)
    source, _yaml_path = _write_csv_study(task_tmp, "named-channels", definitions)
    source.with_suffix(".hea").write_text(
        "# anotasig-csv-hea 1\n"
        "anotasig 2 4.0 3\n"
        "named-channels.csv csv:0 mV ECG\n"
        "named-channels.csv csv:1 mV EMG\n",
        encoding="utf-8",
    )
    window = windows(storage=YamlAnnotationStorage())

    study = window.open_source(str(source))

    assert isinstance(study, Study)
    assert tuple(channel.name for channel in study.channels) == ("ECG", "EMG")
    assert [
        window.findChild(QLabel, f"channel_label_{index}").text()
        for index in range(2)
    ] == ["ECG", "EMG"]
    selector = window.findChild(QComboBox, "interval_channel")
    assert [selector.itemText(index) for index in range(2)] == ["ECG", "EMG"]
    assert [selector.itemData(index) for index in range(2)] == [0, 1]


def test_csv_replacements_are_reported_only_in_log_with_channel_and_zero_based_indices(
    windows, task_tmp, application,
):
    source = task_tmp / "faltantes.csv"
    source.write_text("1,\n3,2\nNaN,4\n", encoding="utf-8")
    source.with_suffix(".hea").write_text(
        "# anotasig-csv-hea 1\nanotasig 2 4.0 3\n", encoding="utf-8"
    )
    window = windows(storage=YamlAnnotationStorage())
    window.show()

    study = window.open_source(str(source))
    application.processEvents()

    assert isinstance(study, Study)
    assert tuple(channel.samples for channel in study.channels) == (
        (1.0, 3.0, 3.0), (4.0, 2.0, 4.0),
    )
    log = window.findChild(QPlainTextEdit, "annotation_log")
    lines = log.toPlainText().splitlines()
    assert len(lines) == 2
    assert str(source) in lines[0] and "Canal 1" in lines[0]
    assert "índices base cero: 2" in lines[0] and "máximo 3.0" in lines[0]
    assert str(source) in lines[1] and "Canal 2" in lines[1]
    assert "índices base cero: 0" in lines[1] and "máximo 4.0" in lines[1]
    assert window._log_dock.isVisible()
    assert "Aviso" not in window.statusBar().currentMessage()
    yaml_text = source.with_suffix(".yaml").read_text(encoding="utf-8")
    assert all(token not in yaml_text for token in (
        "replaced_sample_indices", "warnings", "faltantes",
    ))


def test_channel_visibility_dialog_requires_one_and_keeps_canonical_indices(
    application,
):
    dialog = ChannelVisibilityDialog(("ECG", None, "RESP"), (1,))
    try:
        checks = dialog.findChildren(QCheckBox)
        assert [check.text() for check in checks] == [
            "ECG", "Canal 2 · índice 1", "RESP",
        ]
        assert [check.isChecked() for check in checks] == [False, True, False]
        checks[1].setChecked(False)
        dialog.accept()
        assert dialog.result() == QDialog.DialogCode.Rejected
        assert "al menos un canal" in dialog.findChild(
            QLabel, "channel_visibility_validation"
        ).text()
        checks[2].setChecked(True)
        dialog.accept()
        assert dialog.result() == QDialog.DialogCode.Accepted
        assert dialog.selected_indices == (2,)
    finally:
        dialog.deleteLater()
        application.processEvents()


def test_view_menu_persists_filters_reopens_and_rolls_back_on_write_failure(
    windows, task_tmp, application, monkeypatch,
):
    source, yaml_path = _write_csv_study(task_tmp, "visible-channels", None)
    source.with_suffix(".hea").write_text(
        "# anotasig-csv-hea 1\n"
        "anotasig 2 4.0 3\n"
        "visible-channels.csv csv:0 mV ECG\n"
        "visible-channels.csv csv:1 mV EMG\n",
        encoding="utf-8",
    )
    storage = YamlAnnotationStorage()
    window = windows(storage=storage)
    window.show()
    assert isinstance(window.open_source(str(source)), Study)
    assert window._active_annotations.document.visible_channel_indices == (0, 1)
    assert "visible_channel_indices:\n  - 0\n  - 1\n" in yaml_path.read_text(
        encoding="utf-8"
    )
    action = window.findChild(QAction, "select_visible_channels_action")
    assert action is not None and action.isEnabled()
    view_menu = window.findChild(QMenu, "view_menu")
    assert action in view_menu.actions()

    def choose_second_channel():
        dialog = application.activeModalWidget()
        assert isinstance(dialog, ChannelVisibilityDialog)
        checks = dialog.findChildren(QCheckBox)
        checks[0].setChecked(False)
        dialog.findChild(QDialogButtonBox).button(
            QDialogButtonBox.StandardButton.Ok
        ).click()

    QTimer.singleShot(0, choose_second_channel)
    action.trigger()

    assert window._active_annotations.document.visible_channel_indices == (1,)
    assert window.study_view.visible_channel_indices == (1,)
    assert not window.findChild(QLabel, "channel_label_0").isVisible()
    assert window.findChild(QLabel, "channel_label_1").isVisible()
    loaded = storage.load(str(yaml_path))
    assert loaded.visible_channel_indices == (1,)
    assert "visible_channel_indices:\n  - 1\n" in yaml_path.read_text(
        encoding="utf-8"
    )

    assert isinstance(window.open_source(str(source)), Study)
    assert window.study_view.visible_channel_indices == (1,)
    before = yaml_path.read_bytes()
    active = window._active_annotations
    monkeypatch.setattr(
        storage,
        "save",
        lambda path, document: AnnotationStorageError(
            AnnotationStorageErrorKind.WRITE_FAILED,
            path,
            "write_yaml_atomically",
            "Fallo inyectado.",
        ),
    )

    failed = window._update_visible_channels((0,))

    assert isinstance(failed, AnnotationTransactionFailure)
    assert window._active_annotations is active
    assert window.study_view.visible_channel_indices == (1,)
    assert yaml_path.read_bytes() == before


@pytest.mark.parametrize("kind", list(DecodeErrorKind))
def test_error_or_cancel_keeps_previous_study_widgets_scroll_and_reports_context(windows, kind):
    source = "./señal.csv"
    error = DecodeError(kind, source, "read_test", "Causa esperada")
    window = windows(OpenStudy({".csv": DecoderDouble(error)}))
    previous = _study()
    window.study_view.set_study(previous)
    content = window.study_view._scroll.widget()
    rows = window.study_view._views

    assert window.open_source(source) is error
    assert window.study_view._study is previous
    assert window.study_view._scroll.widget() is content
    assert window.study_view._views is rows
    message = window.statusBar().currentMessage()
    assert source in message and "read_test" in message and "Causa esperada" in message
    assert ("Apertura cancelada" in message) is (kind is DecodeErrorKind.CANCELLED)
    assert "Abierto:" not in message


def test_unknown_format_and_file_dialog_cancel_preserve_previous(windows, monkeypatch):
    decoder = DecoderDouble(None)
    window = windows(OpenStudy({".csv": decoder}))
    previous = _study()
    window.study_view.set_study(previous)
    result = window.open_source("./fuente.xyz")
    assert isinstance(result, DecodeError) and result.operation == "select_decoder"
    assert window.study_view._study is previous
    message = window.statusBar().currentMessage()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: ("", ""))
    window.findChild(QAction, "open_source_action").trigger()
    assert decoder.calls == []
    assert window.study_view._study is previous
    assert window.statusBar().currentMessage() == message


def test_unexpected_exceptions_and_invalid_decoder_result_are_not_hidden(windows):
    class BrokenDecoder:
        def decode(self, source_file, metadata_input_port):
            raise RuntimeError("unexpected bug")

    window = windows(OpenStudy({".csv": BrokenDecoder()}))
    previous = _study()
    window.study_view.set_study(previous)
    with pytest.raises(RuntimeError, match="unexpected bug"):
        window.open_source("source.csv")
    assert window.study_view._study is previous
    invalid = windows(OpenStudy({".csv": DecoderDouble(None)}))
    with pytest.raises(TypeError, match="Study o DecodeError"):
        invalid.open_source("source.csv")


@pytest.mark.parametrize("fs", [1e-320, 10**400])
def test_known_qt_numeric_limits_are_reported_without_losing_previous_view(windows, fs):
    decoder = DecoderDouble(_study(fs=fs))
    window = windows(OpenStudy({".csv": decoder}))
    previous = _study()
    window.study_view.set_study(previous)
    result = window.open_source("source.csv")
    assert isinstance(result, DecodeError)
    assert result.kind is DecodeErrorKind.UNAVAILABLE
    assert result.operation == "render_study"
    assert window.study_view._study is previous
    assert "vista Qt" in window.statusBar().currentMessage()


@pytest.mark.parametrize("token", ["", "0", "-1", "nan", "inf", "1e9999", "1 2", "1,5"])
def test_invalid_sampling_rate_stays_open_without_success(application, token):
    dialog = SamplingRateDialog(MetadataRequest("source.csv", "capture_csv_sampling_rate",
                                               CsvDimensions(6, 7680)))
    try:
        assert dialog._input.text() == ""
        dialog.show()
        application.processEvents()
        dialog._input.setText(token)
        dialog.accept()
        assert dialog.isVisible()
        assert dialog.result() == QDialog.DialogCode.Rejected
        assert dialog.sampling_rate is None
        assert "positiva y finita" in dialog._validation.text()
    finally:
        dialog.close()
        dialog.deleteLater()
        application.processEvents()


def test_invalid_sampling_rate_resizes_dialog_to_show_complete_message(application):
    dialog = SamplingRateDialog(MetadataRequest(
        "source.csv", "capture_csv_sampling_rate", CsvDimensions(6, 7680),
    ))
    try:
        dialog.show()
        application.processEvents()
        dialog._input.setText("0")

        dialog.accept()
        application.processEvents()

        available_height = dialog._validation.contentsRect().height()
        required_height = dialog._validation.heightForWidth(
            dialog._validation.contentsRect().width()
        )
        assert required_height > 0
        assert available_height >= required_height
        assert dialog.height() >= dialog.sizeHint().height()
        assert dialog.isVisible()
        assert dialog.sampling_rate is None
    finally:
        dialog.close()
        dialog.deleteLater()
        application.processEvents()


def test_sampling_rate_dialog_describes_hea_as_associated(application):
    dialog = SamplingRateDialog(MetadataRequest(
        "source.csv", "capture_csv_sampling_rate", CsvDimensions(1, 3),
    ))
    try:
        labels = " ".join(label.text() for label in dialog.findChildren(QLabel))
        assert "archivo .hea asociado" in labels
        assert "archivo .hea vecino" not in labels
    finally:
        dialog.deleteLater()
        application.processEvents()


@pytest.mark.parametrize("token,expected", [("2.56e2", 256.0), (".125", .125),
                                          ("1e-200", 1e-200), ("1" + "0" * 400, 10**400)])
def test_sampling_rate_has_no_artificial_decimals_or_maximum(application, token, expected):
    dialog = SamplingRateDialog(MetadataRequest("source.csv", "capture_csv_sampling_rate",
                                               CsvDimensions(1, 3)))
    try:
        dialog._input.setText(token)
        dialog.accept()
        assert dialog.result() == QDialog.DialogCode.Accepted
        assert dialog.sampling_rate == CsvSamplingRate(expected)
    finally:
        dialog.deleteLater()
        application.processEvents()


def test_real_csv_missing_hea_validates_dialog_persists_and_reloads_without_prompt(
    windows, application, task_tmp, monkeypatch,
):
    source = task_tmp / "Señal sin cabecera.csv"
    shutil.copyfile(DATA / "test_B.csv", source)
    window = windows()
    observations = []

    def enter_frequency(dialog):
        assert dialog._request.payload == CsvDimensions(6, 7680)
        assert dialog._request.source_file == str(source)
        assert dialog._input.text() == ""
        dialog._input.setText("0")
        dialog.accept()
        observations.append(dialog.isVisible() and dialog.sampling_rate is None
                            and not source.with_suffix(".hea").exists())
        dialog._input.setText("2.56e2")
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()

    first = _with_dialog(application, lambda: window.open_source(str(source)), enter_frequency)
    assert observations == [True]
    assert isinstance(first, Study)
    assert (first.channel_count, first.sample_count, first.fs_hz) == (6, 7680, 256)
    assert first.file_sha256 == sha256(source.read_bytes()).hexdigest()
    assert window.study_view._study is first
    assert source.with_suffix(".hea").read_text() == (
        "# anotasig-csv-hea 1\nanotasig 6 256.0 7680\n"
    )
    monkeypatch.setattr(window, "_metadata_input_port", ForbiddenMetadata())
    second = window.open_source(str(source))
    assert isinstance(second, Study)
    assert second.file_sha256 == first.file_sha256
    assert second.channels == first.channels
    assert window.study_view._study is second


def test_real_dialog_cancel_does_not_create_hea_or_replace_previous(windows, application, task_tmp):
    source = task_tmp / "cancel.csv"
    source.write_text("1,2\n3,4\n", encoding="utf-8")
    window = windows()
    previous = _study()
    window.study_view.set_study(previous)
    result = _with_dialog(application, lambda: window.open_source(str(source)), lambda dialog: dialog.reject())
    assert isinstance(result, DecodeError) and result.kind is DecodeErrorKind.CANCELLED
    assert window.study_view._study is previous
    assert not source.with_suffix(".hea").exists()
    assert list(task_tmp.iterdir()) == [source]


def test_metadata_port_cancel_is_typed_inside_real_modal_event_loop(application):
    request = MetadataRequest("source.csv", "capture_csv_sampling_rate", CsvDimensions(1, 2))
    result = _with_dialog(application, lambda: QtMetadataInputPort().request(request),
                          lambda dialog: dialog.reject())
    assert result.kind.value == "cancelled"


def test_csv_inspection_precedes_metadata_and_hea_errors_preserve_previous(windows, task_tmp):
    source = task_tmp / "invalid.csv"
    source.write_text("invalid CSV\n", encoding="utf-8")
    window = windows()
    window._metadata_input_port = ForbiddenMetadata()
    previous = _study()
    window.study_view.set_study(previous)
    result = window.open_source(str(source))
    assert isinstance(result, DecodeError) and result.operation == "parse_csv"
    assert window.study_view._study is previous
    assert not source.with_suffix(".hea").exists()
    source.write_text("1\n2\n", encoding="utf-8")
    source.with_suffix(".hea").write_text("invalid hea\n", encoding="utf-8")
    result = window.open_source(str(source))
    assert isinstance(result, DecodeError) and result.operation == "parse_csv_hea"
    assert window.study_view._study is previous


def test_hea_publication_failure_after_real_dialog_keeps_previous_and_no_partial_file(
    windows, application, task_tmp, monkeypatch,
):
    source = task_tmp / "write_failure.csv"
    source.write_text("1\n2\n", encoding="utf-8")
    window = windows()
    previous = _study()
    window.study_view.set_study(previous)

    def fail_link(*args):
        raise PermissionError("publication denied by test")

    monkeypatch.setattr(csv_metadata.os, "link", fail_link)

    def accept(dialog):
        dialog._input.setText("256")
        dialog.accept()

    result = _with_dialog(application, lambda: window.open_source(str(source)), accept)
    assert isinstance(result, DecodeError) and result.kind is DecodeErrorKind.UNAVAILABLE
    assert result.operation == "create_csv_hea"
    assert window.study_view._study is previous
    assert list(task_tmp.iterdir()) == [source]
    assert "publication denied" in window.statusBar().currentMessage()


def test_real_csv_with_hea_and_real_acq_conflicting_sidecar_follow_composition(
    windows, application, task_tmp, monkeypatch,
):
    window = windows()
    window._metadata_input_port = ForbiddenMetadata()
    csv_source = task_tmp / "test_B.csv"
    shutil.copyfile(DATA / "test_B.csv", csv_source)
    csv_source.with_suffix(".hea").write_text(
        "# anotasig-csv-hea 1\n"
        "anotasig 6 256 7680\n"
        + "".join(
            f"test_B.csv csv:{index} mV {name}\n"
            for index, name in enumerate(
                ("I", "II", "III", "aVR", "aVL", "aVF")
            )
        ),
        encoding="utf-8",
    )
    csv = window.open_source(str(csv_source))
    assert isinstance(csv, Study)
    assert (csv.channel_count, csv.sample_count, csv.fs_hz) == (6, 7680, 256)
    assert csv.file_sha256 == sha256((DATA / "test_B.csv").read_bytes()).hexdigest()
    assert csv.time(7679) == 7679 / 256
    rows = csv_source.read_text().splitlines()
    for index in (0, 1234, 7679):
        assert tuple(csv.sample(channel, index) for channel in range(6)) == tuple(
            float(value) for value in rows[index].split(",")
        )
    assert window.study_view._study is csv
    copied = task_tmp / "Señal interna.ACQ"
    shutil.copyfile(DATA / "test_A.acq", copied)
    copied.with_suffix(".hea").write_text("conflictivo 1 1 1\n", encoding="utf-8")
    real_open = builtins.open
    opened = []

    def tracked_open(file, *args, **kwargs):
        opened.append(str(file))
        assert not str(file).endswith(".hea"), "ACQ consultó el HEA"
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", tracked_open)
    acq = window.open_source(str(copied))
    assert isinstance(acq, Study)
    assert opened == [str(copied)]
    assert (acq.channel_count, acq.sample_count, acq.fs_hz) == (8, 907853, 1000.0)
    assert acq.file_sha256 == "7d697d38c1a6e2174d1da246e2728da9cb40e96a46fa1888109a20803663a763"
    assert acq.sample(0, 12345) == 90.13115605221519
    assert acq.sample(7, 12345) == -0.13824462890625
    assert acq.time(907852) == 907.852
    assert tuple(channel.name for channel in acq.channels) == (
        "SpO2_1", "SpO2_2", "PPG_1", "PPG_2",
        "FFC_1", "FFC_2", "BP", "ECG",
    )
    assert window.study_view._study is acq
    assert all(row._channel is channel for row, channel in zip(window.study_view._views, acq.channels))
    assert [
        window.findChild(QLabel, f"channel_label_{index}").text()
        for index in range(8)
    ] == ["SpO2_1", "SpO2_2", "PPG_1", "PPG_2", "FFC_1", "FFC_2", "BP", "ECG"]
    window.show()
    application.processEvents()
    assert not window.grab().isNull()


def test_main_opens_initial_path_with_real_event_loop_and_clean_close(application, monkeypatch):
    source = "./Señal inicial.csv"
    decoder = DecoderDouble(_study(source))
    window = StudyAppWindow(
        OpenStudy({".csv": decoder}),
        ForbiddenMetadata(),
        annotation_application=None,
    )
    monkeypatch.setattr(
        "anotasig.adapters.inbound.qt.app.create_window", lambda: window
    )
    observed = []

    def inspect_and_close():
        observed.append(window.isVisible() and window.study_view._study is decoder.result)
        window.close()
        application.quit()

    QTimer.singleShot(10, inspect_and_close)
    try:
        assert main([source]) == 0
        assert observed == [True]
        assert decoder.calls[0][0] == source
        assert not window.isVisible()
    finally:
        window.close()
        window.deleteLater()
        application.processEvents()
