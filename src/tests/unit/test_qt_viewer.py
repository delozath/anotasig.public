"""Pruebas de coordenadas originales y pintura Qt, sin pytest-qt."""

import os
from threading import Event, get_ident
from time import monotonic, sleep
from collections.abc import Iterator

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6 import sip
from PyQt6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QImage, QPainter
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel, QWidget

from anotasig.domain import Channel
from anotasig.adapters.inbound.qt import viewer as viewer_module
from anotasig.adapters.inbound.qt import render_cache
from anotasig.adapters.inbound.qt.shell import StudyWindow
from anotasig.adapters.inbound.qt.viewer import (
    SignalView,
    _FIDUCIAL_GUIDE_WIDTH,
    _FIDUCIAL_HIT_TOLERANCE,
    _POINT_EVENT_BAR_WIDTH,
    _POINT_EVENT_HIT_TOLERANCE,
    main,
)


@pytest.fixture(scope="session")
def application() -> Iterator[QApplication]:
    existing = QApplication.instance()
    app = existing if isinstance(existing, QApplication) else QApplication([])
    yield app
    app.processEvents()


@pytest.fixture
def view(application: QApplication) -> Iterator[SignalView]:
    widget = SignalView()
    widget.resize(800, 480)
    yield widget
    widget.close()
    widget.deleteLater()
    application.processEvents()
    application.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _image(view: SignalView, application: QApplication) -> QImage:
    view.show()
    _ready(view, application)
    return view.grab().toImage()


def _ready(view: SignalView, application: QApplication) -> None:
    deadline = monotonic() + 5
    while True:
        application.processEvents()
        if view._channel is None or view._path_key == view._geometry_key(view._plot_rect()):
            return
        assert monotonic() < deadline, "caché visual no preparada"
        sleep(.001)


def _blue_near(image: QImage, x: float, y: float) -> bool:
    for px in range(max(0, round(x) - 3), min(image.width(), round(x) + 4)):
        for py in range(max(0, round(y) - 3), min(image.height(), round(y) + 4)):
            color = image.pixelColor(px, py)
            if color.blue() > 140 and color.blue() > color.red() * 2 and color.green() < 150:
                return True
    return False


def _red_near(image: QImage, x: float, y: float) -> bool:
    for px in range(max(0, round(x) - 4), min(image.width(), round(x) + 5)):
        for py in range(max(0, round(y) - 4), min(image.height(), round(y) + 5)):
            color = image.pixelColor(px, py)
            if color.red() > 140 and color.red() > color.blue() * 2:
                return True
    return False


def _color_near(image: QImage, x: float, y: float, expected: str) -> bool:
    target = image.pixelColor(0, 0)
    target.setNamedColor(expected)
    return any(
        abs((color := image.pixelColor(px, py)).red() - target.red()) <= 12
        and abs(color.green() - target.green()) <= 12
        and abs(color.blue() - target.blue()) <= 12
        for px in range(max(0, round(x) - 4), min(image.width(), round(x) + 5))
        for py in range(max(0, round(y) - 4), min(image.height(), round(y) + 5))
    )


def _color_beside_bar(image: QImage, x: float, y: float, expected: str) -> bool:
    target = image.pixelColor(0, 0)
    target.setNamedColor(expected)
    return any(
        abs((color := image.pixelColor(px, py)).red() - target.red()) <= 20
        and abs(color.green() - target.green()) <= 20
        and abs(color.blue() - target.blue()) <= 20
        for px in range(round(x) + 3, round(x) + 7)
        for py in range(round(y) - 2, round(y) + 3)
    )


def test_empty_view_can_paint_show_and_close(view: SignalView, application: QApplication) -> None:
    image = _image(view, application)
    assert not image.isNull()
    assert view.isVisible()
    assert view._sample_path(view._plot_rect()).isEmpty()
    assert view.close()
    application.processEvents()
    assert not view.isVisible()


def test_y_axis_title_is_only_amplitude(view: SignalView, monkeypatch) -> None:
    texts: list[str] = []

    class RecordingPainter:
        RenderHint = QPainter.RenderHint

        def __init__(self, *_args) -> None:
            pass

        def drawText(self, *_args) -> None:
            texts.append(_args[-1])

        def __getattr__(self, _name):
            return lambda *_args, **_kwargs: None

    view.set_channel(Channel((0.0, 1.0, 0.0), 1.0))
    monkeypatch.setattr(viewer_module, "QPainter", RecordingPainter)

    view.paintEvent(None)

    assert "Amplitud" in texts
    assert "Amplitud (valor original)" not in texts


@pytest.mark.parametrize("fractional", [False, True])
def test_copy_source_click_at_endpoint_keeps_target_and_never_starts_drag(view, application, fractional):
    view.set_channel(Channel(tuple(float(i) for i in range(100)), 10))
    view.set_intervals((('target', 20, 40, '#00aa00'), ('source', 40, 70, '#aa0000')))
    selected = []
    view.interval_selected.connect(selected.append)
    view.set_interval_interaction("copy", "target")
    view.show()
    application.processEvents()
    if fractional:
        for width in range(800, 810):
            view.resize(width, 480)
            boundary_x = view._interval_boundary_x(40)
            if round(boundary_x) < boundary_x:
                break
        assert round(boundary_x) < boundary_x
    point = QPoint(round(view._interval_boundary_x(40)), round(view._plot_rect().center().y()))
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=point)
    assert selected == ["source"]
    assert view._selected_interval_id == "target"
    assert view._dragging_interval_endpoint is None
    assert not view._interval_autoscroll_timer.isActive()


@pytest.mark.parametrize("change_target", [False, True])
def test_copy_source_cycles_nested_intervals_and_resets_for_new_target(view, application, change_target):
    view.set_channel(Channel(tuple(float(i) for i in range(101)), 10))
    view.set_intervals((('target', 0, 10, '#00aa00'), ('outer', 20, 80, '#aa0000'),
                        ('inner', 40, 60, '#0000aa'), ('target-2', 90, 100, '#aaaa00')))
    selected = []
    view.interval_selected.connect(selected.append)
    view.set_interval_interaction("copy", "target")
    view.show()
    application.processEvents()
    point = QPoint(round(view._interval_boundary_x(50)), round(view._plot_rect().center().y()))
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=point)
    view.set_interval_interaction("select", "target")
    target = "target-2" if change_target else "target"
    view.set_interval_interaction("copy", target)
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=point)
    assert selected == ["outer", "outer" if change_target else "inner"]
    assert view._selected_interval_id == target
    assert view._dragging_interval_endpoint is None


def test_original_samples_have_independent_time_and_amplitude_anchors(
    view: SignalView,
    application: QApplication,
) -> None:
    original = Channel((2.0, -2.0, 0.0, 2.0, -1.0), 2.0)
    view.set_channel(original)
    image = _image(view, application)
    area = view._plot_rect()
    path = view._sample_path(area)
    assert view._time_ticks() == (0.0, 0.5, 1.0, 1.5, 2.0)
    assert view._amplitude_ticks() == (-2.0, 0.0, 2.0)
    assert path.elementCount() == 5
    # Referencias conocidas: máximo inicial, mínimo al cuarto y cero al centro.
    anchors = (
        (0, area.left(), area.top() + 8),
        (1, area.left() + area.width() / 4, area.bottom() - 8),
        (2, area.center().x(), area.center().y()),
        (4, area.right(), area.center().y() + (area.height() - 16) / 4),
    )
    for index, x, y in anchors:
        element = path.elementAt(index)
        assert (element.x, element.y) == pytest.approx((x, y))
        assert _blue_near(image, x, y)
    assert original.samples == (2.0, -2.0, 0.0, 2.0, -1.0)
    assert original.fs_hz == 2.0


def test_click_maps_visible_pixels_to_nearest_original_sample_half_up(
    view: SignalView,
) -> None:
    view.set_channel(Channel(tuple(float(index) for index in range(11)), 10.0))
    view.set_visible_range(2, 8)
    area = view._plot_rect()

    assert view.sample_index_at(area.topLeft()) == 2
    assert view.sample_index_at(area.topRight()) == 8
    assert view.sample_index_at(area.center()) == 5
    half_between_two_and_three = QPointF(
        area.left() + area.width() * (0.5 / 6),
        area.center().y(),
    )
    assert view.sample_index_at(half_between_two_and_three) == 3
    assert view.sample_index_at(QPointF(area.left() - 1, area.center().y())) is None


def test_only_left_click_inside_plot_emits_original_sample(
    view: SignalView, application: QApplication,
) -> None:
    view.set_channel(Channel(tuple(float(index) for index in range(9)), 4.0))
    view.show()
    application.processEvents()
    samples: list[int] = []
    view.sample_clicked.connect(samples.append)
    center = view._plot_rect().center().toPoint()

    QTest.mouseClick(view, Qt.MouseButton.RightButton, pos=center)
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=QPoint(2, 2))
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=center)

    assert samples == [4]


def test_confirmed_point_geometries_paint_distinctly_and_validate_inputs(
    view: SignalView, application: QApplication,
) -> None:
    channel = Channel((0.0, 3.0, -1.0, 2.0, 0.0), 2.0)
    view.set_channel(channel)
    markers = (
        ("fid-1", 1, "#c62828", False),
        ("event-1", 3, "#00897b", True),
    )
    view.set_fiducials(markers)
    image = _image(view, application)
    area = view._plot_rect()
    for _annotation_id, sample_index, color, _is_point_event in markers:
        x = view._x(sample_index / channel.fs_hz, area)
        y = view._y(float(channel.samples[sample_index]), area)
        assert _color_near(image, x, y, color)
        assert _color_near(image, x, area.top() + 12, color)
    fiducial_x = view._x(1 / channel.fs_hz, area)
    fiducial_y = view._y(float(channel.samples[1]), area)
    event_x = view._x(3 / channel.fs_hz, area)
    event_y = view._y(float(channel.samples[3]), area)
    assert _color_beside_bar(image, fiducial_x, fiducial_y, "#c62828")
    assert not _color_beside_bar(image, event_x, event_y, "#00897b")
    assert (_FIDUCIAL_GUIDE_WIDTH, _POINT_EVENT_BAR_WIDTH) == (2, 3)
    assert view._fiducials == markers
    with pytest.raises(TypeError, match="identidad, índice, color y estilo"):
        view.set_fiducials((1,))
    with pytest.raises(TypeError, match="estilo booleano"):
        view.set_fiducials((("fid-1", True, "red", False),))
    with pytest.raises(TypeError, match="estilo booleano"):
        view.set_fiducials((("fid-1", 1, "red", "point_event"),))
    with pytest.raises(ValueError, match="identidad única"):
        view.set_fiducials(
            (("fid-1", 1, "red", False), ("fid-1", 2, "blue", True))
        )
    with pytest.raises(ValueError, match="color"):
        view.set_fiducials((("fid-1", 1, "not-a-color", False),))
    with pytest.raises(ValueError, match="fuera"):
        view.set_fiducials((("fid-1", 5, "red", False),))


def test_amplitude_fiducial_hits_anchor_and_point_event_hits_full_bar(
    view: SignalView,
) -> None:
    channel = Channel((0.0, 2.0, -1.0, 1.0, 0.0), 2.0)
    view.set_channel(channel)
    view.set_fiducials(
        (
            ("fid-1", 1, "#c62828", False),
            ("event-1", 3, "#00897b", True),
        )
    )
    area = view._plot_rect()
    fiducial_x = view._x(1 / channel.fs_hz, area)
    fiducial_y = view._y(channel.samples[1], area)
    event_x = view._x(3 / channel.fs_hz, area)

    assert tuple(
        marker[0]
        for marker in view._fiducials_at(QPointF(fiducial_x, fiducial_y))
    ) == ("fid-1",)
    assert view._fiducials_at(
        QPointF(fiducial_x, area.bottom() - 3)
    ) == ()
    assert tuple(
        marker[0]
        for marker in view._fiducials_at(QPointF(event_x, area.top() + 3))
    ) == ("event-1",)
    assert view._fiducials_at(
        QPointF(fiducial_x + _FIDUCIAL_HIT_TOLERANCE + .01, fiducial_y)
    ) == ()
    assert view._fiducials_at(
        QPointF(event_x + _POINT_EVENT_HIT_TOLERANCE + .01, area.top() + 3)
    ) == ()


def test_overlapping_intervals_paint_cycle_and_drag_selected_boundary(
    view: SignalView, application: QApplication,
) -> None:
    channel = Channel(tuple(float(index % 3) for index in range(10)), 2.0)
    view.set_channel(channel)
    intervals = (
        ("int-1", 2, 7, "#c62828"),
        ("int-2", 4, 8, "#00897b"),
    )
    view.set_intervals(intervals)
    view.set_interval_interaction("select")
    image = _image(view, application)
    area = view._plot_rect()
    overlap = QPoint(
        round(view._x(5 / channel.fs_hz, area)),
        round(area.center().y()),
    )
    selected: list[str] = []
    endpoints: list[str] = []
    boundaries: list[int] = []
    view.interval_selected.connect(selected.append)
    view.interval_endpoint_activated.connect(endpoints.append)
    view.interval_boundary_requested.connect(boundaries.append)

    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=overlap)
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=overlap)

    assert selected == ["int-1", "int-2"]
    assert boundaries == []
    assert view._selected_interval_id == "int-2"
    assert _color_near(
        image,
        view._interval_boundary_x(2),
        area.center().y(),
        "#c62828",
    )

    start = QPoint(round(view._interval_boundary_x(4)), round(area.center().y()))
    destination = QPoint(round(view._interval_boundary_x(3)), round(area.center().y()))
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(view, destination)
    assert view._dragging_interval_endpoint == "start"
    assert view._interval_drag_preview_index == 3
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=destination)

    assert endpoints == ["start"]
    assert boundaries == [3]
    assert view._dragging_interval_endpoint is None
    assert view._interval_drag_preview_index is None


def test_delete_selected_interval_emits_only_in_select_mode_and_blocks_edit(
    view: SignalView, application: QApplication,
) -> None:
    view.set_channel(Channel((0.0, 1.0, 0.0, 1.0), 2.0))
    view.set_intervals((("int-1", 1, 3, "#c62828"),))
    deleted: list[str] = []
    blocked: list[bool] = []
    view.interval_delete_requested.connect(deleted.append)
    view.interval_delete_blocked.connect(lambda: blocked.append(True))
    view.set_interval_interaction("select", "int-1")
    view.show()
    application.processEvents()

    QTest.keyClick(view, Qt.Key.Key_Delete)

    assert deleted == ["int-1"]
    assert blocked == []

    view.set_interval_interaction("start", "int-1")
    QTest.keyClick(view, Qt.Key.Key_Delete)
    view.set_interval_interaction("copy", "int-1")
    QTest.keyClick(view, Qt.Key.Key_Delete)

    assert deleted == ["int-1"]
    assert blocked == [True, True]


def test_coincident_interval_edges_prefer_last_endpoint_then_start(
    view: SignalView, application: QApplication,
) -> None:
    channel = Channel(tuple(float(index % 5) for index in range(6000)), 2.0)
    view.set_channel(channel)
    interval = ("dense", 100, 101, "#c62828")
    view.set_intervals((interval,))
    view.set_interval_interaction("select", "dense")
    view.show()
    application.processEvents()
    position = QPointF(
        (view._interval_boundary_x(100) + view._interval_boundary_x(101)) / 2,
        view._plot_rect().center().y(),
    )

    assert view._interval_boundary_near(position, interval) == "start"

    view.set_interval_interaction("end", "dense")
    view.set_interval_interaction("select", "dense")

    assert view._interval_boundary_near(position, interval) == "end"


def test_returning_to_selection_cancels_active_interval_drag_and_release(
    view: SignalView, application: QApplication,
) -> None:
    channel = Channel(tuple(float(index % 3) for index in range(10)), 2.0)
    view.set_channel(channel)
    interval = ("int-1", 2, 7, "#c62828")
    view.set_intervals((interval,))
    view.set_interval_draft(2, 7, "#c62828")
    view.set_interval_interaction("select", "int-1")
    view.show()
    application.processEvents()
    source = QPoint(
        round(view._interval_boundary_x(2)),
        round(view._plot_rect().center().y()),
    )
    destination = QPoint(
        round(view._interval_boundary_x(4)),
        round(view._plot_rect().center().y()),
    )
    boundaries: list[int] = []
    view.interval_boundary_requested.connect(boundaries.append)
    view.interval_cancel_requested.connect(
        lambda: view.set_interval_interaction("select", "int-1")
    )

    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=source)
    QTest.mouseMove(view, destination)
    assert view._effective_interval_draft() == (4, 7, "#c62828")

    QTest.keyClick(view, Qt.Key.Key_Escape)
    assert view._dragging_interval_endpoint is None
    assert view._effective_interval_draft() == (2, 7, "#c62828")
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=destination)

    assert boundaries == []


def test_interval_draft_paints_partial_band_and_tracks_drag_live(
    view: SignalView, application: QApplication,
) -> None:
    channel = Channel(tuple(float(index % 3) for index in range(10)), 2.0)
    view.set_channel(channel)
    baseline = _image(view, application)
    area = view._plot_rect()
    view.set_interval_draft(2, None, "#c62828")
    partial = _image(view, application)
    start_x = view._interval_boundary_x(2)

    assert view._effective_interval_draft() == (2, None, "#c62828")
    assert _color_near(partial, start_x, area.top() + 4, "#ef6c00")

    view.set_intervals((("int-1", 2, 6, "#c62828"),))
    view.set_interval_draft(2, 6, "#c62828")
    valid = _image(view, application)
    middle = QPoint(
        round(view._interval_boundary_x(4)),
        round(area.center().y()),
    )
    assert valid.pixelColor(middle) != baseline.pixelColor(middle)

    view.set_interval_interaction("select", "int-1")
    source = QPoint(
        round(view._interval_boundary_x(6)),
        round(area.center().y()),
    )
    destination = QPoint(
        round(view._interval_boundary_x(8)),
        round(area.center().y()),
    )
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=source)
    QTest.mouseMove(view, destination)

    assert view._effective_interval_draft() == (2, 8, "#c62828")

    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=QPoint(2, 2))
    assert view._effective_interval_draft() == (2, 6, "#c62828")


def test_interval_endpoint_mode_supports_click_and_final_boundary(
    view: SignalView, application: QApplication,
) -> None:
    channel = Channel(tuple(float(index) for index in range(10)), 2.0)
    view.set_channel(channel)
    view.show()
    application.processEvents()
    area = view._plot_rect()
    boundaries: list[int] = []
    view.interval_boundary_requested.connect(boundaries.append)

    view.set_interval_interaction("start")
    position = QPoint(round(view._x(3 / channel.fs_hz, area)), round(area.center().y()))
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=position)
    view.set_interval_interaction("end")
    QTest.mouseClick(
        view,
        Qt.MouseButton.LeftButton,
        pos=QPoint(round(area.right()), round(area.center().y())),
    )

    assert boundaries == [3, channel.sample_count]


@pytest.mark.parametrize(("origin_index", "target_index"), ((2, 7), (7, 2)))
def test_new_interval_range_drag_previews_and_emits_ordered_visible_boundaries(
    view: SignalView,
    application: QApplication,
    origin_index: int,
    target_index: int,
) -> None:
    channel = Channel(tuple(float(index) for index in range(10)), 2.0)
    view.set_channel(channel)
    view.set_visible_range(1, 8)
    view.set_interval_draft(None, None, "#c62828")
    view.set_interval_interaction("start")
    baseline = _image(view, application)
    area = view._plot_rect()
    origin = QPoint(
        round(view._interval_boundary_x(origin_index)),
        round(area.center().y()),
    )
    target = QPoint(
        round(view._interval_boundary_x(target_index)),
        round(area.center().y()),
    )
    boundaries: list[int] = []
    view.interval_boundary_requested.connect(boundaries.append)
    visible_before = view.visible_range

    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=origin)
    QTest.mouseMove(view, target)

    assert view._new_interval_drag_anchor == origin_index
    assert view._new_interval_drag_preview_index == target_index
    assert view._effective_interval_draft() == (2, 7, "#c62828")
    preview = _image(view, application)
    middle = QPoint(
        round(view._interval_boundary_x(4)),
        round(area.center().y()),
    )
    assert preview.pixelColor(middle) != baseline.pixelColor(middle)
    assert view.visible_range == visible_before

    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=target)

    assert boundaries == [2, 7]
    assert view._new_interval_drag_anchor is None
    assert view._new_interval_drag_preview_index is None
    assert view.visible_range == visible_before


def test_new_interval_range_drag_preserves_click_and_cancels_invalid_release(
    view: SignalView, application: QApplication,
) -> None:
    channel = Channel(tuple(float(index) for index in range(12)), 2.0)
    view.set_channel(channel)
    view.set_visible_range(2, 8)
    view.set_interval_draft(None, None, "#c62828")
    view.set_interval_interaction("start")
    view.show()
    application.processEvents()
    area = view._plot_rect()
    point = QPoint(
        round(view._interval_boundary_x(4)),
        round(area.center().y()),
    )
    destination = QPoint(
        round(view._interval_boundary_x(7)),
        round(area.center().y()),
    )
    boundaries: list[int] = []
    cancellations: list[bool] = []
    view.interval_boundary_requested.connect(boundaries.append)
    view.interval_cancel_requested.connect(lambda: cancellations.append(True))

    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=point)
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=point)
    assert boundaries == [4]

    boundaries.clear()
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=point)
    QTest.mouseMove(view, destination)
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=QPoint(2, 2))
    assert boundaries == []
    assert view._effective_interval_draft() == (None, None, "#c62828")

    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=point)
    QTest.mouseMove(view, destination)
    QTest.keyClick(view, Qt.Key.Key_Escape)
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=destination)
    assert cancellations == [True]
    assert boundaries == []
    assert view._new_interval_drag_anchor is None

    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=point)
    QTest.mouseMove(view, destination)
    view.set_interval_interaction("select")
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=destination)
    assert boundaries == []
    assert view.visible_range == (2, 8)


def test_new_interval_range_drag_can_end_at_visible_right_exclusive_boundary(
    view: SignalView, application: QApplication,
) -> None:
    channel = Channel(tuple(float(index) for index in range(20)), 2.0)
    view.set_channel(channel)
    view.set_visible_range(5, 10)
    view.set_interval_draft(None, None, "#c62828")
    view.set_interval_interaction("start")
    view.show()
    application.processEvents()
    area = view._plot_rect()
    origin = QPoint(round(area.left()), round(area.center().y()))
    target = QPoint(round(area.right()), round(area.center().y()))
    boundaries: list[int] = []
    view.interval_boundary_requested.connect(boundaries.append)

    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=origin)
    QTest.mouseMove(view, target)
    assert view._effective_interval_draft() == (5, 11, "#c62828")
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=target)

    assert boundaries == [5, 11]
    assert view.visible_range == (5, 10)

    boundaries.clear()
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=target)
    QTest.mouseMove(view, origin)
    assert view._effective_interval_draft() == (5, 11, "#c62828")
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=origin)

    assert boundaries == [5, 11]
    assert view.visible_range == (5, 10)


def test_new_interval_degenerate_right_click_keeps_start_conversion(
    view: SignalView, application: QApplication,
) -> None:
    channel = Channel(tuple(float(index) for index in range(10)), 2.0)
    view.set_channel(channel)
    view.set_interval_draft(None, None, "#c62828")
    view.set_interval_interaction("start")
    view.show()
    application.processEvents()
    boundaries: list[int] = []
    view.interval_boundary_requested.connect(boundaries.append)

    full_area = view._plot_rect()
    full_right = QPoint(round(full_area.right()), round(full_area.center().y()))
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=full_right)

    view.set_visible_range(2, 7)
    partial_area = view._plot_rect()
    partial_right = QPoint(
        round(partial_area.right()), round(partial_area.center().y())
    )
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=partial_right)

    assert boundaries == [9, 7]
    assert all(boundary < channel.sample_count for boundary in boundaries)


@pytest.mark.parametrize("direction", [-1, 1])
def test_new_interval_autoscroll_keeps_absolute_anchor_and_stops_at_record_edge(
    view, application, direction,
):
    view.set_channel(Channel(tuple(float(i) for i in range(41)), 10.0))
    view.set_visible_range(10, 20)
    view.set_interval_draft(None, None, "#c62828")
    view.set_interval_interaction("start")
    view.show()
    application.processEvents()
    area = view._plot_rect()
    y = round(area.center().y())
    origin = QPoint(round(area.center().x()), y)
    outside = QPoint(view.width() + 30 if direction > 0 else -30, y)
    boundaries = []
    view.interval_boundary_requested.connect(boundaries.append)
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=origin)
    QTest.mouseMove(view, outside)
    assert view._interval_autoscroll_timer.isActive()
    for _ in range(50):
        view._autoscroll_interval()
    expected_range = (30, 40) if direction > 0 else (0, 10)
    expected_boundaries = [15, 41] if direction > 0 else [0, 15]
    assert view.visible_range == expected_range
    assert view._new_interval_drag_anchor == 15
    assert view._effective_interval_draft()[:2] == tuple(expected_boundaries)
    assert not view._interval_autoscroll_timer.isActive()
    assert boundaries == []
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=outside)
    assert boundaries == expected_boundaries
    view._autoscroll_interval()
    assert view.visible_range == expected_range
    assert view._new_interval_drag_anchor is None


def test_new_interval_autoscroll_runs_with_stationary_pointer_and_reverses(
    view, application,
):
    view.set_channel(Channel(tuple(float(i) for i in range(101)), 10.0))
    view.set_visible_range(30, 50)
    view.set_interval_draft(None, None, "#c62828")
    view.set_interval_interaction("start")
    view.show()
    application.processEvents()
    area = view._plot_rect()
    y = round(area.center().y())
    middle = QPoint(round(area.center().x()), y)
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=middle)
    QTest.mouseMove(view, QPoint(view.width() + 20, y))
    QTest.qWait(160)
    advanced = view.visible_range
    assert advanced[0] > 30
    assert advanced[1] - advanced[0] == 20
    assert view._new_interval_drag_anchor == 40

    QTest.mouseMove(view, middle)
    assert not view._interval_autoscroll_timer.isActive()
    QTest.qWait(80)
    assert view.visible_range == advanced
    QTest.mouseMove(view, QPoint(-20, y))
    view._autoscroll_interval()
    assert view.visible_range[0] < advanced[0]
    assert view._new_interval_drag_anchor == 40
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=middle)
    after_release = view.visible_range
    QTest.qWait(80)
    assert view.visible_range == after_release
    assert not view._interval_autoscroll_timer.isActive()


@pytest.mark.parametrize(
    "cancellation", ["escape", "mode", "draft", "channel", "hide", "deactivate", "ungrab", "vertical"],
)
def test_new_interval_autoscroll_cancellation_invalidates_later_release(
    view, application, cancellation,
):
    channel = Channel(tuple(float(i) for i in range(101)), 10.0)
    view.set_channel(channel)
    view.set_visible_range(30, 50)
    view.set_interval_draft(None, None, "#c62828")
    view.set_interval_interaction("start")
    view.show()
    application.processEvents()
    area = view._plot_rect()
    y = round(area.center().y())
    middle = QPoint(round(area.center().x()), y)
    outside = QPoint(view.width() + 20, y)
    boundaries = []
    view.interval_boundary_requested.connect(boundaries.append)
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=middle)
    QTest.mouseMove(view, outside)
    view._autoscroll_interval()
    assert view._interval_autoscroll_timer.isActive()
    if cancellation == "escape":
        QTest.keyClick(view, Qt.Key.Key_Escape)
    elif cancellation == "mode":
        view.set_interval_interaction("select")
    elif cancellation == "draft":
        view.set_interval_draft(None, None, None)
    elif cancellation == "channel":
        view.set_channel(channel)
    elif cancellation == "hide":
        view.hide()
    elif cancellation == "deactivate":
        application.sendEvent(view, QEvent(QEvent.Type.WindowDeactivate))
    elif cancellation == "ungrab":
        application.sendEvent(view, QEvent(QEvent.Type.UngrabMouse))
    else:
        QTest.mouseMove(view, QPoint(outside.x(), 2))
    after_cancel = view.visible_range
    assert not view._interval_autoscroll_timer.isActive()
    assert view._new_interval_drag_anchor is None
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=middle)
    QTest.qWait(60)
    assert boundaries == []
    assert view.visible_range == after_cancel


def test_interval_autoscroll_timer_is_destroyed_with_row(application):
    widget = SignalView()
    widget.set_channel(Channel(tuple(float(i) for i in range(101)), 10.0))
    widget.set_visible_range(30, 50)
    widget.set_interval_interaction("start")
    widget.show()
    application.processEvents()
    area = widget._plot_rect()
    y = round(area.center().y())
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, pos=QPoint(round(area.center().x()), y))
    QTest.mouseMove(widget, QPoint(widget.width() + 20, y))
    timer = widget._interval_autoscroll_timer
    assert timer.isActive()
    sip.delete(widget)
    receiver = QWidget()
    QTest.mouseRelease(receiver, Qt.MouseButton.LeftButton, pos=QPoint(2, 2))
    receiver.deleteLater()
    QTest.qWait(80)
    assert sip.isdeleted(timer)


@pytest.mark.parametrize("endpoint", ["start", "end"])
def test_selected_draft_edge_accepts_painted_pixel_outside_fractional_plot(
    view, application, monkeypatch, endpoint,
):
    view.set_channel(Channel(tuple(float(i) for i in range(101)), 10.0))
    view.set_visible_range(30, 50)
    view.set_intervals((("interval", 35, 45, "#c62828"),))
    view.set_interval_draft(30 if endpoint == "start" else 35, 45 if endpoint == "start" else 51, "#c62828")
    view.set_interval_interaction("select", "interval")
    view.interval_endpoint_activated.connect(
        lambda active: view.set_interval_interaction(active, "interval")
    )
    monkeypatch.setattr(view, "_plot_rect", lambda: QRectF(119.5, 48, 568, 168))
    view.show()
    application.processEvents()
    area = view._plot_rect()
    point = QPoint(119 if endpoint == "start" else 688, round(area.center().y()))
    assert not area.contains(QPointF(point))
    requests = []
    view.interval_boundary_requested.connect(requests.append)
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=point)
    assert view._dragging_interval_endpoint == endpoint
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=point)
    assert requests == [30 if endpoint == "start" else 51]


def test_selected_interval_reuses_visible_draft_edges_without_old_or_clamped_hits(
    view,
):
    view.set_channel(Channel(tuple(float(i) for i in range(101)), 10.0))
    view.set_visible_range(30, 50)
    interval = ("interval", 35, 45, "#c62828")
    other = ("other", 36, 46, "#00897b")
    view.set_intervals((interval, other))
    view.set_interval_interaction("end", "interval")
    y = view._plot_rect().center().y()
    def hit(index, target=interval):
        return view._interval_boundary_near(
            QPointF(view._interval_boundary_x(index), y), target
        )

    view.set_interval_draft(40, 48, "#c62828")
    assert hit(40) == "start"
    assert hit(48) == "end"
    assert hit(35) is None
    assert hit(45) is None
    assert hit(36, other) == "start"

    view.set_interval_draft(10, 80, "#c62828")
    assert hit(30) is None
    assert hit(51) is None
    view.set_interval_draft(None, 48, "#c62828")
    assert hit(35) is None
    assert hit(48) == "end"
    view.set_interval_draft(51, None, "#c62828")
    assert hit(51) == "start"
    view.set_interval_draft(35, 30, "#c62828")
    assert hit(30) == "end"


@pytest.mark.parametrize("endpoint", ["start", "end"])
def test_existing_interval_endpoint_drag_autoscrolls_and_keeps_opposite_end(
    view, application, endpoint,
):
    view.set_channel(Channel(tuple(float(i) for i in range(101)), 10.0))
    view.set_visible_range(30, 50)
    view.set_intervals((("interval", 35, 45, "#c62828"),))
    view.set_interval_draft(35, 45, "#c62828")
    view.set_interval_interaction("select", "interval")
    view.interval_endpoint_activated.connect(
        lambda active: view.set_interval_interaction(active, "interval")
    )
    view.show()
    application.processEvents()
    area = view._plot_rect()
    y = round(area.center().y())
    boundaries = []
    view.interval_boundary_requested.connect(boundaries.append)
    origin_index = 35 if endpoint == "start" else 45
    outside = QPoint(-20 if endpoint == "start" else view.width()+20, y)
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=QPoint(round(view._interval_boundary_x(origin_index)), y))
    assert view._dragging_interval_endpoint == endpoint
    QTest.mouseMove(view, outside)
    QTest.qWait(160)
    if endpoint == "start":
        assert view.visible_range[0] < 30
        assert view._effective_interval_draft()[1] == 45
    else:
        assert view.visible_range[0] > 30
        assert view._effective_interval_draft()[0] == 35
    preview = view._interval_drag_preview_index
    assert view._interval_autoscroll_timer.isActive()
    assert boundaries == []
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=outside)
    assert boundaries == [preview]
    assert not view._interval_autoscroll_timer.isActive()
    assert view._dragging_interval_endpoint is None


@pytest.mark.parametrize("cancellation", ["escape", "mode", "hide", "ungrab", "vertical", "draft"])
def test_existing_interval_autoscroll_cancels_without_request(
    view, application, cancellation,
):
    view.set_channel(Channel(tuple(float(i) for i in range(101)), 10.0))
    view.set_visible_range(30, 50)
    view.set_intervals((("interval", 35, 45, "#c62828"),))
    view.set_interval_draft(35, 45, "#c62828")
    view.set_interval_interaction("end", "interval")
    view.show()
    application.processEvents()
    area = view._plot_rect()
    y = round(area.center().y())
    outside = QPoint(view.width()+20, y)
    boundaries = []
    view.interval_boundary_requested.connect(boundaries.append)
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=QPoint(round(view._interval_boundary_x(45)), y))
    QTest.mouseMove(view, outside)
    assert view._interval_autoscroll_timer.isActive()
    if cancellation == "escape":
        QTest.keyClick(view, Qt.Key.Key_Escape)
    elif cancellation == "mode":
        view.set_interval_interaction("start", "interval")
    elif cancellation == "hide":
        view.hide()
    elif cancellation == "ungrab":
        application.sendEvent(view, QEvent(QEvent.Type.UngrabMouse))
    elif cancellation == "draft":
        view.set_interval_draft(None, None, None)
    else:
        QTest.mouseMove(view, QPoint(outside.x(), 2))
    after = view.visible_range
    assert not view._interval_autoscroll_timer.isActive()
    assert view._dragging_interval_endpoint is None
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=outside)
    QTest.qWait(80)
    assert boundaries == []
    assert view.visible_range == after


def test_interval_edges_only_drag_when_visible_and_right_edge_is_reversible(
    view: SignalView, application: QApplication,
) -> None:
    channel = Channel(tuple(float(index) for index in range(20)), 2.0)
    view.set_channel(channel)
    view.set_visible_range(5, 10)
    view.show()
    application.processEvents()
    area = view._plot_rect()
    center_y = round(area.center().y())
    boundaries: list[int] = []
    endpoints: list[str] = []
    view.interval_boundary_requested.connect(boundaries.append)
    view.interval_endpoint_activated.connect(endpoints.append)

    hidden_start = ("partial", 2, 8, "#c62828")
    view.set_intervals((hidden_start,))
    view.set_interval_interaction("start", "partial")
    left = QPoint(round(area.left() + 1), center_y)
    assert view._interval_boundary_near(QPointF(left), hidden_start) is None
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=left)
    assert view._dragging_interval_endpoint is None
    assert view._pending_interval_click
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=left)
    assert boundaries == [5]

    right_edge = ("right-edge", 7, 11, "#00897b")
    view.set_intervals((right_edge,))
    view.set_interval_interaction("end", "right-edge")
    right = QPoint(round(area.right()), center_y)
    assert view._interval_boundary_near(QPointF(right), right_edge) == "end"
    assert view._interval_boundary_index_at(QPointF(right), "end") == 11
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=right)
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=right)

    assert endpoints == ["end"]
    assert boundaries == [5, 11]


def test_interval_selection_uses_entire_visible_painted_band(
    view: SignalView, application: QApplication,
) -> None:
    channel = Channel(tuple(float(index) for index in range(10)), 2.0)
    view.set_channel(channel)
    interval = ("one-sample", 2, 3, "#c62828")
    view.set_intervals((interval,))
    view.set_interval_interaction("select")
    view.show()
    application.processEvents()
    area = view._plot_rect()
    left, right = view._visible_interval_band(interval)
    position = QPoint(
        round(left + (right - left) * .75),
        round(area.center().y()),
    )
    selected: list[str] = []
    view.interval_selected.connect(selected.append)

    assert view.sample_index_at(QPointF(position)) == 3
    assert view._intervals_at(QPointF(position)) == (interval,)
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=position)

    assert selected == ["one-sample"]


def test_minimum_interval_band_is_painted_and_selectable_inside_plot(
    view: SignalView, application: QApplication,
) -> None:
    channel = Channel(tuple(float(index) for index in range(10)), 2.0)
    view.set_channel(channel)
    final = ("final-sample", 9, 10, "#c62828")
    view.set_intervals((final,))
    view.set_interval_interaction("select")
    view.show()
    application.processEvents()
    area = view._plot_rect()
    left, right = view._visible_interval_band(final)
    final_position = QPoint(round(area.right() - .75), round(area.center().y()))
    selected: list[str] = []
    view.interval_selected.connect(selected.append)

    assert (right - left, right) == (1.0, area.right())
    assert view._intervals_at(QPointF(final_position)) == (final,)
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=final_position)

    dense_channel = Channel(tuple(float(index % 5) for index in range(6000)), 2.0)
    view.set_channel(dense_channel)
    dense = ("dense-sample", 100, 101, "#00897b")
    view.set_intervals((dense,))
    view.set_interval_interaction("select")
    application.processEvents()
    left, right = view._visible_interval_band(dense)
    mathematical_right = view._interval_boundary_x(dense[2])
    dense_position = QPoint(round(right - .1), round(view._plot_rect().center().y()))

    assert right - left == 1.0
    assert dense_position.x() > mathematical_right
    assert view._intervals_at(QPointF(dense_position)) == (dense,)
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=dense_position)

    assert selected == ["final-sample", "dense-sample"]


def test_interval_validation_rejects_invalid_identity_bounds_and_color(
    view: SignalView,
) -> None:
    view.set_channel(Channel((0.0, 1.0, 0.0), 1.0))
    with pytest.raises(ValueError, match="límites válidos"):
        view.set_intervals((("int", 2, 2, "red"),))
    with pytest.raises(ValueError, match="identidad única"):
        view.set_intervals((("int", 0, 1, "red"), ("int", 1, 2, "blue")))
    with pytest.raises(ValueError, match="color"):
        view.set_intervals((("int", 0, 1, "not-a-color"),))
    with pytest.raises(ValueError, match="fuera"):
        view.set_intervals((("int", 0, 4, "red"),))


def test_point_event_click_cycles_drag_previews_and_delete_is_semantic(
    view: SignalView, application: QApplication,
) -> None:
    channel = Channel((0.0, 2.0, -1.0, 1.0, 0.0), 2.0)
    view.set_channel(channel)
    view.set_fiducials(
        (
            ("event-1", 1, "#c62828", True),
            ("event-2", 1, "#00897b", True),
        )
    )
    view.show()
    _ready(view, application)
    area = view._plot_rect()
    marker_x = view._x(1 / channel.fs_hz, area)
    top_bar = QPoint(round(marker_x), round(area.top() + 4))
    bottom_bar = QPoint(round(marker_x), round(area.bottom() - 4))
    assert tuple(
        marker[0]
        for marker in view._fiducials_at(
            QPointF(marker_x + _POINT_EVENT_HIT_TOLERANCE, area.top() + 2)
        )
    ) == ("event-1", "event-2")
    assert view._fiducials_at(
        QPointF(marker_x + _POINT_EVENT_HIT_TOLERANCE + .01, area.top() + 2)
    ) == ()
    destination = QPoint(
        round(view._x(3 / channel.fs_hz, area)),
        round(view._y(channel.samples[3], area)),
    )
    selected: list[str] = []
    moved: list[tuple[str, int]] = []
    deleted: list[str] = []
    view.fiducial_selected.connect(selected.append)
    view.fiducial_move_requested.connect(lambda marker, index: moved.append((marker, index)))
    view.fiducial_delete_requested.connect(deleted.append)

    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=top_bar)
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=top_bar)
    assert selected == ["event-1", "event-2"]
    assert view._selected_fiducial_id == "event-2"

    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=bottom_bar)
    QTest.mouseMove(view, destination)
    assert view._dragging_fiducial_id == "event-1"
    assert view._preview_sample_index == 3
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=destination)
    assert moved == [("event-1", 3)]
    assert view._preview_sample_index is None

    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=top_bar)
    QTest.mouseMove(view, QPoint(2, 2))
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=QPoint(2, 2))
    assert moved == [("event-1", 3)]

    QTest.keyClick(view, Qt.Key.Key_Delete)
    assert deleted == [view._selected_fiducial_id]


def test_reduced_annotation_gesture_snaps_to_cached_original_vertex(
    view: SignalView, application: QApplication,
) -> None:
    samples = [0.0] * 6_000
    for index in range(17, len(samples), 37):
        samples[index] = 100.0 + index / len(samples)
    channel = Channel(tuple(samples), 1_000.0)
    view.set_channel(channel)
    view.show()
    _ready(view, application)
    area = view._plot_rect()

    candidates = []
    for index in view._indices:
        if samples[index] < 100:
            continue
        point = QPointF(
            round(view._x(index / channel.fs_hz, area)),
            round(view._y(samples[index], area)),
        )
        if view.sample_index_at(point) != index:
            candidates.append((index, point))
    target, point = candidates[0]
    assert view._annotation_sample_index_at(point) == target
    fallback = area.center()
    assert view._annotation_sample_index_at(fallback) == view.sample_index_at(fallback)

    created: list[int] = []
    view.sample_clicked.connect(created.append)
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=point.toPoint())
    assert created == [target]

    view.set_fiducials((("fid-1", 0, "#c62828", False),))
    origin = QPoint(
        round(view._x(0, area)),
        round(view._y(samples[0], area)),
    )
    moved: list[tuple[str, int]] = []
    view.fiducial_move_requested.connect(lambda marker, index: moved.append((marker, index)))
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=origin)
    QTest.mouseMove(view, point.toPoint())
    assert view._preview_sample_index == target
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=point.toPoint())
    assert moved == [("fid-1", target)]


def test_every_original_sample_is_a_vertex_when_resolution_is_sufficient(view: SignalView) -> None:
    view.resize(1400, 480)
    samples = tuple(float(index % 7) for index in range(1001))
    original = Channel(samples, 250.0)
    view.set_channel(original)
    path = view._sample_path(view._plot_rect())
    assert path.elementCount() == 1001
    assert all(path.elementAt(index).x < path.elementAt(index + 1).x for index in range(1000))
    assert original.samples is samples
    assert view._time_ticks()[-1] == 4.0


def test_resize_repaints_new_extent_and_keeps_original_samples(
    view: SignalView,
    application: QApplication,
) -> None:
    original = Channel((-1.0, 1.0, -1.0), 4.0)
    view.set_channel(original)
    before = _image(view, application)
    old_area = view._plot_rect()
    view.resize(1100, 620)
    after = _image(view, application)
    new_area = view._plot_rect()
    assert (before.width(), before.height()) != (after.width(), after.height())
    assert new_area.width() > old_area.width()
    assert new_area.height() > old_area.height()
    assert _blue_near(after, new_area.center().x(), new_area.top() + 8)
    assert _blue_near(after, new_area.right(), new_area.bottom() - 8)
    assert view._channel is original
    assert original.samples == (-1.0, 1.0, -1.0)
    assert view._time_ticks()[-1] == 0.5


@pytest.mark.parametrize("samples", [(7.0,), (7.0, 7.0, 7.0)])
def test_single_sample_and_constant_channel_paint_only_the_original_level(
    view: SignalView,
    application: QApplication,
    samples: tuple[float, ...],
) -> None:
    view.set_channel(Channel(samples, 10.0))
    image = _image(view, application)
    area = view._plot_rect()
    path = view._sample_path(area)
    assert path.elementCount() == len(samples)
    assert view._amplitude_ticks() == (7.0,)
    assert view._time_ticks()[-1] == (0.0 if len(samples) == 1 else 0.2)
    for index in range(path.elementCount()):
        point = path.elementAt(index)
        assert point.y == pytest.approx(area.center().y())
        assert _blue_near(image, point.x, point.y)


@pytest.mark.parametrize(
    ("invalid", "error"),
    [
        (None, TypeError),
        ((1.0, 2.0), TypeError),
        (Channel((), 1.0), ValueError),
        (Channel((True,), 1.0), TypeError),
        (Channel(("2",), 1.0), TypeError),
        (Channel((None,), 1.0), TypeError),
        (Channel((float("nan"),), 1.0), ValueError),
        (Channel((float("inf"),), 1.0), ValueError),
        (Channel((float("-inf"),), 1.0), ValueError),
        (Channel((10**400,), 1.0), ValueError),
        (Channel((0.0, 1.0), 10**400), ValueError),
        (Channel((0.0, 1.0), 5e-324), ValueError),
    ],
)
def test_invalid_input_keeps_previous_channel_and_pixels(
    view: SignalView,
    application: QApplication,
    invalid: object,
    error: type[Exception],
) -> None:
    previous = Channel((-2.0, 2.0, -2.0), 2.0)
    view.set_channel(previous)
    before = _image(view, application)
    with pytest.raises(error):
        view.set_channel(invalid)  # type: ignore[arg-type]
    assert view._channel is previous
    assert _image(view, application) == before


def test_replacement_updates_trace_time_and_original_amplitude_units(
    view: SignalView,
    application: QApplication,
) -> None:
    view.set_channel(Channel((0, 4, 0), 2))
    before = _image(view, application)
    replacement = Channel((100.0, 50.0, 100.0), 4.0)
    view.set_channel(replacement)
    after = _image(view, application)
    area = view._plot_rect()
    assert after != before
    assert view._amplitude_ticks() == (50.0, 75.0, 100.0)
    assert view._time_ticks()[-1] == 0.5
    assert _blue_near(after, area.center().x(), area.bottom() - 8)
    assert view._channel is replacement


def test_finite_extreme_amplitudes_do_not_overflow_painting(
    view: SignalView,
    application: QApplication,
) -> None:
    view.set_channel(Channel((-1.7e308, 0.0, 1.7e308), 1.0))
    image = _image(view, application)
    area = view._plot_rect()
    assert _blue_near(image, area.center().x(), area.center().y())
    assert _blue_near(image, area.right(), area.top() + 8)


def test_cached_paint_never_selects_or_builds_coordinates_and_height_reuses_indices(
    view: SignalView, application: QApplication, monkeypatch,
) -> None:
    original = Channel(tuple(float(i % 13) for i in range(120000)), 1000.)
    view.set_channel(original)
    _image(view, application)
    path, indices, key = view._path, view._indices, view._target_key
    assert 0 < len(indices) <= 4 * key.columns

    def forbidden(*args, **kwargs):
        raise AssertionError("pintar no debe seleccionar ni reconstruir coordenadas")

    with monkeypatch.context() as patch:
        patch.setattr(render_cache, "select_indices", forbidden)
        coordinates = []
        original_x = view._x

        def axis_x(*args):
            coordinates.append(args)
            return original_x(*args)

        patch.setattr(view, "_x", axis_x)
        for _ in range(4):
            coordinates.clear()
            view.repaint()
            assert not view.grab().isNull()
            assert view._sample_path(view._plot_rect()) is path
            # Sólo cinco marcas temporales por pintura, nunca puntos de traza.
            assert 0 < len(coordinates) <= 10
    view.resize(view.width(), view.height() + 50)
    _ready(view, application)
    assert view._target_key == key
    assert view._indices is indices
    assert view._path is not path
    assert view._channel is original and view._channel.samples is original.samples


def test_rapid_resize_font_and_dpr_publish_only_matching_geometry(
    view: SignalView, application: QApplication, monkeypatch,
) -> None:
    gui_thread = get_ident()
    old_x = view._x

    def gui_x(*args):
        assert get_ident() == gui_thread
        return old_x(*args)

    monkeypatch.setattr(view, "_x", gui_x)
    view.set_channel(Channel(tuple(float(i % 11) for i in range(150000)), 1000.))
    view.show()
    for width in (1100, 650, 1250, 720, 980):
        view.resize(width, 500)
        application.processEvents()
        assert view._render_worker.pending_count <= 1
    _ready(view, application)
    before = view._target_key
    font = view.font()
    font.setPointSize(font.pointSize() + 4)
    view.setFont(font)
    application.processEvents()
    _ready(view, application)
    assert view._path_key == view._geometry_key(view._plot_rect())
    monkeypatch.setattr(view, "devicePixelRatioF", lambda: 2.)
    view._refresh_cache()
    _ready(view, application)
    assert view._target_key.columns > before.columns
    assert len(view._indices) <= 4 * view._target_key.columns


def test_replace_during_preparation_never_installs_stale_indices(
    view: SignalView, application: QApplication, monkeypatch,
) -> None:
    entered, release = Event(), Event()

    def stale_result(samples, key, cancel):
        entered.set()
        assert release.wait(2)
        return (0, len(samples) - 1)

    monkeypatch.setattr(render_cache, "select_indices", stale_result)
    view.set_channel(Channel((1.,) * 80000, 1000.))
    view.show()
    assert entered.wait(2)
    replacement = Channel((0., 8., -8., 0.), 2.)
    view.set_channel(replacement)
    expected = view._path
    release.set()
    deadline = monotonic() + 2
    while view._render_worker.is_running:
        application.processEvents()
        assert monotonic() < deadline
        sleep(.001)
    _ready(view, application)
    assert view._channel is replacement
    assert view._indices == (0, 1, 2, 3)
    assert view._path is expected
    assert view._render_worker.result_count == 0


@pytest.mark.parametrize("destroy", [False, True])
def test_parent_close_or_direct_destruction_cancels_active_worker(
    application: QApplication, monkeypatch, destroy,
) -> None:
    entered = Event()

    def cancellable(samples, key, cancel):
        entered.set()
        assert cancel.wait(2)
        return None

    monkeypatch.setattr(render_cache, "select_indices", cancellable)
    parent = QWidget()
    parent.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
    row = SignalView(parent)
    row.set_channel(Channel((1.,) * 80000, 1000.))
    worker = row._render_worker
    parent.show()
    assert entered.wait(2)
    if destroy:
        parent.deleteLater()
        application.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert sip.isdeleted(row)
    else:
        parent.close()
        assert not row.isVisible()
    deadline = monotonic() + 2
    while worker.is_running:
        application.processEvents()
        assert monotonic() < deadline
        sleep(.001)
    assert worker.pending_count == worker.result_count == 0
    if not destroy:
        parent.deleteLater()
        application.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_demo_reuses_application_and_shell_without_changing_plain_shell(
    application: QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    windows: list[StudyWindow] = []

    def make_window() -> StudyWindow:
        window = StudyWindow()
        windows.append(window)
        return window

    monkeypatch.setattr("anotasig.adapters.inbound.qt.viewer.StudyWindow", make_window)
    observed: list[bool] = []

    def inspect_and_close() -> None:
        window = windows[0]
        central = window.centralWidget()
        observed.append(window.isVisible() and isinstance(central, SignalView))
        if isinstance(central, SignalView):
            observed.append(central._channel is not None and central._channel.sample_count == 9)
            observed.append(central._time_ticks()[-1] == 2.0)
        window.close()
        application.quit()

    QTimer.singleShot(0, inspect_and_close)
    assert main() == 0
    assert observed == [True, True, True]
    assert QApplication.instance() is application
    plain_shell = StudyWindow()
    try:
        assert isinstance(plain_shell.centralWidget(), QLabel)
        assert plain_shell.centralWidget().text() == "Área reservada para señales"
    finally:
        plain_shell.close()
        plain_shell.deleteLater()
        for window in windows:
            window.deleteLater()
        application.processEvents()
        application.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_zoomed_original_range_has_exact_vertices_times_and_global_amplitude(view, application):
    original = Channel(tuple(float(i) for i in range(101)), 10.)
    view.set_channel(original)
    view.set_visible_range(25, 35)
    _image(view, application)
    assert view.visible_range == (25, 35)
    assert view._indices == tuple(range(25, 36))
    assert view._time_ticks() == (2.5, 2.75, 3., 3.25, 3.5)
    assert view._amplitude_ticks() == (0., 50., 100.)
    path, area = view._path, view._plot_rect()
    for vertex, index in enumerate(range(25, 36)):
        point = path.elementAt(vertex)
        assert point.x == pytest.approx(area.left() + (index-25)/10*area.width())
        assert point.y == pytest.approx(view._y(original.samples[index], area))
    assert view._channel is original and view._channel.samples is original.samples


@pytest.mark.parametrize("first,last,error", [
    (-1, 4, ValueError), (1, 101, ValueError), (4, 3, ValueError),
    (3, 3, ValueError), (True, 4, TypeError), (2., 4, TypeError),
])
def test_invalid_visible_range_preserves_previous_range_and_path(view, first, last, error):
    view.set_channel(Channel(tuple(range(101)), 10.))
    view.set_visible_range(20, 40)
    previous = (view.visible_range, view._target_key, view._path)
    with pytest.raises(error):
        view.set_visible_range(first, last)
    assert (view.visible_range, view._target_key, view._path) == previous


@pytest.mark.parametrize("anchor,expected", [(0., (0, 50)), (.25, (13, 63)), (.5, (25, 75)), (1., (50, 100))])
def test_factor_two_and_cursor_anchor_rounding_clamp_and_show_all(view, anchor, expected):
    view.set_channel(Channel(tuple(range(101)), 10.))
    view.zoom(True, anchor)
    assert view.visible_range == expected
    assert abs(expected[0] + anchor * 50 - anchor * 100) <= .5
    view.zoom(False, anchor)
    assert view.visible_range == (0, 100)
    for _ in range(20):
        view.zoom(True, anchor)
    first, last = view.visible_range
    assert last-first == 1 and 0 <= first < last <= 100
    view.show_all()
    assert view.visible_range == (0, 100)


@pytest.mark.parametrize("count", [1, 2, 3])
def test_small_constant_channels_keep_valid_minimum_range(view, application, count):
    view.set_channel(Channel((7.,) * count, 4.))
    for _ in range(4):
        view.zoom(True)
    _image(view, application)
    first, last = view.visible_range
    assert (first, last) == (0, 0) if count == 1 else last-first == 1
    assert view._indices == tuple(range(first, last+1))
    assert view._amplitude_ticks() == (7.,)


def test_zoom_bursts_discard_active_old_range_without_revalidating_channel(view, application, monkeypatch):
    entered, release = Event(), Event()

    def stale_result(samples, key, cancel):
        entered.set()
        assert release.wait(2)
        return (key.first, key.last)

    monkeypatch.setattr(render_cache, "select_indices", stale_result)
    original = Channel((1.,) * 80000, 1000.)
    view.set_channel(original)
    view.show()
    assert entered.wait(2)

    def forbidden(*args):
        raise AssertionError("Zoom no debe revalidar todas las muestras")

    monkeypatch.setattr(view, "set_channel", forbidden)
    for _ in range(10):
        view.zoom(True, .25)
        view.zoom(False, .25)
        assert view._render_worker.pending_count <= 1
    view.set_visible_range(123, 130)
    view.resize(1000, 500)
    release.set()
    _ready(view, application)
    deadline = monotonic() + 2
    while view._render_worker.is_running:
        assert monotonic() < deadline
        sleep(.001)
    assert view.visible_range == (123, 130)
    assert view._indices == tuple(range(123, 131))
    assert (view._target_key.first, view._target_key.last) == (123, 130)
    assert view._render_worker.result_count == 0
    assert view._channel.samples is original.samples


def test_navigation_pan_maps_pixels_clamps_reverses_and_never_annotates(
    view, application,
):
    view.set_channel(Channel(tuple(float(index) for index in range(101)), 10.0))
    view.set_visible_range(20, 60)
    view.set_fiducials((("fid", 40, "#0088cc", False),))
    view.set_selected_fiducial("fid")
    selected: list[str] = []
    moved: list[tuple[str, int]] = []
    deleted: list[str] = []
    samples: list[int] = []
    view.fiducial_selected.connect(selected.append)
    view.fiducial_move_requested.connect(lambda *value: moved.append(value))
    view.fiducial_delete_requested.connect(deleted.append)
    view.sample_clicked.connect(samples.append)
    view.set_annotation_mode_active(False)
    _image(view, application)
    area = view._plot_rect()
    origin = area.center().toPoint()
    left = QPoint(round(origin.x() - area.width() / 4), origin.y())
    right = QPoint(round(area.right()), origin.y())

    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=origin)
    assert view.cursor().shape() == Qt.CursorShape.ClosedHandCursor
    QTest.mouseMove(view, left)
    assert view.visible_range == (30, 70)
    QTest.mouseMove(view, right)
    assert view.visible_range == (0, 40)
    QTest.mouseMove(view, origin)
    assert view.visible_range == (20, 60)
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=origin)
    assert view.cursor().shape() == Qt.CursorShape.OpenHandCursor
    QTest.keyClick(view, Qt.Key.Key_Delete)

    assert selected == [] and moved == [] and deleted == [] and samples == []
    assert view._selected_fiducial_id == "fid"


def test_switching_mode_cancels_pan_and_preserves_destructive_selection(
    view, application,
):
    view.set_channel(Channel(tuple(float(index) for index in range(101)), 10.0))
    view.set_visible_range(20, 60)
    view.set_fiducials((("fid", 40, "#0088cc", False),))
    view.set_selected_fiducial("fid")
    deleted: list[str] = []
    view.fiducial_delete_requested.connect(deleted.append)
    view.set_annotation_mode_active(False)
    _image(view, application)
    area = view._plot_rect()
    origin = area.center().toPoint()

    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=origin)
    assert view._pan_anchor_range == (20, 60)
    view.set_annotation_mode_active(True)
    assert view._pan_anchor_range is None
    QTest.mouseMove(
        view,
        QPoint(round(origin.x() - area.width() / 4), origin.y()),
    )
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=origin)
    assert view.visible_range == (20, 60)
    assert view._selected_fiducial_id == "fid"

    view.set_annotation_mode_active(False)
    QTest.keyClick(view, Qt.Key.Key_Delete)
    assert deleted == []
    view.set_annotation_mode_active(True)
    QTest.keyClick(view, Qt.Key.Key_Delete)
    assert deleted == ["fid"]
