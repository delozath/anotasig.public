"""Borrador Qt de intervalos; adapta segundos/clics sin persistir por sí mismo."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_FLOOR
from math import isfinite

from PyQt6.QtCore import QSignalBlocker, Qt, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QFocusEvent, QKeyEvent, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from anotasig.domain import IntervalAnnotation
from anotasig.ports import (
    ApplyIntervalToAllRequest,
    CreateIntervalRequest,
    UpdateIntervalRequest,
)


class _EndpointLineEdit(QLineEdit):
    """Notificar el campo que el humano eligió, sin acoplarlo al visor."""

    focused = pyqtSignal()
    cancel_requested = pyqtSignal()

    def focusInEvent(self, event: QFocusEvent) -> None:
        super().focusInEvent(event)
        self.focused.emit()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.cancel_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)


@dataclass(frozen=True, slots=True)
class IntervalInteractionMode:
    """Estado visual que la vista de señales necesita para interpretar gestos."""

    mode: str | None
    channel_index: int | None
    annotation_id: str | None


@dataclass(frozen=True, slots=True)
class IntervalDraftPreview:
    """Geometría Qt pendiente; nunca constituye una orden de persistencia."""

    type_id: str
    channel_index: int
    annotation_id: str | None
    start_index: int | None
    end_exclusive: int | None


def _quantize_seconds(text: str, fs_hz: int | float, sample_count: int) -> int:
    """Aplicar P01: nearest con empate ascendente, sin recorte."""

    token = text.strip()
    if not token or any(character.isspace() for character in token):
        raise ValueError("Introduce segundos con sintaxis decimal.")
    try:
        seconds = Decimal(token)
    except InvalidOperation as error:
        raise ValueError("Los segundos no tienen una sintaxis decimal válida.") from error
    if not seconds.is_finite() or seconds < 0:
        raise ValueError("Los segundos deben ser no negativos y finitos.")
    sampling_rate = Decimal(str(fs_hz))
    scaled = seconds * sampling_rate
    if scaled > sample_count:
        raise ValueError("El tiempo está fuera de la frontera del estudio.")
    return int((scaled + Decimal("0.5")).to_integral_value(rounding=ROUND_FLOOR))


class IntervalEditor(QWidget):
    """Mantener un único borrador sincronizado para texto, clic y arrastre."""

    interaction_changed = pyqtSignal(object)
    target_changed = pyqtSignal(object)
    draft_changed = pyqtSignal(object)
    create_requested = pyqtSignal(CreateIntervalRequest)
    update_requested = pyqtSignal(UpdateIntervalRequest)
    apply_all_requested = pyqtSignal(ApplyIntervalToAllRequest)
    copy_limits_requested = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("interval_editor")
        self._type_id: str | None = None
        self._annotation_id: str | None = None
        self._confirmed_interval: IntervalAnnotation | None = None
        self._channel_count = 0
        self._sample_count = 0
        self._fs_hz: int | float | None = None
        self._copy_source_mode = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 8, 0, 0)
        title = QLabel("Intervalo en un canal", self)
        title.setObjectName("interval_editor_title")
        title_font = title.font()
        title_font.setBold(True)
        title.setFont(title_font)
        layout.addWidget(title)

        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self._channel = QComboBox(self)
        self._channel.setObjectName("interval_channel")
        self._channel.setAccessibleName("Canal del intervalo")
        self._channel.currentIndexChanged.connect(self._draft_changed)
        form.addRow("Canal:", self._channel)
        self._start = _EndpointLineEdit(self)
        self._start.setObjectName("interval_start_seconds")
        self._start.setAccessibleName("Inicio del intervalo en segundos")
        self._start.setPlaceholderText("segundos")
        self._start.textChanged.connect(self._draft_changed)
        self._start.focused.connect(
            lambda: self._activate_endpoint_from_input("start")
        )
        self._start.textEdited.connect(
            lambda _text: self._activate_endpoint_from_input("start")
        )
        self._start.cancel_requested.connect(self.cancel_pending_edit)
        form.addRow("Inicio (s):", self._start)
        self._end = _EndpointLineEdit(self)
        self._end.setObjectName("interval_end_seconds")
        self._end.setAccessibleName("Fin exclusivo del intervalo en segundos")
        self._end.setPlaceholderText("segundos")
        self._end.textChanged.connect(self._draft_changed)
        self._end.focused.connect(
            lambda: self._activate_endpoint_from_input("end")
        )
        self._end.textEdited.connect(
            lambda _text: self._activate_endpoint_from_input("end")
        )
        self._end.cancel_requested.connect(self.cancel_pending_edit)
        form.addRow("Fin exclusivo (s):", self._end)
        layout.addLayout(form)

        modes = QGridLayout()
        self._select_interval = QPushButton("Seleccionar intervalo", self)
        self._select_interval.setObjectName("select_interval_mode")
        self._select_start = QPushButton("Marcar inicio", self)
        self._select_start.setObjectName("select_interval_start")
        self._select_start.setAccessibleName("Seleccionar inicio del intervalo")
        self._select_end = QPushButton("Marcar fin", self)
        self._select_end.setObjectName("select_interval_end")
        self._select_end.setAccessibleName("Seleccionar fin exclusivo del intervalo")
        self._mode_group = QButtonGroup(self)
        self._mode_group.setExclusive(True)
        for button, mode in (
            (self._select_interval, "select"),
            (self._select_start, "start"),
            (self._select_end, "end"),
        ):
            button.setCheckable(True)
            button.clicked.connect(lambda checked=False, mode=mode: self._mode_clicked(mode))
            self._mode_group.addButton(button)
        modes.addWidget(self._select_interval, 0, 0, 1, 2)
        modes.addWidget(self._select_start, 1, 0)
        modes.addWidget(self._select_end, 1, 1)
        layout.addLayout(modes)

        self._preview = QLabel("Introduce o selecciona ambos límites.", self)
        self._preview.setObjectName("interval_preview")
        self._preview.setWordWrap(True)
        layout.addWidget(self._preview)
        self._validation = QLabel("", self)
        self._validation.setObjectName("interval_validation")
        self._validation.setWordWrap(True)
        layout.addWidget(self._validation)

        actions = QHBoxLayout()
        self._new = QPushButton("Nuevo intervalo", self)
        self._new.setObjectName("new_interval")
        self._new.clicked.connect(self.begin_new)
        actions.addWidget(self._new)
        self._confirm = QPushButton("Confirmar", self)
        self._confirm.setObjectName("confirm_interval")
        self._confirm.setAccessibleName("Confirmar intervalo")
        self._confirm.setToolTip("Guardar el intervalo con los límites indicados")
        self._confirm.clicked.connect(self._confirm_draft)
        actions.addWidget(self._confirm)
        layout.addLayout(actions)
        self._cancel_shortcut = QShortcut(QKeySequence("Esc"), self)
        self._cancel_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._cancel_shortcut.activated.connect(self.cancel_pending_edit)
        self._apply_all = QPushButton("Aplicar a todos los canales", self)
        self._apply_all.setObjectName("apply_interval_to_all")
        self._apply_all.setToolTip(
            "Selecciona un intervalo guardado. Confirma o cancela los cambios "
            "pendientes antes de crear copias independientes en los demás canales."
        )
        self._apply_all.setStyleSheet("color: black;")
        self._apply_all.setEnabled(False)
        self._apply_all.clicked.connect(self._apply_to_all)
        layout.addWidget(self._apply_all)
        self._copy_limits = QPushButton("Copiar límites…", self)
        self._copy_limits.setObjectName("copy_interval_limits")
        self._copy_limits.setAccessibleName("Copiar límites de otro intervalo")
        self._copy_limits.setCheckable(True)
        self._copy_limits.setToolTip(
            "Activa y haz clic en el intervalo del que quieres copiar los tiempos. "
            "Confirma o cancela los cambios pendientes antes de copiar sus límites."
        )
        self._copy_limits.setEnabled(False)
        self._copy_limits.clicked.connect(self._request_copy_limits)
        layout.addWidget(self._copy_limits)
        self.hide()

    def set_context(
        self,
        channel_count: int,
        sample_count: int,
        fs_hz: int | float,
        channel_names: tuple[str | None, ...] | None = None,
    ) -> None:
        if (
            isinstance(channel_count, bool)
            or not isinstance(channel_count, int)
            or channel_count <= 0
        ):
            raise ValueError("channel_count debe ser un entero positivo.")
        if (
            isinstance(sample_count, bool)
            or not isinstance(sample_count, int)
            or sample_count <= 0
        ):
            raise ValueError("sample_count debe ser un entero positivo.")
        if (
            isinstance(fs_hz, bool)
            or not isinstance(fs_hz, (int, float))
            or not isfinite(fs_hz)
            or fs_hz <= 0
        ):
            raise ValueError("fs_hz debe ser positivo y finito.")
        if channel_names is None:
            names = (None,) * channel_count
        else:
            if not isinstance(channel_names, tuple):
                raise TypeError("channel_names debe ser una tupla o None.")
            if len(channel_names) != channel_count:
                raise ValueError("channel_names debe contener un nombre por canal.")
            if any(name is not None and not isinstance(name, str) for name in channel_names):
                raise TypeError("Cada nombre de canal debe ser una cadena o None.")
            names = channel_names
        self._channel_count = channel_count
        self._sample_count = sample_count
        self._fs_hz = fs_hz
        self._channel.clear()
        for index, name in enumerate(names):
            text = name.strip() if name is not None else ""
            self._channel.addItem(
                text or f"Canal {index + 1} · índice {index}",
                index,
            )
        self._refresh()

    def clear_context(self) -> None:
        self._type_id = None
        self._annotation_id = None
        self._confirmed_interval = None
        self._channel_count = 0
        self._sample_count = 0
        self._fs_hz = None
        self._channel.clear()
        self._start.clear()
        self._end.clear()
        self._apply_all.setEnabled(False)
        self.hide()
        self._emit_interaction(None)
        self.target_changed.emit(None)
        self.draft_changed.emit(None)

    def set_type(self, type_id: str | None) -> None:
        if type_id is not None and (not isinstance(type_id, str) or type_id == ""):
            raise ValueError("type_id debe ser texto no vacío o None.")
        self._type_id = type_id
        if type_id is None:
            self._annotation_id = None
            self._confirmed_interval = None
            self._apply_all.setEnabled(False)
            self.hide()
            self._emit_interaction(None)
            self.target_changed.emit(None)
            self.draft_changed.emit(None)
            return
        self.show()
        self.begin_new()

    def take_apply_all_button(self, parent: QWidget) -> QPushButton:
        """Reubicar el único botón para compartirlo con eventos puntuales."""

        if not isinstance(parent, QWidget):
            raise TypeError("parent debe ser QWidget.")
        if self._apply_all.parent() is not self:
            raise RuntimeError("El botón Aplicar a todos ya fue reubicado.")
        layout = self.layout()
        if layout is None:
            raise RuntimeError("El editor de intervalos no tiene layout.")
        layout.removeWidget(self._apply_all)
        self._apply_all.setParent(parent)
        return self._apply_all

    @pyqtSlot()
    def begin_new(self) -> None:
        if self._type_id is None or self._fs_hz is None:
            return
        self._annotation_id = None
        self._confirmed_interval = None
        self._channel.setEnabled(True)
        self._start.clear()
        self._end.clear()
        self._select_start.setChecked(True)
        self.target_changed.emit(None)
        self._emit_interaction("start")
        self._refresh()

    def load_interval(self, annotation: IntervalAnnotation) -> None:
        if not isinstance(annotation, IntervalAnnotation):
            raise TypeError("Se requiere IntervalAnnotation.")
        if self._fs_hz is None or self._type_id != annotation.type_id:
            raise ValueError("El intervalo no pertenece al editor activo.")
        blockers = (
            QSignalBlocker(self._channel),
            QSignalBlocker(self._start),
            QSignalBlocker(self._end),
        )
        self._confirmed_interval = annotation
        self._annotation_id = annotation.annotation_id
        self._channel.setCurrentIndex(annotation.channel_index)
        self._channel.setEnabled(False)
        self._start.setText(self._seconds_text(annotation.start_index))
        self._end.setText(self._seconds_text(annotation.end_exclusive))
        del blockers
        self._select_interval.setChecked(True)
        self.target_changed.emit(annotation.annotation_id)
        self._emit_interaction("select")
        self._refresh()

    def apply_boundary(self, channel_index: int, boundary_index: int) -> None:
        if any(
            isinstance(value, bool) or not isinstance(value, int)
            for value in (channel_index, boundary_index)
        ):
            raise TypeError("Canal y límite deben ser enteros.")
        mode = self.mode
        if mode not in ("start", "end") or self._fs_hz is None:
            return
        if not 0 <= channel_index < self._channel_count:
            raise ValueError("El canal está fuera del estudio.")
        if not 0 <= boundary_index <= self._sample_count:
            raise ValueError("El límite está fuera del estudio.")
        if self._annotation_id is not None and channel_index != self.channel_index:
            return
        if self._annotation_id is None:
            self._channel.setCurrentIndex(channel_index)
        editor = self._start if mode == "start" else self._end
        editor.setText(self._seconds_text(boundary_index))
        if self._annotation_id is None and mode == "start":
            self.activate_endpoint("end")
            self._end.setFocus()
        else:
            editor.setFocus()
        self._refresh()

    def activate_endpoint(self, endpoint: str) -> None:
        if endpoint not in ("start", "end"):
            raise ValueError("endpoint debe ser start o end.")
        button = self._select_start if endpoint == "start" else self._select_end
        button.setChecked(True)
        self._emit_interaction(endpoint)
        self._refresh()

    @pyqtSlot()
    def cancel_pending_edit(self) -> None:
        if self._type_id is None or self._fs_hz is None:
            return
        field_had_focus = self._start.hasFocus() or self._end.hasFocus()
        confirmed = self._confirmed_interval
        blockers = (
            QSignalBlocker(self._channel),
            QSignalBlocker(self._start),
            QSignalBlocker(self._end),
        )
        if confirmed is None:
            self._annotation_id = None
            self._channel.setEnabled(True)
            self._start.clear()
            self._end.clear()
            target = None
        else:
            self._annotation_id = confirmed.annotation_id
            self._channel.setCurrentIndex(confirmed.channel_index)
            self._channel.setEnabled(False)
            self._start.setText(self._seconds_text(confirmed.start_index))
            self._end.setText(self._seconds_text(confirmed.end_exclusive))
            target = confirmed.annotation_id
        del blockers
        self._select_interval.setChecked(True)
        if field_had_focus:
            self._select_interval.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self._validation.clear()
        self.target_changed.emit(target)
        self._emit_interaction("select")
        self._refresh()

    def _activate_endpoint_from_input(self, endpoint: str) -> None:
        if (
            self._type_id is not None
            and self._fs_hz is not None
            and self.mode != endpoint
        ):
            self.activate_endpoint(endpoint)

    @property
    def mode(self) -> str | None:
        if self._copy_source_mode:
            return "copy"
        if self._select_interval.isChecked():
            return "select"
        if self._select_start.isChecked():
            return "start"
        if self._select_end.isChecked():
            return "end"
        return None

    @property
    def channel_index(self) -> int | None:
        value = self._channel.currentData()
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    @property
    def annotation_id(self) -> str | None:
        return self._annotation_id

    def show_error(self, message: str) -> None:
        if not isinstance(message, str):
            raise TypeError("El error debe ser texto.")
        self._validation.setText(message)

    def show_success(self, annotation: IntervalAnnotation) -> None:
        self.load_interval(annotation)
        self._validation.clear()

    @pyqtSlot()
    def _draft_changed(self) -> None:
        if self._copy_source_mode:
            self._emit_interaction("select")
        self._validation.clear()
        self._refresh()
        if self.mode in ("start", "end"):
            self._emit_interaction(self.mode)

    def _mode_clicked(self, mode: str) -> None:
        if mode == "select":
            self.cancel_pending_edit()
            return
        self._emit_interaction(mode)
        self._refresh()

    def _emit_interaction(self, mode: str | None) -> None:
        if mode != "copy":
            if self._copy_source_mode:
                self._validation.clear()
            self._copy_source_mode = False
            self._copy_limits.setChecked(False)
        self.interaction_changed.emit(
            IntervalInteractionMode(
                mode=mode,
                channel_index=(
                    self.channel_index
                    if self._annotation_id is not None
                    and mode in ("start", "end")
                    else None
                ),
                annotation_id=self._annotation_id,
            )
        )

    def _indices(self) -> tuple[int, int]:
        if self._fs_hz is None:
            raise ValueError("No hay estudio activo para cuantizar.")
        return (
            _quantize_seconds(self._start.text(), self._fs_hz, self._sample_count),
            _quantize_seconds(self._end.text(), self._fs_hz, self._sample_count),
        )

    def _optional_boundary(self, editor: QLineEdit) -> int | None:
        if self._fs_hz is None or not editor.text().strip():
            return None
        try:
            return _quantize_seconds(
                editor.text(), self._fs_hz, self._sample_count
            )
        except ValueError:
            return None

    def _emit_draft_preview(self) -> None:
        channel_index = self.channel_index
        if (
            self.mode in ("select", "copy")
            or self._type_id is None
            or self._fs_hz is None
            or channel_index is None
        ):
            self.draft_changed.emit(None)
            return
        self.draft_changed.emit(
            IntervalDraftPreview(
                type_id=self._type_id,
                channel_index=channel_index,
                annotation_id=self._annotation_id,
                start_index=self._optional_boundary(self._start),
                end_exclusive=self._optional_boundary(self._end),
            )
        )

    def _refresh(self) -> None:
        try:
            self._confirm.setEnabled(False)
            self._apply_all.setEnabled(False)
            self._copy_limits.setEnabled(False)
            if self._type_id is None or self._fs_hz is None:
                self._preview.setText("Sin estudio o tipo de intervalo activo.")
                return
            if not self._start.text().strip() or not self._end.text().strip():
                self._preview.setText("Introduce o selecciona ambos límites.")
                return
            try:
                start_index, end_exclusive = self._indices()
            except ValueError as error:
                self._preview.setText(str(error))
                return
            if start_index >= end_exclusive:
                self._preview.setText(
                    "Intervalo inválido: el inicio debe ser menor que el fin exclusivo."
                )
                return
            self._preview.setText(
                f"[{start_index}, {end_exclusive}) · "
                f"{end_exclusive - start_index} muestras"
            )
            self._confirm.setEnabled(self.channel_index is not None and not self._copy_source_mode)
            confirmed = self._confirmed_interval
            unchanged_selection = (
                confirmed is not None
                and self._annotation_id == confirmed.annotation_id
                and (start_index, end_exclusive) == (
                    confirmed.start_index, confirmed.end_exclusive
                )
            )
            self._apply_all.setEnabled(self._channel_count > 1 and unchanged_selection and not self._copy_source_mode)
            self._copy_limits.setEnabled(unchanged_selection)
        finally:
            self._emit_draft_preview()

    @pyqtSlot()
    def _confirm_draft(self) -> None:
        if not self._confirm.isEnabled() or self._type_id is None:
            return
        start_index, end_exclusive = self._indices()
        if self._annotation_id is None:
            self.create_requested.emit(
                CreateIntervalRequest(
                    type_id=self._type_id,
                    channel_index=self.channel_index,
                    start_index=start_index,
                    end_exclusive=end_exclusive,
                )
            )
            return
        self.update_requested.emit(
            UpdateIntervalRequest(
                annotation_id=self._annotation_id,
                start_index=start_index,
                end_exclusive=end_exclusive,
            )
        )

    @pyqtSlot()
    def _apply_to_all(self) -> None:
        if self._apply_all.isEnabled() and self._annotation_id is not None:
            self.apply_all_requested.emit(ApplyIntervalToAllRequest(self._annotation_id))

    @pyqtSlot()
    def _request_copy_limits(self) -> None:
        if self._copy_limits.isEnabled() and self._annotation_id is not None:
            if self._copy_source_mode:
                self.cancel_pending_edit()
                return
            self._copy_source_mode = True
            self._copy_limits.setChecked(True)
            self._select_interval.setChecked(True)
            self._emit_interaction("copy")
            self._refresh()
            self._validation.setText("Haz clic en el intervalo del que quieres copiar los tiempos. Esc cancela.")
            self.copy_limits_requested.emit(self._annotation_id)

    def _seconds_text(self, boundary_index: int) -> str:
        if self._fs_hz is None:
            raise RuntimeError("No hay frecuencia activa.")
        return str(boundary_index / self._fs_hz)
