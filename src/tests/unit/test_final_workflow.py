"""G13: flujos completos con decodificadores, ventana y persistencia reales."""

from dataclasses import asdict, replace
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from textwrap import dedent
from time import monotonic

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QCoreApplication, QEvent, QPoint, Qt, QTimer
from PyQt6.QtGui import QAction
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import (
    QApplication, QFileDialog, QLineEdit, QListWidget, QMessageBox,
    QPlainTextEdit, QPushButton,
)

from anotasig.adapters.acq_decoder import AcqDecoder
from anotasig.adapters.csv_decoder import CsvDecoder
from anotasig.adapters.inbound.qt.app import StudyAppWindow
from anotasig.adapters.yaml_annotation_storage import YamlAnnotationStorage
from anotasig.application.annotation_application import AnnotationApplicationService
from anotasig.application.opening import OpenStudy
from anotasig.domain import (
    AnnotationState, FiducialAnnotation, IntervalAnnotation, MarkerDefinition,
    MarkerKind, Study,
)
from anotasig.ports import ActiveAnnotations, AnnotationDocument


DATA = Path(__file__).parents[1] / "data"


@pytest.fixture
def workflow_windows():
    application = QApplication.instance() or QApplication([])
    windows = []

    def make(opener, storage):
        window = StudyAppWindow(
            opener, annotation_application=AnnotationApplicationService(storage)
        )
        window.resize(1280, 1000)
        window.show()
        windows.append(window)
        application.processEvents()
        return window

    yield application, make
    for window in windows:
        window.close()
        window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    application.processEvents()


def _answer(application, observed, accept):
    def answer():
        dialog = application.activeModalWidget()
        assert isinstance(dialog, QMessageBox)
        observed.append(dialog.objectName())
        button = next(
            button for button in dialog.buttons()
            if button.text() == ("Aceptar" if accept else "Cancelar")
        )
        button.click()

    QTimer.singleShot(0, answer)


def _semantics(document):
    return sorted(
        (a.type_id, a.channel_index, a.start_index, a.end_exclusive)
        if isinstance(a, IntervalAnnotation)
        else (a.type_id, a.channel_index, a.sample_index)
        for a in document.state.annotations
    )


def _restart_source(source, expected):
    """Observar el entry point real en otro proceso, sin dobles de componentes."""
    snapshot = source.with_suffix(".restart.json")
    code = dedent("""\
        from dataclasses import asdict
        import json
        from pathlib import Path
        import sys
        from PyQt6.QtCore import QTimer
        from anotasig.adapters.inbound.qt.app import StudyAppWindow, main

        open_source = StudyAppWindow.open_source
        def observe(window, source):
            result = open_source(window, source)
            active = window._active_annotations
            assert active is not None
            Path(sys.argv[2]).write_text(json.dumps({
                "path": active.path, "document": asdict(active.document),
                "warnings": len(active.warnings),
            }, default=lambda value: value.value), encoding="utf-8")
            QTimer.singleShot(0, window.close)
            return result
        StudyAppWindow.open_source = observe
        raise SystemExit(main([sys.argv[1]]))
    """)
    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(Path(__file__).resolve().parents[2])
    before = source.with_suffix(".yaml").read_bytes()
    result = subprocess.run(
        [sys.executable, "-B", "-c", code, str(source), str(snapshot)],
        env=environment, capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(snapshot.read_text(encoding="utf-8")) == {
        "path": str(source.with_suffix(".yaml")),
        "document": json.loads(json.dumps(asdict(expected), default=lambda value: value.value)),
        "warnings": 0,
    }
    assert source.with_suffix(".yaml").read_bytes() == before


@pytest.mark.parametrize("filename", ["test_B.csv", "test_A.acq"])
def test_real_signal_edit_copy_navigate_reload_replace_and_warn(
    filename, tmp_path, workflow_windows, monkeypatch,
):
    application, make = workflow_windows
    source = tmp_path / filename
    shutil.copyfile(DATA / filename, source)
    sidecar = source.with_suffix(".hea")
    if source.suffix == ".csv":
        sidecar.write_text(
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
    else:
        sidecar.write_text("invalid ACQ sidecar must be ignored\n", encoding="utf-8")
    signal_bytes = sha256(source.read_bytes()).hexdigest()
    sidecar_bytes = sidecar.read_bytes()
    opener = OpenStudy({".csv": CsvDecoder(), ".acq": AcqDecoder()})
    study = opener.open(str(source), None)
    assert isinstance(study, Study)
    assert study.channel_count == (6 if source.suffix == ".csv" else 8)
    fs = int(study.fs_hz)
    definitions = (
        MarkerDefinition("interval", MarkerKind.INTERVAL, "Artefacto", 1),
        MarkerDefinition("event", MarkerKind.POINT_EVENT, "Estímulo", 2),
        MarkerDefinition("fid", MarkerKind.FIDUCIAL, "Pico", 3),
    )
    storage = YamlAnnotationStorage()
    path = source.with_suffix(".yaml")
    document = AnnotationDocument(
        study.file_sha256, study.fs_hz / 2,
        AnnotationState(
            channel_count=study.channel_count, sample_count=study.sample_count,
            definitions=definitions,
        ),
    )
    assert storage.save(str(path), document) is None
    writes = []
    save = storage.save

    def tracked_save(target, value):
        writes.append(target)
        return save(target, value)

    monkeypatch.setattr(storage, "save", tracked_save)
    window = make(opener, storage)
    assert isinstance(window.open_source(str(source)), Study)
    application.processEvents()
    active = window._active_annotations
    assert active.document.sampling_rate == study.fs_hz
    assert active.document.previous_sampling_rate == study.fs_hz / 2
    log = window.findChild(QPlainTextEdit, "annotation_log")
    assert "sampling_rate" in log.toPlainText()
    assert str(path) in log.toPlainText()
    assert "Aviso:" in window.statusBar().currentMessage()
    assert window._log_dock.isVisible()
    assert writes == [str(path)]
    writes.clear()

    # Una confirmación crea; cancelar la copia no escribe; aceptar guarda una vez.
    view = window.study_view
    view.set_visible_range(0, 4 * fs)
    panel = window.marker_types_dock
    start = panel.findChild(QLineEdit, "interval_start_seconds")
    end = panel.findChild(QLineEdit, "interval_end_seconds")
    confirm = panel.findChild(QPushButton, "confirm_interval")
    start.setText("1")
    end.setText("2")
    assert writes == []
    confirm.click()
    original = window._active_annotations.state.annotations[0]
    assert (original.start_index, original.end_exclusive) == (fs, 2 * fs)
    assert writes == [str(path)]
    window._edit_interval(original.annotation_id)
    apply_all = panel.findChild(QPushButton, "apply_interval_to_all")
    observed = []
    before_cancel = path.read_bytes()
    _answer(application, observed, False)
    apply_all.click()
    assert path.read_bytes() == before_cancel and len(writes) == 1
    _answer(application, observed, True)
    apply_all.click()
    assert observed == ["confirm_apply_interval_to_all"] * 2
    assert len(writes) == 2
    copied = window._active_annotations.state.annotations
    assert len(copied) == study.channel_count
    assert {a.channel_index for a in copied} == set(range(study.channel_count))
    assert len({a.annotation_id for a in copied}) == study.channel_count
    assert "independientes" in log.toPlainText()

    # Editar una copia no propaga límites; copiar por ratón sí requiere confirmar.
    target = next(a for a in copied if a.channel_index == 1)
    window._edit_interval(target.annotation_id)
    end.setText("3")
    confirm.click()
    assert len(writes) == 3
    assert window._active_annotations.state.annotations[0] is original
    assert original.end_exclusive == 2 * fs
    panel.findChild(QPushButton, "copy_interval_limits").click()
    row = view._views[0]
    position = QPoint(
        round(row._interval_boundary_x(3 * fs // 2)),
        round(row._plot_rect().center().y()),
    )
    _answer(application, observed, True)
    QTest.mouseClick(row, Qt.MouseButton.LeftButton, pos=position)
    assert observed[-1] == "confirm_copy_interval_times"
    assert len(writes) == 4
    assert all(
        (a.start_index, a.end_exclusive) == (fs, 2 * fs)
        for a in window._active_annotations.state.annotations
    )

    # Eventos y fiduciales reales conviven con los intervalos y sobreviven recarga.
    listing = panel.findChild(QListWidget, "marker_type_list")
    for index, type_id in ((1, "event"), (2, "fid")):
        listing.setCurrentRow(index)
        point_position = QPoint(
            round(row._interval_boundary_x((index + 1) * fs)),
            round(row._plot_rect().center().y()),
        )
        QTest.mouseClick(row, Qt.MouseButton.LeftButton, pos=point_position)
        point = window._active_annotations.state.annotations[-1]
        assert isinstance(point, FiducialAnnotation) and point.type_id == type_id
    assert len(writes) == 6

    # Finalizar mantiene un borrador; pan/cancelar/reanudar no guardan.
    window._edit_interval(target.annotation_id)
    end.setText("3")
    draft = view._interval_draft
    before_pan = path.read_bytes()
    view.findChild(QPushButton, "finish_annotation_editing").click()
    assert not view.annotation_mode_active and view._interval_draft == draft
    origin = row._plot_rect().center().toPoint()
    destination = origin - QPoint(round(row._plot_rect().width() / 4), 0)
    QTest.mousePress(row, Qt.MouseButton.LeftButton, pos=origin)
    QTest.mouseMove(row, destination)
    QTest.mouseRelease(row, Qt.MouseButton.LeftButton, pos=destination)
    assert view.visible_range[0] > 0
    assert view.visible_range[1] - view.visible_range[0] == 4 * fs
    assert all(item.visible_range == view.visible_range for item in view._views)
    item = listing.currentItem()
    QTest.mouseClick(
        listing.viewport(), Qt.MouseButton.LeftButton,
        pos=listing.visualItemRect(item).center(),
    )
    assert view.annotation_mode_active and view._interval_draft == draft
    QTest.keyClick(row, Qt.Key.Key_Escape)
    assert path.read_bytes() == before_pan and len(writes) == 6

    persisted = storage.load(str(path))
    assert isinstance(persisted, AnnotationDocument)
    assert persisted.previous_sampling_rate == study.fs_hz / 2
    assert _semantics(persisted) == _semantics(window._active_annotations.document)
    window.close()
    _restart_source(source, persisted)
    reopened = make(opener, storage)
    assert isinstance(reopened.open_source(str(source)), Study)
    assert reopened._active_annotations.document == persisted
    assert reopened.study_view._annotations == persisted.state.annotations
    assert reopened.findChild(QPlainTextEdit, "annotation_log").toPlainText() == ""
    assert len(writes) == 6

    # Alternativo divergente: corregir fs, sustituir sin fusión, rechazar SHA ajeno.
    alternative = tmp_path / "alternative.yaml"
    alternative_document = AnnotationDocument(
        study.file_sha256, study.fs_hz / 4,
        AnnotationState(
            channel_count=study.channel_count, sample_count=study.sample_count,
            definitions=(MarkerDefinition("other", MarkerKind.POINT_EVENT, "Otro", 9),),
            annotations=(FiducialAnnotation("other-id", "other", 0, 5 * fs),),
        ),
    )
    assert save(str(alternative), alternative_document) is None
    default_bytes = path.read_bytes()
    action = reopened.findChild(QAction, "select_alternative_yaml_action")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(alternative), "YAML"))
    action.trigger()
    alternate_active = reopened._active_annotations
    assert alternate_active.path == str(alternative)
    assert len(alternate_active.state.definitions) == len(alternate_active.state.annotations) == 1
    assert alternate_active.document.previous_sampling_rate == study.fs_hz / 4
    assert path.read_bytes() == default_bytes
    assert writes[-1] == str(alternative) and len(writes) == 7
    alternate_log = reopened.findChild(QPlainTextEdit, "annotation_log")
    assert "sampling_rate" in alternate_log.toPlainText()
    assert str(alternative) in alternate_log.toPlainText()
    assert reopened._log_dock.isVisible()
    log_before_failure = alternate_log.toPlainText()
    alternative_bytes = alternative.read_bytes()

    invalid = tmp_path / "wrong-study.yaml"
    assert save(str(invalid), replace(alternative_document, study_sha256="0" * 64)) is None
    invalid_bytes = invalid.read_bytes()
    annotations_before = reopened.study_view._annotations
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(invalid), "YAML"))
    action.trigger()
    assert reopened._active_annotations is alternate_active
    assert reopened.study_view._annotations is annotations_before
    assert "No se activó" in reopened.statusBar().currentMessage()
    assert alternate_log.toPlainText() == log_before_failure
    assert path.read_bytes() == default_bytes
    assert alternative.read_bytes() == alternative_bytes
    assert invalid.read_bytes() == invalid_bytes and len(writes) == 7
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(path), "YAML"))
    action.trigger()
    assert isinstance(reopened._active_annotations, ActiveAnnotations)
    assert reopened._active_annotations.document == persisted
    assert reopened.study_view._annotations == persisted.state.annotations
    assert alternate_log.toPlainText() == log_before_failure and len(writes) == 7
    assert sha256(source.read_bytes()).hexdigest() == signal_bytes
    assert sidecar.read_bytes() == sidecar_bytes

    capture_dir = os.environ.get("ANOTASIG_G13_CAPTURE_DIR")
    if capture_dir:
        reopened.study_view.set_visible_range(0, 4 * fs)
        deadline = monotonic() + 5
        while True:
            application.processEvents()
            if all(
                row._path_key == row._geometry_key(row._plot_rect())
                for row in reopened.study_view._views[:3]
            ):
                break
            assert monotonic() < deadline, "caché visual pendiente antes de capturar"
            QTest.qWait(5)
        assert reopened.grab().save(str(Path(capture_dir) / f"{source.stem}.webp"))
