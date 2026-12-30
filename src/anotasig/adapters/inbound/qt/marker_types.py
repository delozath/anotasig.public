"""Panel Qt para editar definiciones existentes mediante comandos semánticos."""

from collections.abc import Sequence
from difflib import SequenceMatcher

from PyQt6.QtCore import QSignalBlocker, Qt, pyqtSignal, pyqtSlot
from PyQt6.QtWidgets import (
    QComboBox,
    QDockWidget,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from anotasig.domain import (
    FiducialAnnotation,
    IntervalAnnotation,
    MarkerDefinition,
    MarkerKind,
)
from anotasig.ports.annotation_application import (
    ApplyIntervalToAllRequest,
    ApplyPointEventToAllRequest,
    CreateIntervalRequest,
    CreateMarkerDefinition,
    UpdateIntervalRequest,
    UpdateMarkerDefinition,
)

from .interval_editor import IntervalEditor


_FIDUCIAL_DISPLAY_NAME = "Fiducial de amplitud"
_POINT_EVENT_DISPLAY_NAME = "Evento temporal puntual"


def _kind_display_name(kind: MarkerKind) -> str:
    """Nombrar cada semántica sin exponer el token persistente."""

    if kind is MarkerKind.FIDUCIAL:
        return _FIDUCIAL_DISPLAY_NAME
    if kind is MarkerKind.POINT_EVENT:
        return _POINT_EVENT_DISPLAY_NAME
    return kind.value


def _display_tokens(text: str) -> tuple[str, list[str]]:
    """Representar separadores Qt sin perder sus codepoints semánticos."""
    display: list[str] = []
    tokens: list[str] = []
    index = 0
    while index < len(text):
        character = text[index]
        if character == "\r" and index + 1 < len(text) and text[index + 1] == "\n":
            display.append("\n")
            tokens.append("\r\n")
            index += 2
            continue
        if character in ("\r", "\u2028", "\u2029"):
            display.append("\n")
            tokens.append(character)
        else:
            display.append(character)
            tokens.append(character)
        index += 1
    return "".join(display), tokens


class _ExactPlainTextEdit(QPlainTextEdit):
    """Conservar separadores Unicode aunque QTextDocument los visualice como LF."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._exact_text = ""
        self._display_text = ""
        self._display_tokens: list[str] = []
        self._tracking = True
        self.textChanged.connect(self._track_edit)

    def setPlainText(self, text: str) -> None:  # noqa: N802 - API de Qt
        if not isinstance(text, str):
            raise TypeError("La etiqueta debe ser texto.")
        display, tokens = _display_tokens(text)
        self._exact_text = text
        self._display_text = display
        self._display_tokens = tokens
        self._tracking = False
        try:
            QPlainTextEdit.setPlainText(self, text)
        finally:
            self._tracking = True
        actual = QPlainTextEdit.toPlainText(self)
        if actual != display:
            # Qt sólo normaliza los separadores contemplados arriba en las
            # versiones soportadas. Este fallback mantiene el editor usable
            # ante otra normalización sin inventar caracteres ocultos.
            self._display_text = actual
            self._display_tokens = list(actual)
            self._exact_text = actual

    def exactText(self) -> str:  # noqa: N802 - convención paralela a Qt
        return self._exact_text

    def insertPlainText(self, text: str) -> None:  # noqa: N802 - API de Qt
        if not isinstance(text, str):
            raise TypeError("La etiqueta insertada debe ser texto.")
        cursor = self.textCursor()
        start = cursor.selectionStart()
        end = cursor.selectionEnd()
        inserted_display, inserted_tokens = _display_tokens(text)
        tokens = (
            self._display_tokens[:start]
            + inserted_tokens
            + self._display_tokens[end:]
        )
        display = self._display_text[:start] + inserted_display + self._display_text[end:]
        self._display_tokens = tokens
        self._display_text = display
        self._exact_text = "".join(tokens)
        self._tracking = False
        try:
            QPlainTextEdit.insertPlainText(self, text)
        finally:
            self._tracking = True
        actual = QPlainTextEdit.toPlainText(self)
        if actual != display:
            self._display_text = actual
            self._display_tokens = list(actual)
            self._exact_text = actual

    def insertFromMimeData(self, source) -> None:  # noqa: N802 - API virtual de Qt
        if source.hasText():
            self.insertPlainText(source.text())
            return
        QPlainTextEdit.insertFromMimeData(self, source)

    @pyqtSlot()
    def _track_edit(self) -> None:
        if not self._tracking:
            return
        updated = QPlainTextEdit.toPlainText(self)
        matcher = SequenceMatcher(
            None, self._display_text, updated, autojunk=False
        )
        tokens: list[str] = []
        for tag, old_start, old_end, new_start, new_end in matcher.get_opcodes():
            if tag == "equal":
                tokens.extend(self._display_tokens[old_start:old_end])
            elif tag in ("replace", "insert"):
                tokens.extend(updated[new_start:new_end])
        self._display_text = updated
        self._display_tokens = tokens
        self._exact_text = "".join(tokens)


def _parse_numeric_value(text: str) -> int | float:
    token = text.strip()
    if not token:
        raise ValueError("El valor numérico está vacío.")
    if "." not in token and "e" not in token.lower():
        try:
            return int(token, 10)
        except ValueError:
            pass
    try:
        return float(token)
    except ValueError as error:
        raise ValueError("El valor numérico no tiene una sintaxis reconocible.") from error


class MarkerTypesDock(QDockWidget):
    """Listar, editar y solicitar el alta semántica de tipos."""

    update_requested = pyqtSignal(UpdateMarkerDefinition)
    create_requested = pyqtSignal(CreateMarkerDefinition)
    fiducial_type_selected = pyqtSignal(object)
    interval_create_requested = pyqtSignal(CreateIntervalRequest)
    interval_update_requested = pyqtSignal(UpdateIntervalRequest)
    interval_apply_all_requested = pyqtSignal(ApplyIntervalToAllRequest)
    point_event_apply_all_requested = pyqtSignal(ApplyPointEventToAllRequest)
    interval_copy_limits_requested = pyqtSignal(str)
    interval_interaction_changed = pyqtSignal(object)
    interval_target_changed = pyqtSignal(object)
    interval_draft_changed = pyqtSignal(object)
    import_template_requested = pyqtSignal()
    export_template_requested = pyqtSignal()
    annotation_mode_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Anotaciones", parent)
        self.setObjectName("marker_types_dock")
        self.setAccessibleName("Panel de tipos de marcador")
        self.setMinimumWidth(280)
        self._active_path: str | None = None
        self._definitions: dict[str, MarkerDefinition] = {}
        self._selected: MarkerDefinition | None = None
        self._selected_point_event: FiducialAnnotation | None = None
        self._channel_count = 0
        self._creating = False
        self._return_selection_id: str | None = None
        self._template_actions_enabled = True

        content = QWidget(self)
        content.setObjectName("marker_types_content")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)
        heading = QHBoxLayout()
        heading.addWidget(QLabel("Tipo de anotación", content), 1)
        layout.addLayout(heading)
        tabs = QTabWidget(content)
        tabs.tabBar().setStyleSheet("color: black;")
        tabs.setObjectName("annotation_workspace_tabs")
        tabs.setAccessibleName("Herramientas de anotación y configuración de tipos")
        annotation_page = QWidget(content)
        annotation_layout = QVBoxLayout(annotation_page)
        annotation_layout.setContentsMargins(4, 8, 4, 8)
        annotation_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        hint = QLabel("Elige un tipo y anota sobre la señal.", annotation_page)
        hint.setWordWrap(True)
        annotation_layout.addWidget(hint)
        document_group = QGroupBox("Estudio activo", content)
        document_layout = QVBoxLayout(document_group)

        path_caption = QLabel("YAML activo:", content)
        document_layout.addWidget(path_caption)
        self._path = QLabel("—", content)
        self._path.setObjectName("active_annotation_path")
        self._path.setAccessibleName("Ruta del YAML activo")
        self._path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._path.setWordWrap(True)
        document_layout.addWidget(self._path)

        self._state = QLabel("Sin estudio activo.", content)
        self._state.setObjectName("marker_types_state")
        self._state.setAccessibleName("Estado del panel de tipos")
        self._state.setWordWrap(True)
        document_layout.addWidget(self._state)

        templates = QVBoxLayout()
        document_layout.addLayout(templates)

        self._import_template = QPushButton("Importar plantilla…", content)
        self._import_template.setObjectName("import_marker_template")
        self._import_template.setAccessibleName(
            "Importar tipos desde una plantilla a un estudio sin YAML"
        )
        self._import_template.setStyleSheet("color: black;")
        self._import_template.clicked.connect(self.import_template_requested.emit)
        templates.addWidget(self._import_template)

        self._export_template = QPushButton("Exportar plantilla…", content)
        self._export_template.setObjectName("export_marker_template")
        self._export_template.setAccessibleName(
            "Exportar sólo los tipos del YAML activo como plantilla"
        )
        self._export_template.setStyleSheet("color: black;")
        self._export_template.clicked.connect(self.export_template_requested.emit)
        templates.addWidget(self._export_template)

        self._list = QListWidget(content)
        self._list.setObjectName("marker_type_list")
        self._list.setAccessibleName("Definiciones de tipos de marcador")
        self._list.setMinimumHeight(64)
        self._list.setMaximumHeight(88)
        self._list.currentItemChanged.connect(self._selection_changed)
        self._list.itemClicked.connect(
            lambda _item: self.annotation_mode_requested.emit()
        )
        self._list.currentItemChanged.connect(lambda *_: tabs.setCurrentIndex(0))
        layout.addWidget(self._list)

        self._new = QPushButton("Nuevo tipo…", content)
        self._new.setObjectName("new_marker_type")
        self._new.setAccessibleName("Dar de alta un tipo de marcador")
        self._new.setStyleSheet("color: black;")
        self._new.clicked.connect(self._begin_create)
        self._new.clicked.connect(lambda: tabs.setCurrentIndex(1))
        heading.addWidget(self._new)

        self._interval_editor = IntervalEditor(content)
        self._interval_editor.create_requested.connect(
            self.interval_create_requested.emit
        )
        self._interval_editor.update_requested.connect(
            self.interval_update_requested.emit
        )
        self._interval_editor.apply_all_requested.connect(
            self.interval_apply_all_requested.emit
        )
        self._interval_editor.copy_limits_requested.connect(
            self.interval_copy_limits_requested.emit
        )
        self._interval_editor.interaction_changed.connect(
            self.interval_interaction_changed.emit
        )
        self._interval_editor.target_changed.connect(
            self.interval_target_changed.emit
        )
        self._interval_editor.draft_changed.connect(
            self.interval_draft_changed.emit
        )
        annotation_layout.addWidget(self._interval_editor)
        self._apply_all = self._interval_editor.take_apply_all_button(content)
        self._apply_all.clicked.connect(self._request_point_event_apply_all)
        self._apply_all.hide()
        annotation_layout.addWidget(self._apply_all)

        properties_group = QWidget(content)
        properties_layout = QVBoxLayout(properties_group)
        properties_layout.setContentsMargins(4, 8, 4, 8)
        properties_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self._type_id = QLineEdit(content)
        self._type_id.setStyleSheet("color: black;")
        self._type_id.setObjectName("marker_type_id")
        self._type_id.setAccessibleName("Identificador del tipo, sólo lectura")
        self._type_id.setReadOnly(True)
        form.addRow("ID de tipo:", self._type_id)
        self._kind = QLineEdit(content)
        self._kind.setObjectName("marker_kind")
        self._kind.setAccessibleName("Geometría del tipo, sólo lectura")
        self._kind.setStyleSheet("color: black;")
        self._kind.setReadOnly(True)
        self._new_kind = QComboBox(content)
        self._new_kind.setObjectName("new_marker_kind")
        self._new_kind.setStyleSheet("color: black;")
        self._new_kind.setAccessibleName("Geometría del nuevo tipo")
        self._new_kind.addItem("Selecciona una geometría…", None)
        self._new_kind.addItem(_FIDUCIAL_DISPLAY_NAME, MarkerKind.FIDUCIAL)
        self._new_kind.addItem(_POINT_EVENT_DISPLAY_NAME, MarkerKind.POINT_EVENT)
        self._new_kind.addItem("Intervalo", MarkerKind.INTERVAL)
        self._new_kind.currentIndexChanged.connect(self._editor_changed)
        self._kind_stack = QStackedWidget(content)
        self._kind_stack.addWidget(self._kind)
        self._kind_stack.addWidget(self._new_kind)
        form.addRow("Geometría:", self._kind_stack)
        self._label = _ExactPlainTextEdit(content)
        self._label.setObjectName("marker_label")
        self._label.setAccessibleName("Etiqueta del tipo")
        self._label.setPlaceholderText("Etiqueta")
        self._label.setMinimumHeight(80)
        self._label.setMaximumHeight(96)
        self._label.textChanged.connect(self._editor_changed)
        form.addRow("Etiqueta:", self._label)
        self._numeric_value = QLineEdit(content)
        self._numeric_value.setStyleSheet("color: black;")
        self._numeric_value.setObjectName("marker_numeric_value")
        self._numeric_value.setAccessibleName("Valor numérico del tipo")
        self._numeric_value.textChanged.connect(self._editor_changed)
        form.addRow("Valor numérico:", self._numeric_value)
        properties_layout.addLayout(form)

        self._error = QLabel("", content)
        self._error.setObjectName("marker_types_error")
        self._error.setAccessibleName("Error de edición del tipo")
        self._error.setWordWrap(True)
        properties_layout.addWidget(self._error)

        self._save = QPushButton("Guardar cambios", content)
        self._save.setObjectName("save_marker_type")
        self._save.setAccessibleName("Guardar cambios del tipo seleccionado")
        self._save.setStyleSheet("color: black;")
        self._save.clicked.connect(self._request_update)
        properties_layout.addWidget(self._save)
        self._cancel_create = QPushButton("Cancelar alta", content)
        self._cancel_create.setStyleSheet("color: black;")
        self._cancel_create.setObjectName("cancel_new_marker_type")
        self._cancel_create.setAccessibleName("Cancelar alta del nuevo tipo")
        self._cancel_create.clicked.connect(self._cancel_creation)
        self._cancel_create.hide()
        properties_layout.addWidget(self._cancel_create)
        properties_layout.addWidget(document_group)
        scroll = QScrollArea(self)
        scroll.setObjectName("marker_types_scroll")
        scroll.setAccessibleName("Herramientas y propiedades de anotación")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(annotation_page)
        properties_scroll = QScrollArea(self)
        properties_scroll.setObjectName("marker_properties_scroll")
        properties_scroll.setAccessibleName("Configuración de tipos y archivo de anotaciones")
        properties_scroll.setWidgetResizable(True)
        properties_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        properties_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        properties_scroll.setWidget(properties_group)
        tabs.addTab(scroll, "Anotar")
        tabs.addTab(properties_scroll, "Tipos y archivo")
        layout.addWidget(tabs, 1)
        self.setWidget(content)
        self.set_no_study()

    def set_no_study(self, message: str = "Sin estudio activo.") -> None:
        if not isinstance(message, str):
            raise TypeError("El estado del panel debe ser texto.")
        self._active_path = None
        self._definitions = {}
        self._finish_create_mode()
        self._new.setEnabled(False)
        self._import_template.setEnabled(self._template_actions_enabled)
        self._export_template.setEnabled(False)
        blocker = QSignalBlocker(self._list)
        self._list.clear()
        del blocker
        self._list.setEnabled(False)
        self._path.setText("—")
        self._error.clear()
        self._clear_editor()
        self._interval_editor.clear_context()
        self._state.setText(message)

    def set_interval_context(
        self,
        channel_count: int,
        sample_count: int,
        fs_hz: int | float,
        channel_names: tuple[str | None, ...] | None = None,
    ) -> None:
        self._interval_editor.set_context(
            channel_count,
            sample_count,
            fs_hz,
            channel_names,
        )
        self._channel_count = channel_count

    def apply_interval_boundary(
        self, channel_index: int, boundary_index: int
    ) -> None:
        self._interval_editor.apply_boundary(channel_index, boundary_index)

    def activate_interval_endpoint(self, endpoint: str) -> None:
        self._interval_editor.activate_endpoint(endpoint)

    def cancel_interval_edit(self) -> None:
        self._interval_editor.cancel_pending_edit()

    def edit_interval(self, annotation: IntervalAnnotation) -> None:
        if not isinstance(annotation, IntervalAnnotation):
            raise TypeError("Se requiere IntervalAnnotation.")
        self._selected_point_event = None
        row = next(
            (
                index
                for index in range(self._list.count())
                if self._list.item(index).data(Qt.ItemDataRole.UserRole)
                == annotation.type_id
            ),
            None,
        )
        if row is None:
            raise ValueError("El intervalo no pertenece al catálogo activo.")
        self._list.setCurrentRow(row)
        self._interval_editor.load_interval(annotation)

    def select_point_event(self, annotation: FiducialAnnotation) -> None:
        if not isinstance(annotation, FiducialAnnotation):
            raise TypeError("Se requiere FiducialAnnotation.")
        definition = self._definitions.get(annotation.type_id)
        if definition is None or definition.kind is not MarkerKind.POINT_EVENT:
            raise ValueError("La marca no es un evento temporal del catálogo activo.")
        row = next(
            (
                index
                for index in range(self._list.count())
                if self._list.item(index).data(Qt.ItemDataRole.UserRole)
                == annotation.type_id
            ),
            None,
        )
        if row is None:
            raise ValueError("El evento temporal no pertenece al catálogo activo.")
        self._selected_point_event = annotation
        if self._list.currentRow() != row:
            self._list.setCurrentRow(row)
        else:
            self._sync_apply_all_button()

    def clear_point_event_selection(self, annotation_id: str | None = None) -> None:
        if annotation_id is not None and not isinstance(annotation_id, str):
            raise TypeError("annotation_id debe ser texto o None.")
        selected = self._selected_point_event
        if selected is None:
            return
        if annotation_id is None or selected.annotation_id == annotation_id:
            self._selected_point_event = None
            self._sync_apply_all_button()

    def show_interval_error(self, message: str) -> None:
        if not isinstance(message, str):
            raise TypeError("El error de intervalo debe ser texto.")
        self._interval_editor.show_error(message)
        self._error.setText(message)
        self._state.setText("El intervalo no se confirmó; corrige o reintenta.")

    def show_interval_success(
        self, message: str, annotation: IntervalAnnotation
    ) -> None:
        if not isinstance(message, str):
            raise TypeError("El resultado de intervalo debe ser texto.")
        self._interval_editor.show_success(annotation)
        self._error.clear()
        self._state.setText(message)

    def set_catalog(
        self,
        active_path: str,
        definitions: Sequence[MarkerDefinition],
        selected_type_id: str | None = None,
    ) -> None:
        if not isinstance(active_path, str):
            raise TypeError("La ruta activa debe ser texto.")
        if not active_path:
            raise ValueError("La ruta activa no puede estar vacía.")
        values = tuple(definitions)
        if any(not isinstance(definition, MarkerDefinition) for definition in values):
            raise TypeError("El catálogo debe contener MarkerDefinition.")
        if selected_type_id is not None and not isinstance(selected_type_id, str):
            raise TypeError("El ID seleccionado debe ser texto o None.")

        self._active_path = active_path
        self._definitions = {definition.type_id: definition for definition in values}
        self._selected_point_event = None
        self._finish_create_mode()
        self._new.setEnabled(True)
        self._import_template.setEnabled(self._template_actions_enabled)
        self._export_template.setEnabled(self._template_actions_enabled)
        self._path.setText(active_path)
        self._error.clear()
        blocker = QSignalBlocker(self._list)
        self._list.clear()
        for definition in values:
            item = QListWidgetItem(definition.label)
            item.setData(Qt.ItemDataRole.UserRole, definition.type_id)
            item.setData(
                Qt.ItemDataRole.AccessibleTextRole,
                f"{definition.label}; ID {definition.type_id}; "
                f"{_kind_display_name(definition.kind)}",
            )
            item.setToolTip(
                f"{definition.type_id} · {_kind_display_name(definition.kind)}"
            )
            self._list.addItem(item)
        del blocker
        self._list.setEnabled(True)

        if not values:
            self._clear_editor()
            self._state.setText("El YAML activo no contiene tipos de marcador.")
            return
        row = 0
        if selected_type_id is not None:
            for index, definition in enumerate(values):
                if definition.type_id == selected_type_id:
                    row = index
                    break
        self._list.setCurrentRow(row)

    def show_update_error(self, message: str) -> None:
        if not isinstance(message, str):
            raise TypeError("El error del panel debe ser texto.")
        self._error.setText(message)
        if self._creating:
            self._state.setText("Alta pendiente; corrige o reintenta.")
        elif self._selected is not None:
            self._state.setText(
                f"Cambios pendientes para {self._selected.type_id}; corrige o reintenta."
            )
        self._refresh_save_state()

    def set_template_actions_enabled(self, enabled: bool) -> None:
        if not isinstance(enabled, bool):
            raise TypeError("enabled debe ser booleano.")
        self._template_actions_enabled = enabled
        self._import_template.setEnabled(enabled)
        self._export_template.setEnabled(enabled and self._active_path is not None)

    def show_template_error(self, message: str) -> None:
        if not isinstance(message, str):
            raise TypeError("El error de plantilla debe ser texto.")
        self._error.setText(message)
        self._state.setText("La operación de plantilla no se completó.")

    def show_template_success(self, message: str) -> None:
        if not isinstance(message, str):
            raise TypeError("El resultado de plantilla debe ser texto.")
        self._error.clear()
        self._state.setText(message)

    def show_fiducial_error(self, message: str) -> None:
        if not isinstance(message, str):
            raise TypeError("El error de fiducial debe ser texto.")
        self._error.setText(message)
        self._state.setText("La marca puntual no se confirmó; elige o reintenta.")

    def show_fiducial_success(self, message: str) -> None:
        if not isinstance(message, str):
            raise TypeError("El resultado de fiducial debe ser texto.")
        self._error.clear()
        self._state.setText(message)

    @pyqtSlot()
    def _begin_create(self) -> None:
        if self._active_path is None:
            return
        self._return_selection_id = (
            self._selected.type_id if self._selected is not None else None
        )
        self._creating = True
        self._selected = None
        self._selected_point_event = None
        self.fiducial_type_selected.emit(None)
        self._interval_editor.set_type(None)
        self._sync_apply_all_button()
        blocker = QSignalBlocker(self._list)
        self._list.setCurrentRow(-1)
        del blocker
        blockers = (
            QSignalBlocker(self._type_id),
            QSignalBlocker(self._new_kind),
            QSignalBlocker(self._label),
            QSignalBlocker(self._numeric_value),
        )
        self._type_id.setText("Se generará automáticamente al crear")
        self._new_kind.setCurrentIndex(0)
        self._kind_stack.setCurrentWidget(self._new_kind)
        self._label.setPlainText("")
        self._numeric_value.clear()
        del blockers
        self._type_id.setEnabled(True)
        self._new_kind.setEnabled(True)
        self._label.setEnabled(True)
        self._numeric_value.setEnabled(True)
        self._error.clear()
        self._new.setEnabled(False)
        self._save.setText("Crear tipo")
        self._save.setEnabled(False)
        self._cancel_create.show()
        self._state.setText("Completa geometría, etiqueta y valor del nuevo tipo.")
        self._new_kind.setFocus()

    @pyqtSlot()
    def _cancel_creation(self) -> None:
        if not self._creating or self._active_path is None:
            return
        selected_type_id = self._return_selection_id
        self.set_catalog(
            self._active_path,
            tuple(self._definitions.values()),
            selected_type_id=selected_type_id,
        )

    def _finish_create_mode(self) -> None:
        self._creating = False
        self._return_selection_id = None
        self._kind_stack.setCurrentWidget(self._kind)
        self._new_kind.setCurrentIndex(0)
        self._save.setText("Guardar cambios")
        self._cancel_create.hide()
        self._new.setEnabled(self._active_path is not None)

    @pyqtSlot(QListWidgetItem, QListWidgetItem)
    def _selection_changed(
        self,
        current: QListWidgetItem | None,
        _previous: QListWidgetItem | None,
    ) -> None:
        self._error.clear()
        if current is None:
            self._clear_editor()
            if self._active_path is not None and self._definitions:
                self._state.setText("Selecciona un tipo de marcador.")
            return
        self._finish_create_mode()
        type_id = current.data(Qt.ItemDataRole.UserRole)
        definition = self._definitions.get(type_id)
        if definition is None:
            raise RuntimeError("La selección no pertenece al catálogo activo.")
        self._selected = definition
        if (
            self._selected_point_event is not None
            and self._selected_point_event.type_id != definition.type_id
        ):
            self._selected_point_event = None
        self.fiducial_type_selected.emit(
            definition.type_id
            if definition.kind in (MarkerKind.FIDUCIAL, MarkerKind.POINT_EVENT)
            else None
        )
        self._interval_editor.set_type(
            definition.type_id if definition.kind is MarkerKind.INTERVAL else None
        )
        self._sync_apply_all_button()
        blockers = (
            QSignalBlocker(self._type_id),
            QSignalBlocker(self._kind),
            QSignalBlocker(self._label),
            QSignalBlocker(self._numeric_value),
        )
        self._type_id.setText(definition.type_id)
        self._kind.setText(_kind_display_name(definition.kind))
        self._label.setPlainText(definition.label)
        self._numeric_value.setText(str(definition.numeric_value))
        del blockers
        for editor in (self._type_id, self._kind, self._label, self._numeric_value):
            editor.setEnabled(True)
        self._state.setText(self._selection_status(definition))
        self._save.setEnabled(False)

    def _clear_editor(self) -> None:
        self._finish_create_mode()
        self._selected = None
        self._selected_point_event = None
        self.fiducial_type_selected.emit(None)
        self._interval_editor.set_type(None)
        self._sync_apply_all_button()
        blockers = (
            QSignalBlocker(self._type_id),
            QSignalBlocker(self._kind),
            QSignalBlocker(self._label),
            QSignalBlocker(self._numeric_value),
        )
        self._type_id.clear()
        self._kind.clear()
        self._label.setPlainText("")
        self._numeric_value.clear()
        del blockers
        for editor in (self._type_id, self._kind, self._label, self._numeric_value):
            editor.setEnabled(False)
        self._save.setEnabled(False)

    def _sync_apply_all_button(self) -> None:
        definition = self._selected
        if definition is None:
            self._apply_all.setEnabled(False)
            self._apply_all.hide()
            return
        if definition.kind is MarkerKind.INTERVAL:
            self._apply_all.setToolTip(
                "Selecciona un intervalo guardado. Confirma o cancela los cambios "
                "pendientes antes de crear copias independientes en los demás canales."
            )
            self._apply_all.show()
            return
        if definition.kind is MarkerKind.POINT_EVENT:
            target = self._selected_point_event
            self._apply_all.setEnabled(
                self._channel_count > 1
                and target is not None
                and target.type_id == definition.type_id
            )
            self._apply_all.setToolTip(
                "Selecciona un evento temporal puntual confirmado para crear "
                "copias independientes en los demás canales."
            )
            self._apply_all.show()
            return
        self._apply_all.setEnabled(False)
        self._apply_all.hide()

    @pyqtSlot()
    def _request_point_event_apply_all(self) -> None:
        target = self._selected_point_event
        if (
            self._apply_all.isEnabled()
            and target is not None
            and self._selected is not None
            and self._selected.kind is MarkerKind.POINT_EVENT
            and target.type_id == self._selected.type_id
        ):
            self.point_event_apply_all_requested.emit(
                ApplyPointEventToAllRequest(target.annotation_id)
            )

    @pyqtSlot()
    def _editor_changed(self) -> None:
        self._error.clear()
        self._refresh_save_state()

    def _refresh_save_state(self) -> None:
        if self._creating:
            ready = (
                isinstance(self._new_kind.currentData(), MarkerKind)
                and self._label.exactText() != ""
                and self._numeric_value.text().strip() != ""
            )
            self._save.setEnabled(ready)
            if not self._error.text():
                self._state.setText(
                    "Nuevo tipo listo para crear."
                    if ready
                    else "Completa geometría, etiqueta y valor del nuevo tipo."
                )
            return
        dirty = self._is_dirty()
        self._save.setEnabled(dirty)
        if self._selected is not None and not self._error.text():
            if dirty:
                self._state.setText(f"Cambios pendientes para {self._selected.type_id}.")
            else:
                self._state.setText(self._selection_status(self._selected))

    @staticmethod
    def _selection_status(definition: MarkerDefinition) -> str:
        if definition.kind is MarkerKind.FIDUCIAL:
            return (
                f"Fiducial de amplitud seleccionado: {definition.type_id}; "
                "haz clic sobre un canal para crearlo."
            )
        if definition.kind is MarkerKind.POINT_EVENT:
            return (
                f"Evento temporal puntual seleccionado: {definition.type_id}; "
                "haz clic sobre un canal para crearlo."
            )
        return f"Tipo seleccionado: {definition.type_id}; no crea fiduciales."

    def _is_dirty(self) -> bool:
        return self._selected is not None and (
            self._label.exactText() != self._selected.label
            or self._numeric_value.text() != str(self._selected.numeric_value)
        )

    @pyqtSlot()
    def _request_update(self) -> None:
        if self._creating:
            kind = self._new_kind.currentData()
            if not isinstance(kind, MarkerKind):
                self.show_update_error("Selecciona una geometría.")
                self._new_kind.setFocus()
                return
            try:
                numeric_value = _parse_numeric_value(self._numeric_value.text())
            except ValueError as error:
                self.show_update_error(str(error))
                self._numeric_value.setFocus()
                return
            command = CreateMarkerDefinition(
                kind=kind,
                label=self._label.exactText(),
                numeric_value=numeric_value,
            )
            self.create_requested.emit(command)
            return
        if self._selected is None or not self._is_dirty():
            return
        try:
            numeric_value = _parse_numeric_value(self._numeric_value.text())
        except ValueError as error:
            self.show_update_error(str(error))
            self._numeric_value.setFocus()
            return
        command = UpdateMarkerDefinition(
            type_id=self._selected.type_id,
            label=self._label.exactText(),
            numeric_value=numeric_value,
        )
        self.update_requested.emit(command)
