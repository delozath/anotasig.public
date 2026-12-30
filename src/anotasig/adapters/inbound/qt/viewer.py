"""Adaptador Qt de un canal original con zoom temporal, sin decodificación."""

import sys
from collections.abc import Sequence
from functools import partial
from math import floor, isfinite

from PyQt6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QKeyEvent, QMouseEvent, QPaintEvent, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QApplication, QWidget

from anotasig.domain import Channel

from .render_cache import RenderKey, RenderWorker
from .shell import StudyWindow


_FIDUCIAL_GUIDE_WIDTH = 2
_FIDUCIAL_HIT_TOLERANCE = 8.0
_POINT_EVENT_BAR_WIDTH = 3
_POINT_EVENT_HIT_TOLERANCE = 6.0
_INTERVAL_AUTOSCROLL_EDGE_PX = 8.0
_INTERVAL_AUTOSCROLL_INTERVAL_MS = 50


def _labels(values: tuple[float, ...]) -> tuple[str, ...]:
    """Conservar etiquetas distintas cuando el rango es muy pequeño."""

    for precision in (6, 12, 17):
        labels = tuple(format(value, f".{precision}g") for value in values)
        if len(set(labels)) == len(set(values)):
            return labels
    return labels


def _checked_range(count: int, first: int, last: int) -> tuple[int, int]:
    if any(isinstance(index, bool) or not isinstance(index, int) for index in (first, last)):
        raise TypeError("Los límites deben ser índices enteros.")
    if not 0 <= first <= last < count or (count > 1 and first == last):
        raise ValueError("El rango debe estar en la señal y contener al menos dos muestras.")
    return (first, last)


def _zoomed_range(count: int, current: tuple[int, int], zoom_in: bool, anchor: float) -> tuple[int, int]:
    if not isinstance(zoom_in, bool):
        raise TypeError("La dirección de zoom debe ser booleana.")
    if isinstance(anchor, bool) or not isinstance(anchor, (int, float)):
        raise TypeError("El ancla debe ser numérica.")
    if not 0 <= anchor <= 1:
        raise ValueError("El ancla debe estar entre 0 y 1.")
    first, last = current
    span = last - first
    new_span = max(1, (span + 1) // 2) if zoom_in else min(count - 1, span * 2)
    if count == 1 or new_span == span:
        return current
    # Intervalos temporales, redondeo al entero más próximo (mitad hacia arriba).
    start = floor(first + anchor * (span - new_span) + .5)
    start = min(max(0, start), count - 1 - new_span)
    return (start, start + new_span)


class SignalView(QWidget):
    """Mostrar un único Channel numérico sin modificar sus muestras."""

    zoom_requested = pyqtSignal(bool, float)
    sample_clicked = pyqtSignal(int)
    fiducial_selected = pyqtSignal(str)
    fiducial_move_requested = pyqtSignal(str, int)
    fiducial_delete_requested = pyqtSignal(str)
    interval_selected = pyqtSignal(str)
    interval_delete_requested = pyqtSignal(str)
    interval_delete_blocked = pyqtSignal()
    interval_boundary_requested = pyqtSignal(int)
    interval_endpoint_activated = pyqtSignal(str)
    interval_cancel_requested = pyqtSignal()
    interval_autoscroll_requested = pyqtSignal(int, int)
    pan_requested = pyqtSignal(int, int)

    def __init__(
        self, parent: QWidget | None = None, *, _worker: RenderWorker | None = None
    ) -> None:
        super().__init__(parent)
        self.setObjectName("signal_view")
        self.setMinimumSize(440, 280)
        self._channel: Channel[float] | None = None
        self._visible_range: tuple[int, int] | None = None
        self._fiducials: tuple[tuple[str, int, str, bool], ...] = ()
        self._selected_fiducial_id: str | None = None
        self._dragging_fiducial_id: str | None = None
        self._preview_sample_index: int | None = None
        self._intervals: tuple[tuple[str, int, int, str], ...] = ()
        self._selected_interval_id: str | None = None
        self._interval_mode: str | None = None
        self._copy_target_id: str | None = None
        self._copy_candidate_id: str | None = None
        self._last_interval_endpoint: str | None = None
        self._interval_draft: tuple[int | None, int | None, str] | None = None
        self._dragging_interval_endpoint: str | None = None
        self._interval_drag_preview_index: int | None = None
        self._new_interval_drag_anchor: int | None = None
        self._new_interval_drag_preview_index: int | None = None
        self._interval_drag_position: QPointF | None = None
        self._interval_autoscroll_timer = QTimer(self)
        self._interval_autoscroll_timer.setInterval(_INTERVAL_AUTOSCROLL_INTERVAL_MS)
        self._interval_autoscroll_timer.timeout.connect(self._autoscroll_interval)
        self._pending_interval_click = False
        self._annotation_mode_active = True
        self._pan_anchor_x: float | None = None
        self._pan_anchor_width: float | None = None
        self._pan_anchor_range: tuple[int, int] | None = None
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._last_time = 0.0
        self._low = 0.0
        self._high = 0.0
        self._render_worker = _worker if _worker is not None else RenderWorker()
        self._render_owner = id(self)
        self._render_priority = 0
        self._render_generation = 0
        self._target_key: RenderKey | None = None
        self._indices_key: RenderKey | None = None
        self._indices: tuple[int, ...] = ()
        self._path = QPainterPath()
        self._path_key: tuple | None = None
        self._prepare_seconds = 0.0
        self._cache_timer = QTimer(self)
        self._cache_timer.setInterval(5)
        self._cache_timer.timeout.connect(self._poll_cache)
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.timeout.connect(self._refresh_cache)
        # Este callback captura el servicio y un entero, nunca un QWidget.
        self.destroyed.connect(partial(self._render_worker.cancel, self._render_owner))
        QApplication.instance().aboutToQuit.connect(self._cancel_render)

    def set_channel(self, channel: Channel[float]) -> None:
        """Validar antes de sustituir; rechazar vacíos y valores no finitos."""

        if not isinstance(channel, Channel):
            raise TypeError("Se requiere un Channel.")
        if channel.sample_count == 0:
            raise ValueError("El canal debe contener muestras.")
        low = float("inf")
        high = float("-inf")
        for sample in channel.samples:
            if isinstance(sample, bool) or not isinstance(sample, (int, float)):
                raise TypeError("Las amplitudes deben ser int o float, sin booleanos.")
            try:
                value = float(sample)
            except OverflowError as error:
                raise ValueError("La amplitud no es representable en la vista.") from error
            if not isfinite(value):
                raise ValueError("Las amplitudes deben ser finitas.")
            low = min(low, value)
            high = max(high, value)
        last_time = (channel.sample_count - 1) / channel.fs_hz
        if not isfinite(last_time) or (channel.sample_count > 1 and last_time == 0):
            raise ValueError("El tiempo del registro no es representable en la vista.")

        self._cancel_interval_drag()
        self._channel = channel
        self._last_time = last_time
        self._low = low
        self._high = high
        self._visible_range = (0, channel.sample_count - 1)
        self._fiducials = ()
        self._selected_fiducial_id = None
        self._dragging_fiducial_id = None
        self._preview_sample_index = None
        self._intervals = ()
        self._selected_interval_id = None
        self._interval_mode = None
        self._copy_target_id = None
        self._copy_candidate_id = None
        self._last_interval_endpoint = None
        self._interval_draft = None
        self._dragging_interval_endpoint = None
        self._interval_drag_preview_index = None
        self._new_interval_drag_anchor = None
        self._new_interval_drag_preview_index = None
        self._pending_interval_click = False
        self._cancel_pan()
        self._render_generation += 1
        self._refresh_cache()
        self.update()

    @property
    def visible_range(self) -> tuple[int, int] | None:
        """Rango temporal inclusivo de índices originales, sólo del adaptador."""
        return self._visible_range

    def set_visible_range(self, first: int, last: int) -> None:
        if self._channel is None:
            raise ValueError("No hay canal para fijar el rango.")
        self._set_range(_checked_range(self._channel.sample_count, first, last))

    def _set_range(self, value: tuple[int, int], *, refresh: bool = True) -> None:
        if value != self._visible_range:
            self._visible_range = value
            self._render_generation += 1
        if refresh:
            self._refresh_cache()
            self.update()
        self._sync_navigation_cursor()

    def set_annotation_mode_active(self, active: bool) -> None:
        """Conmutar el dueño de los gestos sin borrar estado de anotación."""

        if not isinstance(active, bool):
            raise TypeError("active debe ser booleano.")
        if active == self._annotation_mode_active:
            self._sync_navigation_cursor()
            return
        self._annotation_mode_active = active
        if active:
            self._cancel_pan()
            self.unsetCursor()
        else:
            self._cancel_interval_drag()
            self._dragging_fiducial_id = None
            self._preview_sample_index = None
            self._sync_navigation_cursor()
        self.update()

    def zoom(self, zoom_in: bool, anchor_fraction: float = .5) -> None:
        if self._channel is not None:
            self.set_visible_range(*_zoomed_range(
                self._channel.sample_count, self._visible_range, zoom_in, anchor_fraction,
            ))

    def show_all(self) -> None:
        if self._channel is not None:
            self.set_visible_range(0, self._channel.sample_count - 1)

    def set_fiducials(
        self, markers: Sequence[tuple[str, int, str, bool]]
    ) -> None:
        values = tuple(markers)
        if any(
            not isinstance(marker, tuple) or len(marker) != 4
            for marker in values
        ):
            raise TypeError(
                "Cada marca puntual debe contener identidad, índice, color y estilo."
            )
        if any(
            not isinstance(annotation_id, str)
            or annotation_id == ""
            or isinstance(index, bool)
            or not isinstance(index, int)
            or not isinstance(is_point_event, bool)
            for annotation_id, index, _color, is_point_event in values
        ):
            raise TypeError(
                "Las marcas puntuales deben usar identidad textual, índice entero "
                "y estilo booleano."
            )
        if len(
            {
                annotation_id
                for annotation_id, _index, _color, _is_point_event in values
            }
        ) != len(values):
            raise ValueError("Cada marca puntual debe tener una identidad única.")
        if any(
            not isinstance(color, str)
            or color == ""
            or not QColor(color).isValid()
            for _annotation_id, _index, color, _is_point_event in values
        ):
            raise ValueError("Cada marca puntual debe usar un color Qt válido.")
        if self._channel is None:
            if values:
                raise ValueError("No hay canal para representar marcas puntuales.")
        elif any(
            not 0 <= index < self._channel.sample_count
            for _annotation_id, index, _color, _is_point_event in values
        ):
            raise ValueError("Una marca puntual está fuera del canal.")
        self._fiducials = values
        ids = {
            annotation_id
            for annotation_id, _index, _color, _is_point_event in values
        }
        if self._selected_fiducial_id not in ids:
            self._selected_fiducial_id = None
        if self._dragging_fiducial_id not in ids:
            self._dragging_fiducial_id = None
            self._preview_sample_index = None
        self.update()

    def set_selected_fiducial(self, annotation_id: str | None) -> None:
        """Reflejar la selección global de una marca ya confirmada."""

        if annotation_id is not None and not isinstance(annotation_id, str):
            raise TypeError("annotation_id debe ser texto o None.")
        if annotation_id == "":
            raise ValueError("annotation_id no puede estar vacío.")
        if annotation_id is not None and not any(
            marker_id == annotation_id
            for marker_id, _sample_index, _color, _is_point_event in self._fiducials
        ):
            annotation_id = None
        if annotation_id != self._selected_fiducial_id:
            self._selected_fiducial_id = annotation_id
            self.update()

    def set_intervals(
        self, intervals: Sequence[tuple[str, int, int, str]]
    ) -> None:
        values = tuple(intervals)
        if any(
            not isinstance(interval, tuple) or len(interval) != 4
            for interval in values
        ):
            raise TypeError(
                "Cada intervalo debe contener identidad, inicio, fin y color."
            )
        if any(
            not isinstance(annotation_id, str)
            or annotation_id == ""
            or any(
                isinstance(index, bool) or not isinstance(index, int)
                for index in (start_index, end_exclusive)
            )
            or start_index >= end_exclusive
            for annotation_id, start_index, end_exclusive, _color in values
        ):
            raise ValueError("Los intervalos deben usar identidad y límites válidos.")
        if len({value[0] for value in values}) != len(values):
            raise ValueError("Cada intervalo debe tener una identidad única.")
        if any(
            not isinstance(color, str)
            or color == ""
            or not QColor(color).isValid()
            for _annotation_id, _start, _end, color in values
        ):
            raise ValueError("Cada intervalo debe usar un color Qt válido.")
        if self._channel is None:
            if values:
                raise ValueError("No hay canal para representar intervalos.")
        elif any(
            not 0 <= start_index < end_exclusive <= self._channel.sample_count
            for _annotation_id, start_index, end_exclusive, _color in values
        ):
            raise ValueError("Un intervalo está fuera del canal.")
        self._intervals = values
        ids = {value[0] for value in values}
        if self._copy_candidate_id not in ids:
            self._copy_candidate_id = None
        if self._selected_interval_id not in ids:
            self._selected_interval_id = None
            self._dragging_interval_endpoint = None
            self._interval_drag_preview_index = None
        self.update()

    def set_selected_interval(self, annotation_id: str | None) -> None:
        if annotation_id is not None and not isinstance(annotation_id, str):
            raise TypeError("annotation_id debe ser texto o None.")
        if annotation_id == "":
            raise ValueError("annotation_id no puede estar vacío.")
        if annotation_id is not None and self._interval(annotation_id) is None:
            annotation_id = None
        if annotation_id != self._selected_interval_id:
            self._selected_interval_id = annotation_id
            self.update()

    def set_interval_interaction(
        self, mode: str | None, annotation_id: str | None = None
    ) -> None:
        if mode not in (None, "select", "start", "end", "copy"):
            raise ValueError("Modo de intervalo no soportado.")
        if annotation_id != self._copy_target_id:
            self._copy_target_id = annotation_id
            self._copy_candidate_id = None
        previous_selection = self._selected_interval_id
        self._interval_mode = mode
        if mode in ("start", "end"):
            self._last_interval_endpoint = mode
        self.set_selected_interval(annotation_id)
        if mode in (None, "select", "copy"):
            self._cancel_interval_drag()
        elif self._dragging_interval_endpoint is not None:
            if (
                mode != self._dragging_interval_endpoint
                or self._selected_interval_id != previous_selection
                or self._selected_interval_id is None
            ):
                self._cancel_interval_drag()
        elif mode != "start" or annotation_id is not None:
            self._cancel_interval_drag()
        self.update()

    def set_interval_draft(
        self,
        start_index: int | None,
        end_exclusive: int | None,
        color: str | None,
    ) -> None:
        if start_index is None and end_exclusive is None and color is None:
            self._interval_draft = None
            self._cancel_interval_drag()
            self.update()
            return
        if color is None or not isinstance(color, str) or not QColor(color).isValid():
            raise ValueError("El borrador de intervalo requiere un color Qt válido.")
        if self._channel is None:
            raise ValueError("No hay canal para representar el borrador.")
        for boundary in (start_index, end_exclusive):
            if boundary is not None and (
                isinstance(boundary, bool)
                or not isinstance(boundary, int)
                or not 0 <= boundary <= self._channel.sample_count
            ):
                raise ValueError("Un límite del borrador está fuera del canal.")
        self._interval_draft = (start_index, end_exclusive, color)
        self.update()

    def _effective_interval_draft(
        self,
    ) -> tuple[int | None, int | None, str] | None:
        if self._interval_draft is None:
            return None
        start_index, end_exclusive, color = self._interval_draft
        if self._interval_drag_preview_index is not None:
            if self._dragging_interval_endpoint == "start":
                start_index = self._interval_drag_preview_index
            elif self._dragging_interval_endpoint == "end":
                end_exclusive = self._interval_drag_preview_index
        if (
            self._new_interval_drag_anchor is not None
            and self._new_interval_drag_preview_index is not None
        ):
            start_index, end_exclusive = sorted(
                (
                    self._new_interval_drag_anchor,
                    self._new_interval_drag_preview_index,
                )
            )
        return start_index, end_exclusive, color

    def sample_index_at(self, position: QPointF) -> int | None:
        """Convertir una posición de datos al índice original más cercano."""

        if not isinstance(position, QPointF):
            raise TypeError("position debe ser QPointF.")
        if self._channel is None:
            return None
        area = self._plot_rect()
        if not area.contains(position):
            return None
        first, last = self._visible_range
        if first == last:
            return first
        fraction = (position.x() - area.left()) / area.width()
        return min(last, max(first, floor(first + fraction * (last - first) + .5)))

    def _annotation_sample_index_at(self, position: QPointF) -> int | None:
        """Ajustar un gesto a un vértice reducido cercano, sin recorrer N."""

        by_time = self.sample_index_at(position)
        if by_time is None:
            return None
        key = self._target_key
        if (
            self._channel is None
            or key is None
            or self._indices_key != key
            or key.last - key.first + 1 <= key.columns
        ):
            return by_time
        area = self._plot_rect()
        nearest = min(
            self._indices,
            key=lambda index: (
                (position.x() - self._x(index / self._channel.fs_hz, area)) ** 2
                + (
                    position.y()
                    - self._y(float(self._channel.samples[index]), area)
                ) ** 2,
                index,
            ),
            default=None,
        )
        if nearest is None:
            return by_time
        x = self._x(nearest / self._channel.fs_hz, area)
        y = self._y(float(self._channel.samples[nearest]), area)
        if (position.x() - x) ** 2 + (position.y() - y) ** 2 > 12.0**2:
            return by_time
        return nearest

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if (
            event.button() == Qt.MouseButton.LeftButton
            and not self._annotation_mode_active
            and self._channel is not None
            and self._plot_rect().contains(event.position())
        ):
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            first, last = self._visible_range
            if (first, last) != (0, self._channel.sample_count - 1):
                self._pan_anchor_x = event.position().x()
                self._pan_anchor_width = self._plot_rect().width()
                self._pan_anchor_range = (first, last)
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._annotation_mode_active
            and self._interval_mode
        ):
            if self._interval_mode == "copy":
                self.setFocus(Qt.FocusReason.MouseFocusReason)
                candidates = tuple(
                    value for value in self._intervals_at(event.position(), pixel_tolerance=.5)
                    if value[0] != self._selected_interval_id
                )
                if candidates:
                    candidate_ids = tuple(value[0] for value in candidates)
                    try:
                        previous = candidate_ids.index(self._copy_candidate_id)
                    except ValueError:
                        previous = -1
                    source = candidates[(previous + 1) % len(candidates)]
                    self._copy_candidate_id = source[0]
                    self.interval_selected.emit(source[0])
                event.accept()
                return
            selected = (
                self._interval(self._selected_interval_id)
                if self._selected_interval_id is not None
                else None
            )
            if self._begin_interval_endpoint_drag(event.position(), selected):
                event.accept()
                return
            area = self._plot_rect()
            if area.contains(event.position()):
                if self._interval_mode == "select":
                    candidates = self._intervals_at(event.position())
                    if candidates:
                        candidate_ids = tuple(value[0] for value in candidates)
                        try:
                            current = candidate_ids.index(self._selected_interval_id)
                        except ValueError:
                            selected = candidates[0]
                        else:
                            selected = candidates[(current + 1) % len(candidates)]
                        self._selected_interval_id = selected[0]
                        self.setFocus(Qt.FocusReason.MouseFocusReason)
                        if self.receivers(self.interval_selected):
                            self.interval_selected.emit(selected[0])
                        self.update()
                        event.accept()
                        return
                elif self._interval_mode in ("start", "end"):
                    if (
                        self._interval_mode == "start"
                        and self._selected_interval_id is None
                    ):
                        anchor = self._interval_boundary_index_at(
                            event.position(), "end"
                        )
                        if anchor is not None:
                            self._new_interval_drag_anchor = anchor
                            self._new_interval_drag_preview_index = anchor
                            self._pending_interval_click = False
                            self.setFocus(Qt.FocusReason.MouseFocusReason)
                            self.update()
                            event.accept()
                            return
                    self._pending_interval_click = True
                    self.setFocus(Qt.FocusReason.MouseFocusReason)
                    event.accept()
                    return
        sample_index = self._annotation_sample_index_at(event.position())
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._annotation_mode_active
            and sample_index is not None
        ):
            candidates = self._fiducials_at(event.position())
            if candidates:
                candidate_ids = tuple(
                    annotation_id
                    for annotation_id, _index, _color, _is_point_event in candidates
                )
                try:
                    current = candidate_ids.index(self._selected_fiducial_id)
                except ValueError:
                    selected = candidates[0]
                else:
                    selected = candidates[(current + 1) % len(candidates)]
                self._selected_fiducial_id = selected[0]
                self._dragging_fiducial_id = selected[0]
                self._preview_sample_index = selected[1]
                self.setFocus(Qt.FocusReason.MouseFocusReason)
                if self.receivers(self.fiducial_selected):
                    self.fiducial_selected.emit(selected[0])
                self.update()
                event.accept()
                return
            if self.receivers(self.sample_clicked):
                self.sample_clicked.emit(sample_index)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if (
            self._pan_anchor_x is not None
            and self._pan_anchor_width is not None
            and self._pan_anchor_range is not None
            and self._channel is not None
        ):
            first, last = self._pan_anchor_range
            span = last - first
            pixel_delta = event.position().x() - self._pan_anchor_x
            sample_delta = floor(
                abs(pixel_delta) * span / self._pan_anchor_width + .5
            )
            if pixel_delta > 0:
                sample_delta = -sample_delta
            start = min(
                max(0, first + sample_delta),
                self._channel.sample_count - 1 - span,
            )
            target = (start, start + span)
            if target != self._visible_range:
                if self.receivers(self.pan_requested):
                    self.pan_requested.emit(*target)
                else:
                    self.set_visible_range(*target)
            event.accept()
            return
        if (
            self._new_interval_drag_anchor is not None
            or self._dragging_interval_endpoint is not None
        ):
            self._interval_drag_position = event.position()
            boundary = self._drag_boundary_at(
                event.position(), self._dragging_interval_endpoint or "end"
            )
            if self._dragging_interval_endpoint is not None:
                self._interval_drag_preview_index = boundary
            else:
                self._new_interval_drag_preview_index = boundary
            if boundary is None:
                self._cancel_interval_drag()
            elif self._interval_autoscroll_direction():
                if not self._interval_autoscroll_timer.isActive():
                    self._interval_autoscroll_timer.start()
            else:
                self._interval_autoscroll_timer.stop()
            self.update()
            event.accept()
            return
        if self._dragging_fiducial_id is not None:
            self._preview_sample_index = self._annotation_sample_index_at(event.position())
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._pan_anchor_x is not None
        ):
            self._cancel_pan()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            if self._new_interval_drag_anchor is not None:
                anchor = self._new_interval_drag_anchor
                target_index = self._drag_boundary_at(event.position())
                self._cancel_interval_drag()
                self.update()
                if (
                    target_index is not None
                    and self.receivers(self.interval_boundary_requested)
                ):
                    start_index, end_exclusive = sorted((anchor, target_index))
                    if end_exclusive == start_index:
                        click_index = self._drag_boundary_at(
                            event.position(), "start"
                        )
                        if click_index is not None:
                            self.interval_boundary_requested.emit(click_index)
                    else:
                        self.interval_boundary_requested.emit(start_index)
                        self.interval_boundary_requested.emit(end_exclusive)
                event.accept()
                return
            if self._dragging_interval_endpoint is not None:
                endpoint = self._dragging_interval_endpoint
                target_index = self._drag_boundary_at(
                    event.position(), endpoint
                )
                self._cancel_interval_drag()
                self.update()
                if (
                    target_index is not None
                    and self.receivers(self.interval_boundary_requested)
                ):
                    self.interval_boundary_requested.emit(target_index)
                event.accept()
                return
            if self._pending_interval_click:
                endpoint = self._interval_mode
                self._pending_interval_click = False
                target_index = self._interval_boundary_index_at(
                    event.position(), endpoint
                )
                if (
                    target_index is not None
                    and self.receivers(self.interval_boundary_requested)
                ):
                    self.interval_boundary_requested.emit(target_index)
                event.accept()
                return
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._dragging_fiducial_id is not None
        ):
            annotation_id = self._dragging_fiducial_id
            marker = self._fiducial(annotation_id)
            target_index = self._annotation_sample_index_at(event.position())
            self._dragging_fiducial_id = None
            self._preview_sample_index = None
            self.update()
            if (
                marker is not None
                and target_index is not None
                and target_index != marker[1]
                and self.receivers(self.fiducial_move_requested)
            ):
                self.fiducial_move_requested.emit(annotation_id, target_index)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _cancel_interval_drag(self) -> None:
        self._interval_autoscroll_timer.stop()
        self._new_interval_drag_anchor = None
        self._new_interval_drag_preview_index = None
        self._interval_drag_position = None
        self._dragging_interval_endpoint = None
        self._interval_drag_preview_index = None
        self._pending_interval_click = False
        self.update()

    def _cancel_pan(self) -> None:
        self._pan_anchor_x = None
        self._pan_anchor_width = None
        self._pan_anchor_range = None
        self._sync_navigation_cursor()

    def _sync_navigation_cursor(self) -> None:
        if self._annotation_mode_active:
            return
        movable = (
            self._channel is not None
            and self._visible_range != (0, self._channel.sample_count - 1)
        )
        self.setCursor(
            Qt.CursorShape.ClosedHandCursor
            if self._pan_anchor_x is not None
            else Qt.CursorShape.OpenHandCursor
            if movable
            else Qt.CursorShape.ArrowCursor
        )

    def _drag_boundary_at(
        self, position: QPointF, endpoint: str = "end"
    ) -> int | None:
        area = self._plot_rect()
        if not area.top() <= position.y() <= area.bottom():
            return None
        return self._interval_boundary_index_at(
            QPointF(min(max(position.x(), area.left()), area.right()), position.y()),
            endpoint,
        )

    def _interval_autoscroll_direction(self) -> int:
        position = self._interval_drag_position
        if (
            self._new_interval_drag_anchor is None
            and self._dragging_interval_endpoint is None
        ) or position is None:
            return 0
        area = self._plot_rect()
        if not area.top() <= position.y() <= area.bottom():
            return 0
        if position.x() <= area.left() + _INTERVAL_AUTOSCROLL_EDGE_PX:
            return -1
        if position.x() >= area.right() - _INTERVAL_AUTOSCROLL_EDGE_PX:
            return 1
        return 0

    def _autoscroll_interval(self) -> None:
        direction = self._interval_autoscroll_direction()
        if not direction or self._channel is None:
            self._interval_autoscroll_timer.stop()
            return
        if self._indices_key != self._target_key:
            return
        first, last = self._visible_range
        span = last - first
        step = max(1, (span + 10) // 20)
        start = min(max(0, first + direction * step), self._channel.sample_count - 1 - span)
        if start != first:
            if self.receivers(self.interval_autoscroll_requested):
                self.interval_autoscroll_requested.emit(start, start + span)
            else:
                self.set_visible_range(start, start + span)
        boundary = self._drag_boundary_at(
            self._interval_drag_position, self._dragging_interval_endpoint or "end"
        )
        if self._dragging_interval_endpoint is not None:
            self._interval_drag_preview_index = boundary
        else:
            self._new_interval_drag_preview_index = boundary
        self.update()
        if (
            direction < 0 and self._visible_range[0] == 0
            or direction > 0 and self._visible_range[1] == self._channel.sample_count - 1
        ):
            self._interval_autoscroll_timer.stop()

    def _begin_interval_endpoint_drag(
        self,
        position: QPointF,
        interval: tuple[str, int, int, str] | None,
    ) -> bool:
        nearby = self._interval_boundary_near(position, interval)
        if nearby is None:
            return False
        self._last_interval_endpoint = nearby
        self._dragging_interval_endpoint = nearby
        self._interval_drag_preview_index = self._drag_boundary_at(
            position, nearby
        )
        self._pending_interval_click = False
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        if self.receivers(self.interval_endpoint_activated):
            self.interval_endpoint_activated.emit(nearby)
        return True

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if not self._annotation_mode_active:
            super().keyPressEvent(event)
            return
        if event.key() == Qt.Key.Key_Escape and self._interval_mode is not None:
            self._cancel_interval_drag()
            self.update()
            if self.receivers(self.interval_cancel_requested):
                self.interval_cancel_requested.emit()
            event.accept()
            return
        if (
            event.key() == Qt.Key.Key_Delete
            and self._selected_fiducial_id is not None
            and self._fiducial(self._selected_fiducial_id) is not None
            and self.receivers(self.fiducial_delete_requested)
        ):
            self.fiducial_delete_requested.emit(self._selected_fiducial_id)
            event.accept()
            return
        if (
            event.key() == Qt.Key.Key_Delete
            and self._selected_interval_id is not None
            and self._interval(self._selected_interval_id) is not None
        ):
            if self._interval_mode == "select":
                if self.receivers(self.interval_delete_requested):
                    self.interval_delete_requested.emit(
                        self._selected_interval_id
                    )
                event.accept()
                return
            if self._interval_mode in ("start", "end", "copy"):
                if self.receivers(self.interval_delete_blocked):
                    self.interval_delete_blocked.emit()
                event.accept()
                return
        super().keyPressEvent(event)

    def _fiducial(
        self, annotation_id: str
    ) -> tuple[str, int, str, bool] | None:
        return next(
            (
                marker
                for marker in self._fiducials
                if marker[0] == annotation_id
            ),
            None,
        )

    def _interval(
        self, annotation_id: str
    ) -> tuple[str, int, int, str] | None:
        return next(
            (value for value in self._intervals if value[0] == annotation_id),
            None,
        )

    def _intervals_at(
        self, position: QPointF, *, pixel_tolerance: float = 0
    ) -> tuple[tuple[str, int, int, str], ...]:
        area = self._plot_rect().adjusted(-pixel_tolerance, 0, pixel_tolerance, 0)
        if self._channel is None or not area.contains(position):
            return ()
        candidates: list[tuple[str, int, int, str]] = []
        for value in self._intervals:
            band = self._visible_interval_band(value)
            if band is not None and band[0] - pixel_tolerance <= position.x() <= band[1] + pixel_tolerance:
                candidates.append(value)
        return tuple(candidates)

    def _interval_boundary_near(
        self,
        position: QPointF,
        interval: tuple[str, int, int, str] | None,
    ) -> str | None:
        if interval is None or not self._plot_rect().adjusted(-8.0, 0, 8.0, 0).contains(position):
            return None
        _annotation_id, start_index, end_exclusive, _color = interval
        draft = (
            self._effective_interval_draft()
            if _annotation_id == self._selected_interval_id
            else None
        )
        if draft is not None:
            start_index, end_exclusive, _color = draft
        first, last = self._visible_range
        candidates: list[tuple[float, str]] = []
        for endpoint, boundary in (
            ("start", start_index),
            ("end", end_exclusive),
        ):
            if boundary is None:
                continue
            if draft is not None:
                visible = first <= boundary <= last + 1
            elif endpoint == "start":
                visible = first <= boundary <= last
            else:
                visible = first < boundary <= last + 1
            if not visible:
                continue
            x = self._interval_boundary_x(boundary)
            distance = abs(position.x() - x)
            if distance <= 8.0:
                candidates.append((distance, endpoint))
        if not candidates:
            return None
        minimum = min(distance for distance, _endpoint in candidates)
        tied = tuple(
            endpoint
            for distance, endpoint in candidates
            if abs(distance - minimum) <= 1e-9
        )
        if self._last_interval_endpoint in tied:
            return self._last_interval_endpoint
        if "start" in tied:
            return "start"
        return tied[0]

    def _interval_boundary_index_at(
        self, position: QPointF, endpoint: str | None
    ) -> int | None:
        if endpoint not in ("start", "end") or self._channel is None:
            return None
        area = self._plot_rect()
        if not area.contains(position):
            return None
        first, last = self._visible_range
        if endpoint == "end" and position.x() >= area.right() - 8.0:
            return min(self._channel.sample_count, last + 1)
        if first == last:
            return first
        fraction = (position.x() - area.left()) / area.width()
        return min(last, max(first, floor(first + fraction * (last - first) + .5)))

    def _interval_boundary_x(self, boundary_index: int) -> float:
        area = self._plot_rect()
        first, last = self._visible_range
        if boundary_index <= first:
            return area.left()
        if boundary_index > last:
            return area.right()
        return self._x(boundary_index / self._channel.fs_hz, area)

    def _visible_interval_band(
        self, interval: tuple[str, int, int, str]
    ) -> tuple[float, float] | None:
        _annotation_id, start_index, end_exclusive, _color = interval
        first, last = self._visible_range
        if end_exclusive <= first or start_index > last:
            return None
        left = self._interval_boundary_x(start_index)
        right = self._interval_boundary_x(end_exclusive)
        if right < left:
            left, right = right, left
        area = self._plot_rect()
        if right - left < 1.0:
            if right >= area.right():
                left = max(area.left(), area.right() - 1.0)
                right = area.right()
            else:
                right = min(area.right(), left + 1.0)
        return left, right

    def _fiducials_at(
        self, position: QPointF
    ) -> tuple[tuple[str, int, str, bool], ...]:
        if self._channel is None or not self._plot_rect().contains(position):
            return ()
        area = self._plot_rect()
        candidates: list[tuple[str, int, str, bool]] = []
        for marker in self._fiducials:
            _annotation_id, sample_index, _color, is_point_event = marker
            x = self._x(sample_index / self._channel.fs_hz, area)
            if is_point_event:
                hit = abs(position.x() - x) <= _POINT_EVENT_HIT_TOLERANCE
            else:
                y = self._y(
                    float(self._channel.samples[sample_index]),
                    area,
                )
                hit = (
                    (position.x() - x) ** 2 + (position.y() - y) ** 2
                    <= _FIDUCIAL_HIT_TOLERANCE**2
                )
            if hit:
                candidates.append(marker)
        return tuple(candidates)

    def wheelEvent(self, event) -> None:
        if self._new_interval_drag_anchor is not None or self._dragging_interval_endpoint is not None:
            event.accept()
            return
        delta = event.angleDelta().y() or event.pixelDelta().y()
        if (self._channel is not None and delta and
                event.modifiers() & Qt.KeyboardModifier.ControlModifier and
                self._plot_rect().contains(event.position())):
            area = self._plot_rect()
            anchor = (event.position().x() - area.left()) / area.width()
            if self.receivers(self.zoom_requested):
                self.zoom_requested.emit(delta > 0, anchor)
            else:
                self.zoom(delta > 0, anchor)
            event.accept()
            return
        super().wheelEvent(event)

    def _cancel_render(self) -> None:
        self._cache_timer.stop()
        self._refresh_timer.stop()
        self._render_worker.cancel(self._render_owner)

    def _geometry_key(self, area: QRectF) -> tuple:
        return (self._target_key, area.x(), area.y(), area.width(), area.height(), self.devicePixelRatioF())

    def _refresh_cache(self) -> None:
        """Preparar trabajo o coordenadas O(ancho), siempre fuera de paintEvent."""
        if self._channel is None:
            return
        area = self._plot_rect()
        columns = max(2, floor(area.width() * self.devicePixelRatioF()) + 1)
        first, last = self._visible_range
        visible_count = last - first + 1
        key = RenderKey(id(self._channel), first, last, columns, self._render_generation)
        if key != self._target_key:
            self._render_worker.cancel(self._render_owner)
            self._target_key = key
            self._indices_key = None
            self._indices = ()
            self._path = QPainterPath()
            self._path_key = None
        if visible_count <= columns:
            if self._indices_key != key:
                self._indices = tuple(range(first, last + 1))
                self._indices_key = key
        if self._indices_key == key:
            geometry = self._geometry_key(area)
            if self._path_key != geometry:
                path = QPainterPath()
                for position, index in enumerate(self._indices):
                    point = QPointF(
                        self._x(index / self._channel.fs_hz, area),
                        self._y(float(self._channel.samples[index]), area),
                    )
                    if position == 0:
                        path.moveTo(point)
                    else:
                        path.lineTo(point)
                self._path = path
                self._path_key = geometry
                self.update()
            self._cache_timer.stop()
        elif self.isVisible():
            self._render_worker.request(self._render_owner, key, self._channel.samples, self._render_priority)
            self._cache_timer.start()

    def _poll_cache(self) -> None:
        result = self._render_worker.take(self._render_owner)
        if result is not None and result.key == self._target_key:
            self._indices = result.indices
            self._indices_key = result.key
            self._prepare_seconds = result.elapsed_s
            self._refresh_cache()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._refresh_cache()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._refresh_cache()

    def hideEvent(self, event) -> None:
        self._cancel_interval_drag()
        self._cancel_pan()
        self._cancel_render()
        super().hideEvent(event)

    def event(self, event: QEvent) -> bool:
        if hasattr(self, "_interval_autoscroll_timer") and event.type() in (
            QEvent.Type.WindowDeactivate, QEvent.Type.UngrabMouse,
        ):
            self._cancel_interval_drag()
            self._cancel_pan()
        result = super().event(event)
        if hasattr(self, "_refresh_timer") and event.type() in (
            QEvent.Type.FontChange, QEvent.Type.ApplicationFontChange,
            QEvent.Type.StyleChange, QEvent.Type.DevicePixelRatioChange,
        ):
            self._refresh_timer.start(0)
        return result

    def _time_ticks(self) -> tuple[float, ...]:
        if self._channel is None:
            return (0.0,)
        first, last = self._visible_range
        start, end = first / self._channel.fs_hz, last / self._channel.fs_hz
        if first == last:
            return (start,)
        return tuple(start + (end - start) * fraction for fraction in (0, 0.25, 0.5, 0.75, 1))

    def _amplitude_ticks(self) -> tuple[float, ...]:
        if self._low == self._high:
            return (self._low,)
        return (self._low, self._low / 2 + self._high / 2, self._high)

    def _plot_rect(self) -> QRectF:
        """Determinar el rectángulo de dibujo para esta señal."""
        metrics = self.fontMetrics()
        amplitude_width = max(metrics.horizontalAdvance(label) for label in _labels(self._amplitude_ticks()))
        time_width = max(metrics.horizontalAdvance(label) for label in _labels(self._time_ticks()))
        left = max(88, amplitude_width + 34, time_width / 2 + 8)
        right = max(24, time_width / 2 + 8)
        return QRectF(left, 48, max(1, self.width() - left - right), max(1, self.height() - 112))

    def _x(self, time: float, area: QRectF) -> float:
        first, last = self._visible_range
        span = (last - first) / self._channel.fs_hz
        fraction = (time - first / self._channel.fs_hz) / span if span else 0.0
        return area.left() + fraction * area.width()

    def _y(self, amplitude: float, area: QRectF) -> float:
        if self._low == self._high:
            return area.center().y()
        # Escalar sólo coordenadas evita overflow al restar extremos finitos.
        scale = max(abs(self._low), abs(self._high))
        low = self._low / scale
        high = self._high / scale
        fraction = (amplitude / scale - low) / (high - low)
        return area.bottom() - 8 - fraction * (area.height() - 16)

    def _sample_path(self, area: QRectF) -> QPainterPath:
        if self._path_key == self._geometry_key(area):
            return self._path
        # Sólo programar actualización; jamás recorrer N ni construir un path aquí.
        if self._channel is not None and not self._refresh_timer.isActive():
            self._refresh_timer.start(0)
        return QPainterPath()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        try:
            painter.fillRect(self.rect(), QColor("#BBC9D0"))
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QColor("#263238"))
            if self._channel is None:
                painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Sin canal")
                return

            area = self._plot_rect()
            painter.drawText(
                QRectF(area.left(), 8, area.width(), 24),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                f"Señal · {self._channel.sample_count} muestras",
            )
            for time, label in zip(self._time_ticks(), _labels(self._time_ticks())):
                x = self._x(time, area)
                painter.setPen(QPen(QColor("#e0e5e8"), 1))
                painter.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
                painter.setPen(QColor("#263238"))
                painter.drawText(
                    QRectF(x - 100, area.bottom() + 8, 200, 20),
                    Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                    label,
                )
            for amplitude, label in zip(self._amplitude_ticks(), _labels(self._amplitude_ticks())):
                y = self._y(amplitude, area)
                painter.setPen(QPen(QColor("#e0e5e8"), 1))
                painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
                painter.setPen(QColor("#263238"))
                painter.drawText(
                    QRectF(30, y - 10, area.left() - 40, 20),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    label,
                )

            painter.setPen(QPen(QColor("#54636c"), 1))
            painter.drawLine(area.topLeft(), area.bottomLeft())
            painter.drawLine(area.bottomLeft(), area.bottomRight())
            painter.drawText(
                QRectF(area.left(), self.height() - 30, area.width(), 22),
                Qt.AlignmentFlag.AlignCenter,
                "Tiempo (s)",
            )
            painter.save()
            painter.translate(17, area.center().y())
            painter.rotate(-90)
            painter.drawText(
                QRectF(-area.height() / 2, -12, area.height(), 24),
                Qt.AlignmentFlag.AlignCenter,
                "Amplitud",
            )
            painter.restore()

            painter.setClipRect(area.adjusted(-3, -3, 3, 3))
            reduced = self._target_key.last - self._target_key.first + 1 > self._target_key.columns
            pen = QPen(QColor("#252c3c"),4)# 1 if reduced else 2)
            if reduced:
                # Qt puede gastar cientos de ms en unir segmentos densos de
                # grosor 2. Una traza cosmética de 1 px evita ese stroker.
                pen.setCosmetic(True)
            painter.setPen(pen)
            path = self._sample_path(area)
            if path.isEmpty() and self._channel.sample_count != 1:
                painter.setPen(QColor("#54636c"))
                painter.drawText(area, Qt.AlignmentFlag.AlignCenter, "Preparando señal…")
            elif self._channel.sample_count == 1:
                painter.setBrush(QColor("#1565c0"))
                painter.drawEllipse(path.currentPosition(), 3, 3)
            else:
                painter.drawPath(path)

            first, last = self._visible_range
            for interval in self._intervals:
                annotation_id, start_index, end_exclusive, color_name = interval
                band = self._visible_interval_band(interval)
                if band is None:
                    continue
                left, right = band
                color = QColor(color_name)
                fill = QColor(color)
                fill.setAlpha(36 if annotation_id == self._selected_interval_id else 22)
                painter.fillRect(
                    QRectF(left, area.top(), right - left, area.height()),
                    fill,
                )
                width = 3 if annotation_id == self._selected_interval_id else 2
                painter.setPen(QPen(color, width))
                if first <= start_index <= last:
                    painter.drawLine(
                        QPointF(self._interval_boundary_x(start_index), area.top()),
                        QPointF(self._interval_boundary_x(start_index), area.bottom()),
                    )
                if first < end_exclusive <= last + 1:
                    painter.drawLine(
                        QPointF(self._interval_boundary_x(end_exclusive), area.top()),
                        QPointF(self._interval_boundary_x(end_exclusive), area.bottom()),
                    )
            draft = self._effective_interval_draft()
            if draft is not None:
                draft_start, draft_end, draft_color_name = draft
                valid = (
                    draft_start is not None
                    and draft_end is not None
                    and draft_start < draft_end
                )
                draft_color = QColor(
                    draft_color_name if valid else "#ef6c00"
                )
                if valid:
                    draft_interval = (
                        "__interval_draft__",
                        draft_start,
                        draft_end,
                        draft_color.name(),
                    )
                    draft_band = self._visible_interval_band(draft_interval)
                    if draft_band is not None:
                        left, right = draft_band
                        fill = QColor(draft_color)
                        fill.setAlpha(72)
                        painter.fillRect(
                            QRectF(left, area.top(), right - left, area.height()),
                            fill,
                        )
                painter.setPen(
                    QPen(draft_color, 3, Qt.PenStyle.DashLine)
                )
                for boundary in (draft_start, draft_end):
                    if boundary is None:
                        continue
                    if first <= boundary <= last + 1:
                        x = self._interval_boundary_x(boundary)
                        painter.drawLine(
                            QPointF(x, area.top()), QPointF(x, area.bottom())
                        )
            for (
                annotation_id,
                sample_index,
                color_name,
                is_point_event,
            ) in self._fiducials:
                if first <= sample_index <= last:
                    color = QColor(color_name)
                    x = self._x(sample_index / self._channel.fs_hz, area)
                    y = self._y(float(self._channel.samples[sample_index]), area)
                    if is_point_event:
                        if annotation_id == self._selected_fiducial_id:
                            painter.setPen(
                                QPen(
                                    QColor("#101820"),
                                    _POINT_EVENT_BAR_WIDTH + 2,
                                )
                            )
                            painter.drawLine(
                                QPointF(x, area.top()),
                                QPointF(x, area.bottom()),
                            )
                        painter.setPen(QPen(color, _POINT_EVENT_BAR_WIDTH))
                        painter.drawLine(
                            QPointF(x, area.top()),
                            QPointF(x, area.bottom()),
                        )
                    else:
                        painter.setBrush(color)
                        painter.setPen(QPen(color, _FIDUCIAL_GUIDE_WIDTH))
                        painter.drawLine(
                            QPointF(x, area.top()),
                            QPointF(x, area.bottom()),
                        )
                        if annotation_id == self._selected_fiducial_id:
                            painter.setPen(QPen(QColor("#101820"), 2))
                            painter.setBrush(Qt.BrushStyle.NoBrush)
                            painter.drawEllipse(QPointF(x, y), 7, 7)
                            painter.setBrush(color)
                            painter.setPen(QPen(color, 2))
                        painter.drawEllipse(QPointF(x, y), 4, 4)
            if (
                self._dragging_fiducial_id is not None
                and self._preview_sample_index is not None
                and (marker := self._fiducial(self._dragging_fiducial_id)) is not None
                and first <= self._preview_sample_index <= last
            ):
                color = QColor(marker[2])
                is_point_event = marker[3]
                preview_index = self._preview_sample_index
                x = self._x(preview_index / self._channel.fs_hz, area)
                y = self._y(float(self._channel.samples[preview_index]), area)
                pen = QPen(
                    color,
                    _POINT_EVENT_BAR_WIDTH
                    if is_point_event
                    else _FIDUCIAL_GUIDE_WIDTH,
                    Qt.PenStyle.DashLine,
                )
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
                if not is_point_event:
                    painter.drawEllipse(QPointF(x, y), 7, 7)
        finally:
            painter.end()


def main() -> int:
    """Ejecutar la demostración sintética usando una instancia del shell S07."""

    application = QApplication.instance()
    if application is None:
        application = QApplication(sys.argv)
    window = StudyWindow()
    view = SignalView(window)
    view.set_channel(Channel((0.0, 1.0, 2.0, 1.0, 0.0, -1.0, -2.0, -1.0, 0.0), 4.0))
    window.setCentralWidget(view)
    window.show()
    return application.exec()


if __name__ == "__main__":
    raise SystemExit(main())
