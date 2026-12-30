"""Estados y comando semántico del panel G04b, sin almacenamiento ni YAML."""

from collections.abc import Iterator
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QMimeData, Qt
from PyQt6.QtGui import QTextCursor
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QWidget,
)

from anotasig.domain import (
    FiducialAnnotation,
    IntervalAnnotation,
    MarkerDefinition,
    MarkerKind,
)
from anotasig.ports import (
    ApplyPointEventToAllRequest,
    CreateIntervalRequest,
    CreateMarkerDefinition,
    UpdateIntervalRequest,
    UpdateMarkerDefinition,
)
from anotasig.adapters.inbound.qt.marker_types import (
    MarkerTypesDock,
    _FIDUCIAL_DISPLAY_NAME,
    _POINT_EVENT_DISPLAY_NAME,
)
from anotasig.adapters.inbound.qt.interval_editor import IntervalDraftPreview


@pytest.fixture(scope="session")
def application() -> Iterator[QApplication]:
    app = QApplication.instance() or QApplication([])
    yield app
    app.processEvents()


@pytest.fixture
def dock(application: QApplication) -> Iterator[MarkerTypesDock]:
    panel = MarkerTypesDock()
    panel.resize(360, 640)
    yield panel
    panel.close()
    panel.deleteLater()
    application.processEvents()


def _definitions() -> tuple[MarkerDefinition, ...]:
    return (
        MarkerDefinition("intervalo", MarkerKind.INTERVAL, "Reposo\nα", 2.5),
        MarkerDefinition("pico", MarkerKind.FIDUCIAL, "Pico β", 7),
    )


def _widgets(panel: MarkerTypesDock):
    return (
        panel.findChild(QListWidget, "marker_type_list"),
        panel.findChild(QLineEdit, "marker_type_id"),
        panel.findChild(QLineEdit, "marker_kind"),
        panel.findChild(QPlainTextEdit, "marker_label"),
        panel.findChild(QLineEdit, "marker_numeric_value"),
        panel.findChild(QPushButton, "save_marker_type"),
    )


def test_invalid_named_channel_context_preserves_previous_panel_and_editor_state(
    dock: MarkerTypesDock,
) -> None:
    dock.set_interval_context(2, 5, 2, ("ECG", "EMG"))
    channel = dock.findChild(QComboBox, "interval_channel")
    before = (dock._channel_count, channel.count(), channel.itemText(0), channel.itemText(1))

    with pytest.raises(ValueError, match="un nombre por canal"):
        dock.set_interval_context(3, 5, 2, ("único",))

    assert (
        dock._channel_count,
        channel.count(),
        channel.itemText(0),
        channel.itemText(1),
    ) == before


def test_visible_accessible_states_order_selection_and_read_only_identity(
    dock: MarkerTypesDock, application: QApplication,
) -> None:
    listing, type_id, kind, label, numeric, save = _widgets(dock)
    state = dock.findChild(QLabel, "marker_types_state")
    path = dock.findChild(QLabel, "active_annotation_path")
    assert all(widget is not None for widget in (
        listing, type_id, kind, label, numeric, save, state, path
    ))
    assert dock.objectName() == "marker_types_dock"
    assert dock.accessibleName() == "Panel de tipos de marcador"
    assert all(widget.accessibleName() for widget in (
        listing, type_id, kind, label, numeric, save, state, path
    ))
    assert path.text() == "—"
    assert state.text() == "Sin estudio activo."
    assert not listing.isEnabled() and listing.count() == 0
    assert not save.isEnabled()
    assert not dock.findChild(QPushButton, "new_marker_type").isEnabled()
    import_template = dock.findChild(QPushButton, "import_marker_template")
    export_template = dock.findChild(QPushButton, "export_marker_template")
    assert import_template.isEnabled()
    assert not export_template.isEnabled()
    assert import_template.accessibleName() and export_template.accessibleName()

    dock.show()
    application.processEvents()
    assert dock.isVisible()

    dock.set_catalog("/tmp/estudio vacío.yaml", ())
    assert path.text() == "/tmp/estudio vacío.yaml"
    assert listing.isEnabled() and listing.count() == 0
    assert "no contiene tipos" in state.text()
    assert not any(widget.isEnabled() for widget in (type_id, kind, label, numeric))
    assert dock.findChild(QPushButton, "new_marker_type").isEnabled()
    assert import_template.isEnabled() and export_template.isEnabled()

    definitions = _definitions()
    dock.set_catalog("/tmp/activo.yaml", definitions)
    assert [listing.item(row).data(Qt.ItemDataRole.UserRole)
            for row in range(listing.count())] == ["intervalo", "pico"]
    assert [listing.item(row).text() for row in range(listing.count())] == [
        definition.label for definition in definitions
    ]
    assert listing.currentRow() == 0
    assert type_id.text() == "intervalo" and type_id.isReadOnly()
    assert kind.text() == "interval" and kind.isReadOnly()
    assert label.toPlainText() == "Reposo\nα"
    assert numeric.text() == "2.5"
    assert not save.isEnabled()

    listing.setCurrentRow(1)
    assert type_id.text() == "pico"
    assert kind.text() == _FIDUCIAL_DISPLAY_NAME
    assert label.toPlainText() == "Pico β"
    assert numeric.text() == "7"
    assert not save.isEnabled()


def test_template_actions_emit_without_paths_and_follow_availability(
    dock: MarkerTypesDock,
) -> None:
    imported = []
    exported = []
    dock.import_template_requested.connect(lambda: imported.append(True))
    dock.export_template_requested.connect(lambda: exported.append(True))
    import_button = dock.findChild(QPushButton, "import_marker_template")
    export_button = dock.findChild(QPushButton, "export_marker_template")

    import_button.click()
    export_button.click()
    assert imported == [True]
    assert exported == []

    dock.set_catalog("/tmp/active.yaml", _definitions())
    export_button.click()
    assert exported == [True]

    dock.set_template_actions_enabled(False)
    assert not import_button.isEnabled() and not export_button.isEnabled()
    dock.set_template_actions_enabled(True)
    assert import_button.isEnabled() and export_button.isEnabled()

    dock.show_template_error("plantilla inválida")
    assert "plantilla inválida" in dock.findChild(
        QLabel, "marker_types_error"
    ).text()
    assert "no se completó" in dock.findChild(
        QLabel, "marker_types_state"
    ).text()
    dock.show_template_success("Plantilla exportada")
    assert dock.findChild(QLabel, "marker_types_error").text() == ""
    assert dock.findChild(QLabel, "marker_types_state").text() == (
        "Plantilla exportada"
    )

    with pytest.raises(TypeError, match="booleano"):
        dock.set_template_actions_enabled(1)


def test_only_fiducial_selection_arms_click_tool_and_reports_results(
    dock: MarkerTypesDock,
) -> None:
    selections: list[str | None] = []
    dock.fiducial_type_selected.connect(selections.append)
    dock.set_catalog("/tmp/active.yaml", _definitions())
    listing = dock.findChild(QListWidget, "marker_type_list")
    state = dock.findChild(QLabel, "marker_types_state")

    assert selections[-1] is None
    assert "no crea fiduciales" in state.text()
    listing.setCurrentRow(1)
    assert selections[-1] == "pico"
    assert "haz clic sobre un canal" in state.text()

    dock.findChild(QPushButton, "new_marker_type").click()
    assert selections[-1] is None
    dock.show_fiducial_error("fallo persistente")
    assert "fallo persistente" in dock.findChild(
        QLabel, "marker_types_error"
    ).text()
    dock.show_fiducial_success("Fiducial confirmado")
    assert dock.findChild(QLabel, "marker_types_error").text() == ""
    assert state.text() == "Fiducial confirmado"

    with pytest.raises(TypeError, match="fiducial"):
        dock.show_fiducial_error(1)


def test_point_event_is_named_separately_arms_click_and_can_be_created(
    dock: MarkerTypesDock,
) -> None:
    point_event = MarkerDefinition(
        "phase-change",
        MarkerKind.POINT_EVENT,
        "Cambio de fase",
        3,
    )
    selections: list[str | None] = []
    dock.fiducial_type_selected.connect(selections.append)
    dock.set_catalog("/tmp/active.yaml", _definitions() + (point_event,))
    listing, _type_id, kind, label, numeric, save = _widgets(dock)

    listing.setCurrentRow(2)

    assert selections[-1] == "phase-change"
    assert kind.text() == _POINT_EVENT_DISPLAY_NAME
    assert "Evento temporal puntual seleccionado" in dock.findChild(
        QLabel, "marker_types_state"
    ).text()
    assert _POINT_EVENT_DISPLAY_NAME in listing.currentItem().toolTip()

    created: list[CreateMarkerDefinition] = []
    dock.create_requested.connect(created.append)
    dock.findChild(QPushButton, "new_marker_type").click()
    new_kind = dock.findChild(QComboBox, "new_marker_kind")
    point_event_row = new_kind.findData(MarkerKind.POINT_EVENT)
    assert new_kind.itemText(point_event_row) == _POINT_EVENT_DISPLAY_NAME
    new_kind.setCurrentIndex(point_event_row)
    label.setPlainText("Inicio de estímulo")
    numeric.setText("4")
    save.click()

    assert created == [
        CreateMarkerDefinition(MarkerKind.POINT_EVENT, "Inicio de estímulo", 4)
    ]


def test_same_apply_all_button_targets_only_selected_point_event(
    dock: MarkerTypesDock,
) -> None:
    point_event = MarkerDefinition(
        "phase-change", MarkerKind.POINT_EVENT, "Cambio de fase", 3
    )
    dock.set_interval_context(2, 5, 2)
    dock.set_catalog("/tmp/active.yaml", _definitions() + (point_event,))
    listing = dock.findChild(QListWidget, "marker_type_list")
    buttons = dock.findChildren(QPushButton, "apply_interval_to_all")
    requests: list[ApplyPointEventToAllRequest] = []
    dock.point_event_apply_all_requested.connect(requests.append)

    assert len(buttons) == 1
    button = buttons[0]
    listing.setCurrentRow(2)
    assert not button.isEnabled()

    event = FiducialAnnotation("event-1", "phase-change", 1, 3)
    dock.select_point_event(event)
    assert button.isEnabled()
    button.click()
    assert requests == [ApplyPointEventToAllRequest("event-1")]

    dock.clear_point_event_selection("event-1")
    assert not button.isEnabled()
    listing.setCurrentRow(1)
    assert not button.isEnabled()
    assert button.isHidden()

    with pytest.raises(ValueError, match="evento temporal"):
        dock.select_point_event(FiducialAnnotation("fid-1", "pico", 0, 1))


def test_interval_editor_is_enabled_only_for_interval_type_and_forwards_requests(
    dock: MarkerTypesDock,
) -> None:
    created: list[CreateIntervalRequest] = []
    updated: list[UpdateIntervalRequest] = []
    targets: list[str | None] = []
    drafts: list[IntervalDraftPreview | None] = []
    dock.interval_create_requested.connect(created.append)
    dock.interval_update_requested.connect(updated.append)
    dock.interval_target_changed.connect(targets.append)
    dock.interval_draft_changed.connect(drafts.append)
    dock.set_interval_context(2, 5, 2)
    dock.set_catalog("/tmp/active.yaml", _definitions())
    editor = dock.findChild(QWidget, "interval_editor")
    start = dock.findChild(QLineEdit, "interval_start_seconds")
    end = dock.findChild(QLineEdit, "interval_end_seconds")
    confirm = dock.findChild(QPushButton, "confirm_interval")

    assert editor.isVisibleTo(dock)
    start.setText("0.5")
    end.setText("1.5")
    assert drafts[-1] == IntervalDraftPreview("intervalo", 0, None, 1, 3)
    confirm.click()
    assert created == [CreateIntervalRequest("intervalo", 0, 1, 3)]

    annotation = IntervalAnnotation("int-1", "intervalo", 1, 1, 4)
    dock.edit_interval(annotation)
    assert targets[-1] == "int-1"
    dock.activate_interval_endpoint("end")
    dock.apply_interval_boundary(1, 5)
    confirm.click()
    assert updated == [UpdateIntervalRequest("int-1", 1, 5)]

    dock.findChild(QListWidget, "marker_type_list").setCurrentRow(1)
    assert not editor.isVisibleTo(dock)
    assert drafts[-1] is None

@pytest.mark.parametrize(
    ("token", "expected", "expected_type"),
    [("-12", -12, int), (".125", .125, float), ("-2.5e1", -25.0, float),
     ("nan", float("nan"), float)],
)
def test_dirty_button_emits_only_typed_update_command(
    dock: MarkerTypesDock, token: str, expected: int | float, expected_type: type,
) -> None:
    listing, type_id, kind, label, numeric, save = _widgets(dock)
    dock.set_catalog("/tmp/activo.yaml", _definitions(), selected_type_id="pico")
    commands: list[object] = []
    dock.update_requested.connect(commands.append)
    label.setPlainText("Pico exacto Ω\nlínea 2")
    numeric.setText(token)
    assert save.isEnabled()
    save.click()
    assert len(commands) == 1
    command = commands[0]
    assert isinstance(command, UpdateMarkerDefinition)
    assert command.type_id == "pico"
    assert command.label == "Pico exacto Ω\nlínea 2"
    assert type(command.numeric_value) is expected_type
    if token == "nan":
        assert command.numeric_value != command.numeric_value
    else:
        assert command.numeric_value == expected
    assert type_id.text() == "pico" and kind.text() == _FIDUCIAL_DISPLAY_NAME


def test_unreadable_number_is_local_and_transaction_errors_retain_edit(
    dock: MarkerTypesDock,
) -> None:
    _listing, _type_id, _kind, label, numeric, save = _widgets(dock)
    error = dock.findChild(QLabel, "marker_types_error")
    commands: list[object] = []
    dock.update_requested.connect(commands.append)
    dock.set_catalog("/tmp/activo.yaml", _definitions())
    label.setPlainText("Edición pendiente")
    numeric.setText("no-es-un-número")
    save.click()
    assert commands == []
    assert "sintaxis" in error.text()
    assert label.toPlainText() == "Edición pendiente"
    assert numeric.text() == "no-es-un-número"
    assert save.isEnabled()

    dock.show_update_error("duplicate_label: Etiqueta duplicada.")
    assert "Etiqueta duplicada" in error.text()
    assert label.toPlainText() == "Edición pendiente"
    assert numeric.text() == "no-es-un-número"
    assert save.isEnabled()


def test_success_refresh_clears_dirty_and_updates_list_without_reordering(
    dock: MarkerTypesDock,
) -> None:
    listing, _type_id, _kind, label, numeric, save = _widgets(dock)
    dock.set_catalog("/tmp/activo.yaml", _definitions(), selected_type_id="pico")
    label.setPlainText("Pico confirmado")
    numeric.setText("9.5")
    assert save.isEnabled()
    confirmed = (
        _definitions()[0],
        MarkerDefinition("pico", MarkerKind.FIDUCIAL, "Pico confirmado", 9.5),
    )
    dock.set_catalog("/tmp/activo.yaml", confirmed, selected_type_id="pico")
    assert [listing.item(row).data(Qt.ItemDataRole.UserRole)
            for row in range(listing.count())] == ["intervalo", "pico"]
    assert listing.currentRow() == 1
    assert label.toPlainText() == "Pico confirmado"
    assert numeric.text() == "9.5"
    assert not save.isEnabled()
    assert dock.findChild(QLabel, "marker_types_error").text() == ""


def test_unicode_line_separators_remain_exact_in_numeric_only_and_label_updates(
    dock: MarkerTypesDock,
) -> None:
    original = "A\u0085B\u2028C\u2029D\r\nE"
    definition = MarkerDefinition("unicode", MarkerKind.FIDUCIAL, original, 1)
    _listing, _type_id, _kind, label, numeric, save = _widgets(dock)
    commands: list[UpdateMarkerDefinition] = []
    dock.update_requested.connect(commands.append)
    dock.set_catalog("/tmp/unicode.yaml", (definition,))
    assert label.exactText() == original
    assert not save.isEnabled()
    numeric.setText("2")
    save.click()
    assert commands[-1].label == original

    label.setPlainText("Ω")
    label.moveCursor(QTextCursor.MoveOperation.End)
    mime = QMimeData()
    mime.setText("\u2029otra\nlínea\u2028final")
    label.insertFromMimeData(mime)
    replacement = "Ω\u2029otra\nlínea\u2028final"
    assert label.exactText() == replacement
    numeric.setText("3")
    save.click()
    assert commands[-1].label == replacement


def test_empty_catalog_can_request_new_type_with_automatic_id(
    dock: MarkerTypesDock,
) -> None:
    _listing, type_id, kind, label, numeric, save = _widgets(dock)
    new = dock.findChild(QPushButton, "new_marker_type")
    cancel = dock.findChild(QPushButton, "cancel_new_marker_type")
    new_kind = dock.findChild(QComboBox, "new_marker_kind")
    created: list[CreateMarkerDefinition] = []
    updated: list[UpdateMarkerDefinition] = []
    dock.create_requested.connect(created.append)
    dock.update_requested.connect(updated.append)
    dock.set_catalog("/tmp/vacío.yaml", ())

    new.click()
    assert type_id.isReadOnly()
    assert "automáticamente" in type_id.text()
    assert kind.isHidden()
    assert not new_kind.isHidden()
    fiducial_row = new_kind.findData(MarkerKind.FIDUCIAL)
    assert new_kind.itemText(fiducial_row) == _FIDUCIAL_DISPLAY_NAME
    assert cancel.isVisibleTo(dock)
    assert save.text() == "Crear tipo" and not save.isEnabled()

    new_kind.setCurrentIndex(fiducial_row)
    label.setPlainText("Pico Ω\nprincipal")
    numeric.setText("-2.5e1")
    assert save.isEnabled()
    save.click()

    assert updated == []
    assert created == [
        CreateMarkerDefinition(MarkerKind.FIDUCIAL, "Pico Ω\nprincipal", -25.0)
    ]
    assert "type-" not in created[0].label


def test_create_error_retains_form_and_success_refresh_selects_created_type(
    dock: MarkerTypesDock,
) -> None:
    listing, _type_id, _kind, label, numeric, save = _widgets(dock)
    new_kind = dock.findChild(QComboBox, "new_marker_kind")
    dock.set_catalog("/tmp/activo.yaml", _definitions())
    dock.findChild(QPushButton, "new_marker_type").click()
    new_kind.setCurrentIndex(new_kind.findData(MarkerKind.INTERVAL))
    label.setPlainText("Reposo\u2029nuevo")
    numeric.setText("nan")
    save.click()
    dock.show_update_error("non_finite_numeric_value: debe ser finito")

    assert label.exactText() == "Reposo\u2029nuevo"
    assert numeric.text() == "nan"
    assert new_kind.currentData() is MarkerKind.INTERVAL
    assert save.isEnabled()
    assert "Alta pendiente" in dock.findChild(
        QLabel, "marker_types_state"
    ).text()

    created = MarkerDefinition(
        "type-55555555-5555-4555-8555-555555555555",
        MarkerKind.INTERVAL,
        "Reposo\u2029nuevo",
        3,
    )
    dock.set_catalog(
        "/tmp/activo.yaml",
        _definitions() + (created,),
        selected_type_id=created.type_id,
    )
    assert listing.currentRow() == 2
    assert listing.currentItem().data(Qt.ItemDataRole.UserRole) == created.type_id
    assert save.text() == "Guardar cambios" and not save.isEnabled()
    assert dock.findChild(QPushButton, "new_marker_type").isEnabled()
