"""Adaptador Qt de canales apilados, con tiempo común y scroll vertical."""

import argparse
from hashlib import sha256
import sys
from collections.abc import Sequence
from functools import partial

from PyQt6.QtCore import QPoint, QRect, QRectF, QSignalBlocker, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QApplication, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QToolButton, QVBoxLayout, QWidget

from anotasig.domain import (
    Channel,
    FiducialAnnotation,
    IntervalAnnotation,
    MarkerDefinition,
    MarkerKind,
    Study,
)
from anotasig.ports import (
    CreateFiducialRequest,
    DeleteIntervalRequest,
    DeleteFiducialRequest,
    MoveFiducialRequest,
)

from .render_cache import RenderWorker
from .interval_editor import IntervalDraftPreview, IntervalInteractionMode
from .shell import StudyWindow
from .viewer import SignalView, _checked_range, _labels, _zoomed_range


def _marker_color(type_id: str, used: set[str]) -> str:
    """Obtener el primer color determinista que no esté registrado."""

    seed = int.from_bytes(sha256(type_id.encode("utf-8")).digest()[:8], "big")
    attempt = 0
    while True:
        hue = (seed + attempt * 137) % 360
        saturation = 175 + ((seed // 360 + attempt * 17) % 65)
        value = 165 + ((seed // (360 * 65) + attempt * 29) % 70)
        color = QColor.fromHsv(hue, saturation, value).name()
        if color not in used:
            return color
        attempt += 1


def _marker_colors(type_ids: Sequence[str]) -> dict[str, str]:
    """Asignar colores deterministas y sin colisiones para los tipos presentes."""

    colors: dict[str, str] = {}
    used: set[str] = set()
    for type_id in sorted(set(type_ids)):
        color = _marker_color(type_id, used)
        colors[type_id] = color
        used.add(color)
    return colors


class _AlignedSignalView(SignalView):
    """Compartir márgenes de S08a sin cambiar su escala ni su pintura."""

    def __init__(self, parent: QWidget, worker: RenderWorker) -> None:
        super().__init__(parent, _worker=worker)
        self._render_priority = 1
        self._peers: tuple[_AlignedSignalView, ...] = (self,)

    def _plot_rect(self) -> QRectF:
        # Detalle privado del adaptador: el rectángulo natural de SignalView
        # reserva texto según cada escala. Usar los mayores márgenes evita
        # que etiquetas de distinta anchura desplacen el mismo tiempo.
        natural = SignalView._plot_rect(self)
        areas = tuple((peer, SignalView._plot_rect(peer)) for peer in self._peers)
        left = max(area.left() for _, area in areas)
        right = max(peer.width() - area.right() for peer, area in areas)
        return QRectF(left, natural.top(), max(1, self.width() - left - right), natural.height())


class StudyView(QWidget):
    """Mostrar un Study original y conservar el previo si la entrada falla."""

    fiducial_requested = pyqtSignal(CreateFiducialRequest)
    fiducial_move_requested = pyqtSignal(MoveFiducialRequest)
    fiducial_delete_requested = pyqtSignal(DeleteFiducialRequest)
    interval_delete_requested = pyqtSignal(DeleteIntervalRequest)
    interval_delete_blocked = pyqtSignal()
    point_annotation_selected = pyqtSignal(str)
    interval_selected = pyqtSignal(str)
    interval_copy_source_selected = pyqtSignal(str, str)
    interval_boundary_requested = pyqtSignal(int, int)
    interval_endpoint_activated = pyqtSignal(str)
    interval_cancel_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("study_view")
        self.setMinimumSize(460, 320)
        self._study: Study[float] | None = None
        self._visible_range: tuple[int, int] | None = None
        self._views: tuple[_AlignedSignalView, ...] = ()
        self._channel_rows: tuple[tuple[QLabel, _AlignedSignalView], ...] = ()
        self._visible_channel_indices: tuple[int, ...] = ()
        self._fiducial_type_id: str | None = None
        self._annotations: tuple[FiducialAnnotation | IntervalAnnotation, ...] = ()
        self._selected_fiducial_id: str | None = None
        self._selected_interval_id: str | None = None
        self._interval_interaction = IntervalInteractionMode(None, None, None)
        self._interval_draft: IntervalDraftPreview | None = None
        self._annotation_mode_active = False
        self._annotation_mode_finished_explicitly = False
        self._marker_color_by_type: dict[str, str] = {}
        self._used_marker_colors: set[str] = set()
        self._render_worker = RenderWorker()
        self.destroyed.connect(self._render_worker.cancel_all)
        QApplication.instance().aboutToQuit.connect(self._cancel_render)
        self._priority_timer = QTimer(self)
        self._priority_timer.setSingleShot(True)
        self._priority_timer.timeout.connect(self._prioritize_rows)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        toolbar = QFrame(self)
        self._navigation_toolbar = toolbar
        toolbar.setObjectName("signal_navigation_toolbar")
        toolbar.setAccessibleName("Navegación de la señal")
        toolbar.setFrameShape(QFrame.Shape.StyledPanel)
        controls = QHBoxLayout(toolbar)
        controls.setContentsMargins(8, 4, 8, 4)
        controls.setSpacing(4)
        self._zoom_in = QPushButton("+", self)
        self._zoom_out = QPushButton("−", self)
        self._zoom_all = QPushButton("Todo", self)
        for name, button in (("zoom_in", self._zoom_in), ("zoom_out", self._zoom_out), ("zoom_all", self._zoom_all)):
            button.setObjectName(name)
        self._zoom_in.setAccessibleName("Acercar la señal")
        self._zoom_in.setStyleSheet("color: black;")
        self._zoom_out.setAccessibleName("Alejar la señal")
        self._zoom_out.setStyleSheet("color: black;")
        self._zoom_all.setAccessibleName("Ver toda la señal")
        self._zoom_all.setStyleSheet("color: black;")
        self._zoom_in.setToolTip("Acercar la señal · también Ctrl+rueda")
        self._zoom_out.setToolTip("Alejar la señal · también Ctrl+rueda")
        self._zoom_all.setToolTip("Mostrar toda la duración del estudio")
        self._zoom_in.setFixedWidth(32)
        self._zoom_out.setFixedWidth(32)
        self._zoom_in.clicked.connect(lambda: self.zoom(True))
        self._zoom_out.clicked.connect(lambda: self.zoom(False))
        self._zoom_all.clicked.connect(self.show_all)
        self._finish_editing = QPushButton("Navegar", self)
        self._finish_editing.setObjectName("finish_annotation_editing")
        self._finish_editing.setAccessibleName(
            "Finalizar edición y volver a navegación"
        )
        self._finish_editing.setStyleSheet("color: black;")
        self._finish_editing.setToolTip(
            "Conserva la selección y el borrador; el arrastre vuelve a desplazar el tiempo."
        )
        self._finish_editing.clicked.connect(self.finish_annotation_editing)
        toolbutton_style = """
        QToolButton {
            color: black;
            background-color: white;
            border: 1px solid #B0B0B0;
            border-radius: 4px;
        }

        QToolButton:hover {
            background-color: #EAEAEA;
            color: black;
        }

        QToolButton:pressed {
            background-color: #D0D0D0;
            color: black;
        }

        QToolButton:disabled {
            background-color: white;
            color: black;
            border: 1px solid #B0B0B0;
        }
        """
        self._time_previous = QToolButton(self)
        self._time_previous.setStyleSheet(toolbutton_style)
        self._time_next = QToolButton(self)
        self._time_next.setStyleSheet(toolbutton_style)
        for name, button, arrow, direction, action in (
            ("time_previous", self._time_previous, Qt.ArrowType.LeftArrow, -1, "Retroceder"),
            ("time_next", self._time_next, Qt.ArrowType.RightArrow, 1, "Avanzar"),
        ):
            button.setObjectName(name)
            button.setArrowType(arrow)
            button.clicked.connect(lambda checked=False, direction=direction: self.shift_time(direction))
        self._time_shift_label = QLabel("Avance:", self)
        self._time_shift_label.setObjectName("time_shift_label")
        self._time_shift_percentage = QComboBox(self)
        self._time_shift_percentage.setObjectName("time_shift_percentage")
        self._time_shift_percentage.setAccessibleName(
            "Porcentaje de avance temporal"
        )
        self._time_shift_percentage.setToolTip(
            "Porcentaje del tiempo visible que avanzan las flechas"
        )
        self._time_shift_percentage.setStyleSheet("color: black;")
        for percentage in range(10, 101, 10):
            self._time_shift_percentage.addItem(f"{percentage} %", percentage)
        self._time_shift_percentage.setCurrentIndex(
            self._time_shift_percentage.findData(20)
        )
        self._time_shift_percentage.setFixedWidth(68)
        self._time_shift_label.setBuddy(self._time_shift_percentage)
        self._range_label = QLabel("Tiempo: sin estudio", self)
        self._range_label.setObjectName("zoom_range")
        self._range_label.setWordWrap(True)
        controls.addWidget(self._range_label, 1)
        controls.addWidget(self._zoom_out)
        controls.addWidget(self._zoom_in)
        controls.addWidget(self._zoom_all)
        controls.addSpacing(8)
        controls.addWidget(self._time_shift_label)
        controls.addWidget(self._time_shift_percentage)
        controls.addWidget(self._time_previous)
        controls.addWidget(self._time_next)
        controls.addSpacing(8)
        controls.addWidget(self._finish_editing)
        layout.addWidget(toolbar)
        help_label = QLabel(self)
        self._navigation_help = help_label
        help_label.setWordWrap(True)
        help_label.setObjectName("navigation_help_text")
        help_label.hide()
        self._time_shift_percentage.currentIndexChanged.connect(
            self._update_time_shift_description
        )
        self._update_time_shift_description()
        self._scroll = QScrollArea(self)
        self._scroll.setObjectName("study_scroll_area")
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.verticalScrollBar().valueChanged.connect(self._prioritize_rows)
        empty = QLabel("Sin estudio")
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._scroll.setWidget(empty)
        layout.addWidget(self._scroll, 1)
        self._update_zoom_controls()

    def set_study(self, study: Study[float]) -> None:
        """Validar todos los canales con S08a antes de sustituir la vista."""

        if not isinstance(study, Study):
            raise TypeError("Se requiere un Study.")
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        views: list[_AlignedSignalView] = []
        channel_rows: list[tuple[QLabel, _AlignedSignalView]] = []
        try:
            for index, channel in enumerate(study.channels):
                label = QLabel(
                    channel.name or f"Canal {index + 1} · índice {index}",
                    content,
                )
                label.setObjectName(f"channel_label_{index}")
                label.setContentsMargins(16, 0, 0, 0)
                layout.addWidget(label)
                view = _AlignedSignalView(content, self._render_worker)
                view.setObjectName(f"study_channel_{index}")
                view.set_channel(channel)
                view.set_annotation_mode_active(False)
                view.zoom_requested.connect(self.zoom)
                view.pan_requested.connect(partial(self._pan_from_row, view))
                view.interval_autoscroll_requested.connect(
                    partial(self._autoscroll_interval, view)
                )
                view.sample_clicked.connect(
                    partial(self._request_fiducial, index)
                )
                view.fiducial_selected.connect(self._select_fiducial)
                view.fiducial_move_requested.connect(self._request_fiducial_move)
                view.fiducial_delete_requested.connect(
                    self._request_fiducial_delete
                )
                view.interval_selected.connect(self._select_interval)
                view.interval_delete_requested.connect(
                    self._request_interval_delete
                )
                view.interval_delete_blocked.connect(
                    self.interval_delete_blocked.emit
                )
                view.interval_boundary_requested.connect(
                    partial(self._request_interval_boundary, index)
                )
                view.interval_endpoint_activated.connect(
                    self.interval_endpoint_activated.emit
                )
                view.interval_cancel_requested.connect(
                    self.interval_cancel_requested.emit
                )
                layout.addWidget(view, 1)
                views.append(view)
                channel_rows.append((label, view))
        except (TypeError, ValueError):
            content.deleteLater()
            raise

        aligned = tuple(views)
        for view in aligned:
            view._peers = aligned
            view._refresh_cache()
        for view in self._views:
            view._cancel_render()
        # setWidget destruye filas anteriores y modifica el scrollbar; sus
        # señales no deben inspeccionar widgets a mitad de la sustitución.
        with QSignalBlocker(self._scroll.verticalScrollBar()):
            self._scroll.setWidget(content)
        self._views = aligned
        self._channel_rows = tuple(channel_rows)
        self._study = study
        self._visible_channel_indices = tuple(range(study.channel_count))
        self._visible_range = (0, study.sample_count - 1)
        self._annotations = ()
        self._selected_fiducial_id = None
        self._selected_interval_id = None
        self._interval_interaction = IntervalInteractionMode(None, None, None)
        self._interval_draft = None
        self._annotation_mode_active = False
        self._annotation_mode_finished_explicitly = False
        self._marker_color_by_type = {}
        self._used_marker_colors = set()
        self.set_fiducial_type(None)
        self._update_zoom_controls()
        self._priority_timer.start(0)

    @property
    def visible_channel_indices(self) -> tuple[int, ...]:
        return self._visible_channel_indices

    def set_visible_channels(self, channel_indices: tuple[int, ...]) -> None:
        """Ocultar filas sin alterar el Study ni sus índices canónicos."""

        if not isinstance(channel_indices, tuple):
            raise TypeError("channel_indices debe ser una tupla.")
        if self._study is None:
            raise ValueError("No hay estudio para seleccionar canales visibles.")
        if not channel_indices:
            raise ValueError("Debe permanecer al menos un canal visible.")
        previous = -1
        for channel_index in channel_indices:
            if isinstance(channel_index, bool) or not isinstance(channel_index, int):
                raise TypeError("Los índices de canal deben ser enteros.")
            if channel_index <= previous:
                raise ValueError("Los índices visibles deben ser únicos y ordenados.")
            if channel_index >= self._study.channel_count:
                raise ValueError("Un índice visible está fuera del estudio.")
            previous = channel_index

        selected = set(channel_indices)
        aligned = tuple(self._views[index] for index in channel_indices)
        for index, (label, row) in enumerate(self._channel_rows):
            visible = index in selected
            label.setVisible(visible)
            row.setVisible(visible)
            row._peers = aligned
        self._visible_channel_indices = channel_indices
        self._priority_timer.start(0)

    def set_fiducial_type(self, type_id: str | None) -> None:
        if type_id is not None and not isinstance(type_id, str):
            raise TypeError("type_id debe ser texto o None.")
        if type_id == "":
            raise ValueError("type_id no puede estar vacío.")
        self._fiducial_type_id = type_id
        if type_id is not None:
            self.set_annotation_mode_active(True)
        else:
            for index, row in enumerate(self._views):
                self._update_row_cursor(index, row)

    def set_annotations(
        self,
        annotations: Sequence[FiducialAnnotation | IntervalAnnotation],
        definitions: Sequence[MarkerDefinition] | None = None,
    ) -> None:
        values = tuple(annotations)
        if any(
            not isinstance(annotation, (FiducialAnnotation, IntervalAnnotation))
            for annotation in values
        ):
            raise TypeError("annotations debe contener anotaciones de dominio.")
        definition_values = None if definitions is None else tuple(definitions)
        if definition_values is not None and any(
            not isinstance(definition, MarkerDefinition)
            for definition in definition_values
        ):
            raise TypeError("definitions debe contener MarkerDefinition.")
        if definition_values is not None and len(
            {definition.type_id for definition in definition_values}
        ) != len(definition_values):
            raise ValueError("Cada definición debe tener un type_id único.")
        definitions_by_id = (
            {}
            if definition_values is None
            else {
                definition.type_id: definition for definition in definition_values
            }
        )
        if self._study is None:
            if values:
                raise ValueError("No hay estudio para representar anotaciones.")
            self._annotations = ()
            self._marker_color_by_type = {}
            self._used_marker_colors = set()
            return
        fiducials = tuple(
            annotation
            for annotation in values
            if isinstance(annotation, FiducialAnnotation)
        )
        colors = _marker_colors(tuple(annotation.type_id for annotation in values))
        valid_fiducial_ids = {
            annotation.annotation_id for annotation in fiducials
        }
        if self._selected_fiducial_id not in valid_fiducial_ids:
            self._selected_fiducial_id = None
        intervals = tuple(
            annotation
            for annotation in values
            if isinstance(annotation, IntervalAnnotation)
        )
        valid_interval_ids = {
            annotation.annotation_id for annotation in intervals
        }
        if self._selected_interval_id not in valid_interval_ids:
            self._selected_interval_id = None
        by_channel: list[list[tuple[str, int, str, bool]]] = [
            [] for _channel in range(self._study.channel_count)
        ]
        interval_by_channel: list[list[tuple[str, int, int, str]]] = [
            [] for _channel in range(self._study.channel_count)
        ]
        for annotation in values:
            if not 0 <= annotation.channel_index < self._study.channel_count:
                raise ValueError("Una anotación pertenece a un canal inexistente.")
            if isinstance(annotation, FiducialAnnotation):
                if not 0 <= annotation.sample_index < self._study.sample_count:
                    raise ValueError("Un fiducial está fuera del estudio.")
                definition = definitions_by_id.get(annotation.type_id)
                if definition_values is not None and definition is None:
                    raise ValueError(
                        "Una anotación puntual no pertenece al catálogo activo."
                    )
                kind = (
                    MarkerKind.FIDUCIAL
                    if definition is None
                    else definition.kind
                )
                if kind not in (MarkerKind.FIDUCIAL, MarkerKind.POINT_EVENT):
                    raise ValueError(
                        "Una anotación puntual requiere una definición puntual."
                    )
                by_channel[annotation.channel_index].append(
                    (
                        annotation.annotation_id,
                        annotation.sample_index,
                        colors[annotation.type_id],
                        kind is MarkerKind.POINT_EVENT,
                    )
                )
            else:
                if not (
                    0
                    <= annotation.start_index
                    < annotation.end_exclusive
                    <= self._study.sample_count
                ):
                    raise ValueError("Un intervalo está fuera del estudio.")
                definition = definitions_by_id.get(annotation.type_id)
                if definition_values is not None and (
                    definition is None or definition.kind is not MarkerKind.INTERVAL
                ):
                    raise ValueError(
                        "Un intervalo requiere una definición de intervalo."
                    )
                interval_by_channel[annotation.channel_index].append(
                    (
                        annotation.annotation_id,
                        annotation.start_index,
                        annotation.end_exclusive,
                        colors[annotation.type_id],
                    )
                )
        self._marker_color_by_type = colors
        self._used_marker_colors = set(colors.values())
        if self._interval_draft is not None:
            self._ensure_marker_color(self._interval_draft.type_id)
        for index, (row, markers, row_intervals) in enumerate(
            zip(self._views, by_channel, interval_by_channel)
        ):
            row.set_fiducials(markers)
            row.set_selected_fiducial(self._selected_fiducial_id)
            row.set_intervals(row_intervals)
            self._apply_interval_interaction_to_row(index, row)
            # El editor puede conservar una identidad para continuar el trabajo,
            # pero sólo la selección explícita central gobierna el objetivo de
            # Supr. Aplicarla al final impide rearmar un objetivo ya consumido.
            row.set_selected_interval(self._selected_interval_id)
        self._annotations = values
        self._apply_interval_draft_to_rows()
        if (
            values
            and self._fiducial_type_id is None
            and self._interval_interaction.mode is None
            and not self._annotation_mode_finished_explicitly
        ):
            # Las vistas compuestas históricas permiten seleccionar/mover
            # anotaciones ya cargadas aun sin un catálogo editor conectado.
            self.set_annotation_mode_active(True)

    def set_interval_draft(self, draft: IntervalDraftPreview | None) -> None:
        if draft is not None and not isinstance(draft, IntervalDraftPreview):
            raise TypeError("Se requiere IntervalDraftPreview o None.")
        if draft is not None:
            if self._study is None:
                raise ValueError("No hay estudio para representar el borrador.")
            if not 0 <= draft.channel_index < self._study.channel_count:
                raise ValueError("El canal del borrador está fuera del estudio.")
            for boundary in (draft.start_index, draft.end_exclusive):
                if (
                    boundary is not None
                    and not 0 <= boundary <= self._study.sample_count
                ):
                    raise ValueError("Un límite del borrador está fuera del estudio.")
        if (
            self._interval_draft is not None
            and draft is not None
            and self._interval_draft.type_id != draft.type_id
        ):
            for row in self._views:
                row._cancel_interval_drag()
        self._interval_draft = draft
        self._apply_interval_draft_to_rows()

    def _apply_interval_draft_to_rows(self) -> None:
        draft = self._interval_draft
        color = None if draft is None else self._ensure_marker_color(draft.type_id)
        for channel_index, row in enumerate(self._views):
            if draft is None or draft.channel_index != channel_index:
                row.set_interval_draft(None, None, None)
                continue
            row.set_interval_draft(
                draft.start_index,
                draft.end_exclusive,
                color,
            )

    def _ensure_marker_color(self, type_id: str) -> str:
        color = self._marker_color_by_type.get(type_id)
        if color is None:
            color = _marker_color(type_id, self._used_marker_colors)
            self._marker_color_by_type[type_id] = color
            self._used_marker_colors.add(color)
        return color

    def _request_fiducial(self, channel_index: int, sample_index: int) -> None:
        if self._fiducial_type_id is None:
            return
        self.fiducial_requested.emit(
            CreateFiducialRequest(
                type_id=self._fiducial_type_id,
                channel_index=channel_index,
                sample_index=sample_index,
            )
        )

    def _select_fiducial(self, annotation_id: str) -> None:
        if not any(
            isinstance(annotation, FiducialAnnotation)
            and annotation.annotation_id == annotation_id
            for annotation in self._annotations
        ):
            return
        self.set_selected_interval(None)
        self._selected_fiducial_id = annotation_id
        for row in self._views:
            row.set_selected_fiducial(annotation_id)
        self.point_annotation_selected.emit(annotation_id)

    def _request_fiducial_move(self, annotation_id: str, sample_index: int) -> None:
        self.fiducial_move_requested.emit(
            MoveFiducialRequest(
                annotation_id=annotation_id,
                sample_index=sample_index,
            )
        )

    def _request_fiducial_delete(self, annotation_id: str) -> None:
        self.fiducial_delete_requested.emit(
            DeleteFiducialRequest(annotation_id=annotation_id)
        )

    def set_interval_interaction(self, mode: IntervalInteractionMode) -> None:
        if not isinstance(mode, IntervalInteractionMode):
            raise TypeError("Se requiere IntervalInteractionMode.")
        self._interval_interaction = mode
        self._selected_interval_id = mode.annotation_id
        if mode.mode is not None:
            self.set_annotation_mode_active(True)
        for index, row in enumerate(self._views):
            self._apply_interval_interaction_to_row(index, row)

    @property
    def annotation_mode_active(self) -> bool:
        return self._annotation_mode_active

    def set_annotation_mode_active(self, active: bool) -> None:
        """Cambiar el dueño de gestos sin alterar el estado del editor."""

        if not isinstance(active, bool):
            raise TypeError("active debe ser booleano.")
        effective = active and self._study is not None and (
            self._fiducial_type_id is not None
            or self._interval_interaction.mode is not None
            or bool(self._annotations)
        )
        if effective:
            self._annotation_mode_finished_explicitly = False
        elif not active and self._annotation_mode_active:
            self._annotation_mode_finished_explicitly = True
        self._annotation_mode_active = effective
        for index, row in enumerate(self._views):
            row.set_annotation_mode_active(effective)
            self._update_row_cursor(index, row)
        self._finish_editing.setEnabled(effective)

    def finish_annotation_editing(self) -> None:
        """Volver a navegación conservando selección y borradores."""

        self.set_annotation_mode_active(False)

    def resume_annotation_editing(self) -> None:
        """Retomar el tipo ya elegido mediante una acción explícita del panel."""

        self.set_annotation_mode_active(True)

    def set_selected_interval(self, annotation_id: str | None) -> None:
        if annotation_id is not None and not isinstance(annotation_id, str):
            raise TypeError("annotation_id debe ser texto o None.")
        if annotation_id is not None and not any(
            isinstance(annotation, IntervalAnnotation)
            and annotation.annotation_id == annotation_id
            for annotation in self._annotations
        ):
            annotation_id = None
        self._selected_interval_id = annotation_id
        for row in self._views:
            row.set_selected_interval(annotation_id)

    def _apply_interval_interaction_to_row(
        self, channel_index: int, row: _AlignedSignalView
    ) -> None:
        mode = self._interval_interaction
        enabled = mode.channel_index in (None, channel_index)
        row.set_interval_interaction(
            mode.mode if enabled else None,
            mode.annotation_id if enabled else None,
        )
        self._update_row_cursor(channel_index, row)

    def _update_row_cursor(
        self, channel_index: int, row: _AlignedSignalView
    ) -> None:
        row.set_annotation_mode_active(self._annotation_mode_active)
        if not self._annotation_mode_active:
            row._sync_navigation_cursor()
            return
        mode = self._interval_interaction
        enabled = mode.channel_index in (None, channel_index)
        if enabled and mode.mode in ("start", "end", "copy"):
            row.setCursor(Qt.CursorShape.CrossCursor)
        elif enabled and mode.mode == "select":
            row.setCursor(Qt.CursorShape.PointingHandCursor)
        elif self._fiducial_type_id is not None:
            row.setCursor(Qt.CursorShape.CrossCursor)
        else:
            row.setCursor(Qt.CursorShape.ArrowCursor)

    def _select_interval(self, annotation_id: str) -> None:
        if not any(
            isinstance(annotation, IntervalAnnotation)
            and annotation.annotation_id == annotation_id
            for annotation in self._annotations
        ):
            return
        self._selected_fiducial_id = None
        for row in self._views:
            row.set_selected_fiducial(None)
        if self._interval_interaction.mode == "copy":
            target_id = self._interval_interaction.annotation_id
            if target_id is not None and target_id != annotation_id:
                self.interval_copy_source_selected.emit(target_id, annotation_id)
            return
        self.set_selected_interval(annotation_id)
        self.interval_selected.emit(annotation_id)

    def _request_interval_delete(self, annotation_id: str) -> None:
        self.interval_delete_requested.emit(
            DeleteIntervalRequest(annotation_id=annotation_id)
        )

    def _request_interval_boundary(
        self, channel_index: int, boundary_index: int
    ) -> None:
        self.interval_boundary_requested.emit(channel_index, boundary_index)

    @property
    def visible_range(self) -> tuple[int, int] | None:
        return self._visible_range

    def set_visible_range(self, first: int, last: int) -> None:
        if self._study is None:
            raise ValueError("No hay estudio para fijar el rango.")
        value = _checked_range(self._study.sample_count, first, last)
        self._visible_range = value
        # Primero cambiar TODOS los rangos; sólo después medir márgenes comunes.
        for row in self._views:
            row._set_range(value, refresh=False)
        for row in self._views:
            row._refresh_cache()
            row.update()
        self._update_zoom_controls()

    def zoom(self, zoom_in: bool, anchor_fraction: float = .5) -> None:
        if self._study is not None:
            self.set_visible_range(*_zoomed_range(
                self._study.sample_count, self._visible_range, zoom_in, anchor_fraction,
            ))

    def _autoscroll_interval(
        self, source: SignalView, first: int, last: int
    ) -> None:
        if source not in self._views or (
            source._new_interval_drag_anchor is None
            and source._dragging_interval_endpoint is None
        ):
            return
        # Dejar terminar las filas visibles antes de invalidar otra generación.
        if any(
            row._render_priority == 0 and row._indices_key != row._target_key
            for row in self._views
        ):
            return
        self.set_visible_range(first, last)

    def _pan_from_row(
        self, source: SignalView, first: int, last: int
    ) -> None:
        if source not in self._views or self._annotation_mode_active:
            return
        self.set_visible_range(first, last)

    def show_all(self) -> None:
        if self._study is not None:
            self.set_visible_range(0, self._study.sample_count - 1)

    def shift_time(self, direction: int) -> None:
        """Mover el rango compartido el porcentaje elegido, sin cambiar extensión."""
        if isinstance(direction, bool) or not isinstance(direction, int):
            raise TypeError("La dirección debe ser un entero sin booleanos.")
        if direction not in (-1, 1):
            raise ValueError("La dirección debe ser −1 o +1.")
        if self._study is None:
            return
        first, last = self._visible_range
        span = last - first
        visible_count = span + 1
        percentage = self._time_shift_percentage.currentData()
        step = max(1, (visible_count * percentage + 50) // 100)
        start = min(max(0, first + direction * step), self._study.sample_count - 1 - span)
        if start != first:
            self.set_visible_range(start, start + span)

    def _update_time_shift_description(self, *_args) -> None:
        percentage = self._time_shift_percentage.currentData()
        for button, action in (
            (self._time_previous, "Retroceder"),
            (self._time_next, "Avanzar"),
        ):
            description = f"{action} un {percentage} % del tiempo visible"
            button.setAccessibleName(description)
            button.setToolTip(description)
        help_text = (
            f"Ctrl+rueda sobre señal: zoom · ◀/▶: {percentage} % del tiempo visible · "
            "Navegar + arrastre: panorámica · Rueda: desplazamiento vertical"
        )
        self._navigation_help.setText(help_text)
        self._navigation_toolbar.setToolTip(help_text)

    def _update_zoom_controls(self) -> None:
        has_zoom = self._study is not None and self._visible_range != (0, self._study.sample_count - 1)
        self._zoom_in.setEnabled(self._visible_range is not None and self._visible_range[1] - self._visible_range[0] > 1)
        self._zoom_out.setEnabled(has_zoom)
        self._zoom_all.setEnabled(has_zoom)
        self._time_shift_label.setEnabled(has_zoom)
        self._time_shift_percentage.setEnabled(has_zoom)
        self._time_previous.setEnabled(self._visible_range is not None and self._visible_range[0] > 0)
        self._time_next.setEnabled(self._study is not None and self._visible_range[1] < self._study.sample_count - 1)
        if self._study is not None:
            first, last = self._visible_range
            start, end = _labels((first / self._study.fs_hz, last / self._study.fs_hz))
            self._range_label.setText(f"Tiempo: {start}–{end} s")
        self._finish_editing.setEnabled(self._annotation_mode_active)
        for index, row in enumerate(self._views):
            self._update_row_cursor(index, row)

    def _prioritize_rows(self) -> None:
        viewport = self._scroll.viewport()
        for row in self._views:
            area = QRect(row.mapTo(viewport, QPoint(0, 0)), row.size())
            row._render_priority = 0 if area.intersects(viewport.rect()) else 1
            self._render_worker.prioritize(row._render_owner, row._render_priority)

    def _cancel_render(self) -> None:
        self._priority_timer.stop()
        for row in self._views:
            row._cancel_render()
        self._render_worker.cancel_all()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._priority_timer.start(0)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._priority_timer.start(0)

    def hideEvent(self, event) -> None:
        self._cancel_render()
        super().hideEvent(event)


def _synthetic_study(channel_count: int) -> Study[float]:
    """Nueve muestras por canal, 4 Hz y escalas distintas deterministas."""

    base = (0.0, 1.0, 2.0, 1.0, 0.0, -1.0, -2.0, -1.0, 0.0)
    scales = (1.0, 1_000_000.0, 0.0000001, 25.0, 0.001, 3000.0)
    channels = []
    for index in range(channel_count):
        scale = scales[index % len(scales)]
        channels.append(Channel((sample * scale + index * scale / 4 for sample in base), 4.0))
    return Study(
        source_file="sintético",
        source_format="synthetic",
        file_sha256="",
        channels=channels,
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Ejecutar una demo separada, sin abrir archivos ni alterar el shell."""

    parser = argparse.ArgumentParser(description="Demostración de canales apilados")
    parser.add_argument("--channels", type=int, choices=(1, 6, 20), default=6)
    arguments = parser.parse_args(argv)
    application = QApplication.instance()
    if application is None:
        application = QApplication(sys.argv)
    window = StudyWindow()
    view = StudyView(window)
    view.set_study(_synthetic_study(arguments.channels))
    window.setCentralWidget(view)
    window.show()
    return application.exec()


if __name__ == "__main__":
    raise SystemExit(main())
