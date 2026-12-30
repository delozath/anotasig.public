"""Estudios apilados, alineación real y sustitución sin pytest-qt."""

import os
from threading import Event
from time import monotonic, sleep
from collections.abc import Iterator

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6 import sip
from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
from PyQt6.QtGui import QImage, QWheelEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QComboBox, QLabel, QToolButton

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
from anotasig.adapters.inbound.qt import render_cache, study_view as study_view_module
from anotasig.adapters.inbound.qt.interval_editor import (
    IntervalDraftPreview,
    IntervalInteractionMode,
)
from anotasig.adapters.inbound.qt.shell import StudyWindow
from anotasig.adapters.inbound.qt.study_view import StudyView, main
from anotasig.adapters.inbound.qt.viewer import SignalView


@pytest.fixture(scope="session")
def application() -> Iterator[QApplication]:
    existing = QApplication.instance()
    app = existing if isinstance(existing, QApplication) else QApplication([])
    yield app
    app.processEvents()


@pytest.fixture
def view(application: QApplication) -> Iterator[StudyView]:
    widget = StudyView()
    widget.resize(960, 600)
    yield widget
    widget.close()
    widget.deleteLater()
    application.processEvents()
    application.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _study(channels: tuple[Channel[float], ...]) -> Study[float]:
    return Study(source_file="fixture", source_format="synthetic", file_sha256="", channels=channels)


def _fixture(channel_count: int) -> Study[float]:
    return _study(
        tuple(
            Channel(tuple((value + index) * (10.0 ** (index % 5)) for value in (0, 2, -2, 1, 0)), 2.0)
            for index in range(channel_count)
        )
    )


def _show(view: StudyView, application: QApplication) -> QImage:
    view.show()
    deadline = monotonic() + 5
    while True:
        application.processEvents()
        if all(row._path_key == row._geometry_key(row._plot_rect()) for row in view._views):
            break
        assert monotonic() < deadline, "filas sin caché preparada"
        sleep(.001)
    return view.grab().toImage()


def _blue_near(image: QImage, x: float, y: float) -> bool:
    return any(
        (color := image.pixelColor(px, py)).blue() > 140
        and color.blue() > color.red() * 2
        and color.green() < 150
        for px in range(max(0, round(x) - 3), min(image.width(), round(x) + 4))
        for py in range(max(0, round(y) - 3), min(image.height(), round(y) + 4))
    )


def _assert_aligned(view: StudyView) -> None:
    for fraction in (0, 0.25, 0.5, 0.75, 1):
        positions = []
        for row in view._views:
            area = row._plot_rect()
            origin = row.mapTo(view, QPoint(0, 0)).x()
            positions.append(origin + area.left() + fraction * area.width())
        assert positions == pytest.approx([positions[0]] * len(positions), abs=1e-9)


def test_interval_autoscroll_shares_viewport_and_cancels_on_study_replacement(
    view, application,
):
    channels = tuple(Channel(tuple(float(i + ch) for i in range(101)), 10.0) for ch in range(3))
    study = _study(channels)
    view.set_study(study)
    view.set_visible_range(30, 50)
    view.set_interval_interaction(IntervalInteractionMode("start", None, None))
    view.set_interval_draft(IntervalDraftPreview("interval", 0, None, None, None))
    _show(view, application)
    row = view._views[0]
    area = row._plot_rect()
    y = round(area.center().y())
    QTest.mousePress(row, Qt.MouseButton.LeftButton, pos=QPoint(round(area.center().x()), y))
    QTest.mouseMove(row, QPoint(row.width() + 20, y))
    for _ in range(3):
        row._autoscroll_interval()
    assert view.visible_range == (33, 53)
    assert all(item.visible_range == (33, 53) for item in view._views)
    assert row._new_interval_drag_anchor == 40
    _assert_aligned(view)
    assert view._study is study
    assert all(item._channel is channel for item, channel in zip(view._views, channels))
    timer = row._interval_autoscroll_timer
    view.set_study(_fixture(2))
    assert sip.isdeleted(timer) or not timer.isActive()
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=QPoint(2, 2))
    QTest.qWait(80)
    assert view.visible_range == (0, 4)
    assert all(item.visible_range == (0, 4) for item in view._views)


def test_interval_autoscroll_waits_for_visible_rows_without_starving_the_cache(
    view, application,
):
    view.set_study(_study(tuple(Channel(tuple(float(i) for i in range(101)), 10.0) for _ in range(2))))
    view.set_visible_range(30, 50)
    view.set_interval_interaction(IntervalInteractionMode("start", None, None))
    _show(view, application)
    row, pending = view._views
    area = row._plot_rect()
    y = round(area.center().y())
    QTest.mousePress(row, Qt.MouseButton.LeftButton, pos=QPoint(round(area.center().x()), y))
    QTest.mouseMove(row, QPoint(row.width()+20, y))
    key = pending._indices_key
    pending._indices_key = None
    pending._render_priority = 0
    row._autoscroll_interval()
    assert view.visible_range == (30, 50)
    assert row._interval_autoscroll_timer.isActive()
    pending._indices_key = key
    row._autoscroll_interval()
    assert view.visible_range == (31, 51)
    QTest.mouseRelease(row, Qt.MouseButton.LeftButton, pos=QPoint(row.width()+20, y))


def test_empty_view_paints_and_closes(view: StudyView, application: QApplication) -> None:
    image = _show(view, application)
    assert not image.isNull()
    assert isinstance(view._scroll.widget(), QLabel)
    assert view._scroll.widget().text() == "Sin estudio"
    assert view._study is None
    assert view._views == ()
    assert view._scroll.verticalScrollBar().maximum() == 0
    assert view.close()
    application.processEvents()
    assert not view.isVisible()


@pytest.mark.parametrize("channel_count", [1, 6, 20])
def test_all_original_channels_order_scales_and_effective_paint(
    view: StudyView, application: QApplication, channel_count: int
) -> None:
    original = _fixture(channel_count)
    view.set_study(original)
    _show(view, application)
    assert view._study is original
    assert len(view._views) == channel_count
    for index, row in enumerate(view._views):
        channel = original.channel(index)
        assert row._channel is channel
        assert row._channel.samples is channel.samples
        label = view.findChild(QLabel, f"channel_label_{index}")
        assert label is not None
        assert label.text() == f"Canal {index + 1} · índice {index}"
        assert row._amplitude_ticks() == (min(channel.samples), (min(channel.samples) + max(channel.samples)) / 2, max(channel.samples))
        assert row._time_ticks() == (0.0, 0.5, 1.0, 1.5, 2.0)
        view._scroll.ensureWidgetVisible(row)
        application.processEvents()
        image = row.grab().toImage()
        area = row._plot_rect()
        path = row._sample_path(area)
        assert path.elementCount() == 5
        # Muestra 1: máximo al 25 %; muestra 2: mínimo al 50 %.
        for sample_index, fraction, y in ((1, 0.25, area.top() + 8), (2, 0.5, area.bottom() - 8)):
            expected_x = area.left() + area.width() * fraction
            vertex = path.elementAt(sample_index)
            assert (vertex.x, vertex.y) == pytest.approx((expected_x, y))
            assert _blue_near(image, expected_x, y)
        if index:
            assert row.y() > view._views[index - 1].y()
    _assert_aligned(view)
    assert view._scroll.horizontalScrollBar().maximum() == 0


def test_channel_labels_use_optional_names_and_keep_exact_fallback(
    view: StudyView, application: QApplication,
) -> None:
    view.set_study(_study((
        Channel((0.0, 1.0), 2.0, name="ECG"),
        Channel((1.0, 0.0), 2.0),
    )))
    _show(view, application)

    assert view.findChild(QLabel, "channel_label_0").text() == "ECG"
    assert view.findChild(QLabel, "channel_label_1").text() == "Canal 2 · índice 1"


def test_visible_channels_hide_rows_without_renumbering_semantic_requests(
    view: StudyView, application: QApplication,
) -> None:
    view.set_study(_study((
        Channel((0.0, 1.0), 2.0, name="ECG"),
        Channel((1.0, 0.0), 2.0, name="EMG"),
        Channel((2.0, 3.0), 2.0, name="RESP"),
    )))
    view.set_visible_channels((0, 2))
    view.show()
    application.processEvents()

    assert view.visible_channel_indices == (0, 2)
    assert view.findChild(QLabel, "channel_label_0").isVisible()
    assert not view.findChild(QLabel, "channel_label_1").isVisible()
    assert view.findChild(QLabel, "channel_label_2").isVisible()
    assert view._views[0].isVisible()
    assert not view._views[1].isVisible()
    assert view._views[2].isVisible()

    requests: list[CreateFiducialRequest] = []
    view.fiducial_requested.connect(requests.append)
    view.set_fiducial_type("fid")
    row = view._views[2]
    QTest.mouseClick(
        row,
        Qt.MouseButton.LeftButton,
        pos=row._plot_rect().center().toPoint(),
    )
    assert requests == [CreateFiducialRequest("fid", 2, 1)]

    with pytest.raises(ValueError, match="al menos un canal"):
        view.set_visible_channels(())
    with pytest.raises(ValueError, match="ordenados"):
        view.set_visible_channels((2, 0))
    assert view.visible_channel_indices == (0, 2)


def test_selected_fiducial_type_turns_row_click_into_semantic_request(
    view: StudyView, application: QApplication,
) -> None:
    view.set_study(_fixture(2))
    _show(view, application)
    requests: list[CreateFiducialRequest] = []
    view.fiducial_requested.connect(requests.append)
    view.set_fiducial_type("fid-peak")
    row = view._views[1]
    assert row.cursor().shape() is Qt.CursorShape.CrossCursor

    QTest.mouseClick(
        row,
        Qt.MouseButton.LeftButton,
        pos=row._plot_rect().center().toPoint(),
    )

    assert requests == [CreateFiducialRequest("fid-peak", 1, 2)]
    view.set_fiducial_type(None)
    assert row.cursor().shape() is Qt.CursorShape.ArrowCursor
    QTest.mouseClick(
        row,
        Qt.MouseButton.LeftButton,
        pos=row._plot_rect().center().toPoint(),
    )
    assert len(requests) == 1


def test_point_event_bar_selection_is_published_to_the_composing_window(
    view: StudyView, application: QApplication,
) -> None:
    study = _fixture(2)
    event = FiducialAnnotation("event-1", "event", 1, 2)
    definition = MarkerDefinition(
        "event", MarkerKind.POINT_EVENT, "Inicio", 1
    )
    view.set_study(study)
    view.set_annotations((event,), (definition,))
    _show(view, application)
    selected: list[str] = []
    view.point_annotation_selected.connect(selected.append)
    row = view._views[1]
    area = row._plot_rect()

    QTest.mouseClick(
        row,
        Qt.MouseButton.LeftButton,
        pos=QPoint(
            round(row._x(event.sample_index / study.fs_hz, area)),
            round(area.center().y()),
        ),
    )

    assert selected == ["event-1"]
    assert view._selected_fiducial_id == "event-1"


def test_confirmed_annotations_are_distributed_by_channel_and_reset_on_study(
    view: StudyView,
) -> None:
    view.set_study(_fixture(2))
    annotations = (
        FiducialAnnotation("fid-1", "fid", 0, 1),
        FiducialAnnotation("fid-2", "fid", 1, 3),
        FiducialAnnotation("fid-3", "other", 0, 2),
        IntervalAnnotation("int-1", "interval", 0, 1, 4),
    )

    view.set_annotations(annotations)

    assert view._annotations == annotations
    channel_zero = view._views[0]._fiducials
    channel_one = view._views[1]._fiducials
    assert tuple(index for _id, index, _color, _style in channel_zero) == (1, 2)
    assert tuple(index for _id, index, _color, _style in channel_one) == (3,)
    assert tuple(
        (start, end)
        for _annotation_id, start, end, _color in view._views[0]._intervals
    ) == ((1, 4),)
    assert channel_zero[0][2] == channel_one[0][2]
    assert channel_zero[0][2] != channel_zero[1][2]
    colors_before = {
        annotation.type_id: color
        for annotation, (_id, _index, color, _style) in zip(
            (annotations[0], annotations[2]), channel_zero
        )
    }
    view.set_annotations(tuple(reversed(annotations)))
    colors_after = {
        annotation.type_id: color
        for annotation, (_id, _index, color, _style) in zip(
            (annotations[2], annotations[0]), view._views[0]._fiducials
        )
    }
    assert colors_after == colors_before
    view.set_visible_range(1, 3)
    assert tuple(
        index for _id, index, _color, _style in view._views[0]._fiducials
    ) == (2, 1)
    assert tuple(
        index for _id, index, _color, _style in view._views[1]._fiducials
    ) == (3,)

    view.set_fiducial_type("fid")
    view.set_study(_fixture(1))
    assert view._annotations == ()
    assert view._fiducial_type_id is None
    assert view._views[0]._fiducials == ()
    assert view._views[0]._intervals == ()


def test_definition_kind_routes_distinct_point_styles_to_signal_view(
    view: StudyView,
) -> None:
    view.set_study(_fixture(1))
    definitions = (
        MarkerDefinition("amplitude", MarkerKind.FIDUCIAL, "Pico", 1),
        MarkerDefinition(
            "temporal",
            MarkerKind.POINT_EVENT,
            "Cambio de fase",
            2,
        ),
    )
    annotations = (
        FiducialAnnotation("fid-1", "amplitude", 0, 1),
        FiducialAnnotation("event-1", "temporal", 0, 2),
    )

    view.set_annotations(annotations, definitions)

    assert tuple(
        (annotation_id, sample_index, is_point_event)
        for annotation_id, sample_index, _color, is_point_event
        in view._views[0]._fiducials
    ) == (("fid-1", 1, False), ("event-1", 2, True))

    with pytest.raises(ValueError, match="catálogo activo"):
        view.set_annotations(annotations, definitions[:1])


def test_interval_selection_and_boundary_click_emit_channel_semantics(
    view: StudyView, application: QApplication,
) -> None:
    study = _fixture(2)
    view.set_study(study)
    view.set_annotations(
        (
            IntervalAnnotation("int-1", "interval", 0, 1, 4),
            IntervalAnnotation("int-2", "interval", 0, 2, 5),
            IntervalAnnotation("int-3", "interval", 1, 1, 4),
        )
    )
    _show(view, application)
    row = view._views[0]
    area = row._plot_rect()
    position = QPoint(
        round(row._x(3 / study.fs_hz, area)),
        round(area.center().y()),
    )
    selected: list[str] = []
    boundaries: list[tuple[int, int]] = []
    view.interval_selected.connect(selected.append)
    view.interval_boundary_requested.connect(
        lambda channel, boundary: boundaries.append((channel, boundary))
    )

    view.set_interval_interaction(IntervalInteractionMode("select", None, None))
    QTest.mouseClick(row, Qt.MouseButton.LeftButton, pos=position)
    QTest.mouseClick(row, Qt.MouseButton.LeftButton, pos=position)
    assert selected == ["int-1", "int-2"]

    view.set_interval_interaction(IntervalInteractionMode("select", None, "int-2"))
    other_row = view._views[1]
    other_area = other_row._plot_rect()
    other_position = QPoint(
        round(other_row._x(2 / study.fs_hz, other_area)),
        round(other_area.center().y()),
    )
    assert all(row._interval_mode == "select" for row in view._views)
    QTest.mouseClick(other_row, Qt.MouseButton.LeftButton, pos=other_position)
    assert selected == ["int-1", "int-2", "int-3"]

    view.set_interval_interaction(IntervalInteractionMode("start", 1, "int-3"))
    boundary = QPoint(
        round(other_row._x(1 / study.fs_hz, other_area)),
        round(other_area.center().y()),
    )
    QTest.mouseClick(other_row, Qt.MouseButton.LeftButton, pos=boundary)
    assert boundaries == [(1, 1)]
    assert view._views[0]._interval_mode is None


def test_last_explicit_annotation_selection_is_unique_and_interval_delete_is_semantic(
    view: StudyView, application: QApplication,
) -> None:
    view.set_study(_fixture(2))
    view.set_annotations(
        (
            FiducialAnnotation("fid-1", "fid", 0, 1),
            IntervalAnnotation("int-1", "interval", 0, 1, 4),
        )
    )
    row = view._views[0]
    interval_deletions: list[DeleteIntervalRequest] = []
    fiducial_deletions: list[DeleteFiducialRequest] = []
    blocked: list[bool] = []
    view.interval_delete_requested.connect(interval_deletions.append)
    view.fiducial_delete_requested.connect(fiducial_deletions.append)
    view.interval_delete_blocked.connect(lambda: blocked.append(True))
    view.set_interval_interaction(IntervalInteractionMode("select", None, None))

    view._select_fiducial("fid-1")
    assert view._selected_fiducial_id == "fid-1"
    assert view._selected_interval_id is None
    view._select_interval("int-1")
    assert view._selected_fiducial_id is None
    assert all(value._selected_fiducial_id is None for value in view._views)
    assert view._selected_interval_id == "int-1"

    QTest.keyClick(row, Qt.Key.Key_Delete)
    assert interval_deletions == [DeleteIntervalRequest("int-1")]
    assert fiducial_deletions == []

    view._select_fiducial("fid-1")
    assert view._selected_interval_id is None
    assert all(value._selected_interval_id is None for value in view._views)
    QTest.keyClick(row, Qt.Key.Key_Delete)
    assert fiducial_deletions == [DeleteFiducialRequest("fid-1")]

    view._select_interval("int-1")
    view.set_interval_interaction(IntervalInteractionMode("end", 0, "int-1"))
    QTest.keyClick(row, Qt.Key.Key_Delete)
    assert interval_deletions == [DeleteIntervalRequest("int-1")]
    assert blocked == [True]


def test_copy_source_click_clears_point_target_and_delete_stays_blocked(
    view: StudyView, application: QApplication,
) -> None:
    study = _fixture(1)
    view.set_study(study)
    view.set_annotations(
        (
            FiducialAnnotation("fid", "fiducial", 0, 2),
            IntervalAnnotation("target", "interval", 0, 0, 1),
            IntervalAnnotation("source", "interval", 0, 3, 5),
        )
    )
    _show(view, application)
    row = view._views[0]
    area = row._plot_rect()
    view.set_interval_interaction(IntervalInteractionMode("select", None, None))
    view._select_interval("target")
    fiducial_position = QPoint(
        round(row._x(2 / study.fs_hz, area)),
        round(row._y(study.channels[0].samples[2], area)),
    )
    QTest.mouseClick(row, Qt.MouseButton.LeftButton, pos=fiducial_position)
    assert view._selected_fiducial_id == "fid"

    copied: list[tuple[str, str]] = []
    fiducial_deletions: list[DeleteFiducialRequest] = []
    interval_deletions: list[DeleteIntervalRequest] = []
    blocked: list[bool] = []
    view.interval_copy_source_selected.connect(
        lambda target, source: copied.append((target, source))
    )
    view.fiducial_delete_requested.connect(fiducial_deletions.append)
    view.interval_delete_requested.connect(interval_deletions.append)
    view.interval_delete_blocked.connect(lambda: blocked.append(True))
    view.set_interval_interaction(IntervalInteractionMode("copy", None, "target"))
    source_position = QPoint(
        round(row._interval_boundary_x(4)),
        round(area.center().y()),
    )

    QTest.mouseClick(row, Qt.MouseButton.LeftButton, pos=source_position)
    QTest.keyClick(row, Qt.Key.Key_Delete)

    assert copied == [("target", "source")]
    assert view._selected_fiducial_id is None
    assert all(value._selected_fiducial_id is None for value in view._views)
    assert view._selected_interval_id == "target"
    assert fiducial_deletions == []
    assert interval_deletions == []
    assert blocked == [True]


def test_successful_point_delete_consumes_target_until_another_explicit_click(
    view: StudyView, application: QApplication,
) -> None:
    annotations = (
        FiducialAnnotation("fid", "fiducial", 0, 2),
        IntervalAnnotation("interval", "interval", 0, 1, 4),
    )
    view.set_study(_fixture(1))
    view.set_annotations(annotations)
    row = view._views[0]
    view.set_interval_interaction(
        IntervalInteractionMode("select", None, "interval")
    )
    view._select_interval("interval")
    view._select_fiducial("fid")
    assert view._interval_interaction.annotation_id == "interval"

    # Un refresco por movimiento conserva el editor, pero no puede restaurar
    # como objetivo destructivo el intervalo descartado por el último clic.
    view.set_annotations(annotations)
    assert view._selected_fiducial_id == "fid"
    assert view._selected_interval_id is None
    assert row._selected_fiducial_id == "fid"
    assert row._selected_interval_id is None

    interval_deletions: list[DeleteIntervalRequest] = []
    view.interval_delete_requested.connect(interval_deletions.append)
    view.set_annotations((annotations[1],))
    assert view._selected_fiducial_id is None
    assert view._selected_interval_id is None
    assert row._selected_fiducial_id is None
    assert row._selected_interval_id is None

    QTest.keyClick(row, Qt.Key.Key_Delete)
    assert interval_deletions == []

    view._select_interval("interval")
    QTest.keyClick(row, Qt.Key.Key_Delete)
    assert interval_deletions == [DeleteIntervalRequest("interval")]


def test_copy_source_signal_keeps_destination_selected_across_channels(view, application):
    view.set_study(_fixture(2))
    view.set_annotations((IntervalAnnotation("target", "interval", 0, 1, 4),
                          IntervalAnnotation("source", "interval", 1, 2, 5)))
    _show(view, application)
    selected, sources = [], []
    view.interval_selected.connect(selected.append)
    view.interval_copy_source_selected.connect(lambda target, source: sources.append((target, source)))
    view.set_interval_interaction(IntervalInteractionMode("copy", None, "target"))
    row = view._views[1]
    QTest.mouseClick(row, Qt.MouseButton.LeftButton,
                    pos=QPoint(round(row._interval_boundary_x(3)), round(row._plot_rect().center().y())))
    assert sources == [("target", "source")]
    assert selected == []
    assert view._selected_interval_id == "target"
    assert view._views[0]._selected_interval_id == "target"


def test_interval_draft_preview_is_routed_only_to_its_channel(
    view: StudyView,
) -> None:
    study = _fixture(2)
    view.set_study(study)
    view.set_annotations(
        (IntervalAnnotation("int-1", "interval", 0, 1, 4),)
    )
    draft = IntervalDraftPreview("interval", 1, None, 2, 5)

    view.set_interval_draft(draft)

    assert view._interval_draft is draft
    assert view._views[0]._interval_draft is None
    start, end, color = view._views[1]._interval_draft
    assert (start, end) == (2, 5)
    assert color == view._views[0]._intervals[0][3]

    view.set_interval_draft(None)
    assert all(row._interval_draft is None for row in view._views)


def test_interval_draft_updates_use_cached_colors_independent_of_annotations(
    view: StudyView, monkeypatch: pytest.MonkeyPatch,
) -> None:
    view.set_study(_fixture(2))
    annotations = tuple(
        IntervalAnnotation(f"int-{index}", "interval", index % 2, 1, 4)
        for index in range(200)
    )
    color_calls: list[int] = []
    original_marker_colors = study_view_module._marker_colors

    def counted_marker_colors(type_ids: tuple[str, ...]) -> dict[str, str]:
        color_calls.append(len(type_ids))
        return original_marker_colors(type_ids)

    monkeypatch.setattr(study_view_module, "_marker_colors", counted_marker_colors)
    view.set_annotations(annotations)
    assert color_calls == [len(annotations)]
    generations = tuple(row._render_generation for row in view._views)

    def unexpected_global_color_calculation(
        type_ids: tuple[str, ...],
    ) -> dict[str, str]:
        raise AssertionError(
            f"el borrador recalculó globalmente {len(type_ids)} tipos"
        )

    monkeypatch.setattr(
        study_view_module,
        "_marker_colors",
        unexpected_global_color_calculation,
    )
    existing = IntervalDraftPreview("interval", 1, None, 2, 5)
    new = IntervalDraftPreview("unconfirmed", 1, None, 2, 5)

    view.set_interval_draft(existing)
    existing_color = view._views[1]._interval_draft[2]
    view.set_interval_draft(new)
    new_color = view._views[1]._interval_draft[2]
    view.set_interval_draft(new)

    assert existing_color == view._marker_color_by_type["interval"]
    assert new_color == view._marker_color_by_type["unconfirmed"]
    assert new_color != existing_color
    assert view._views[1]._interval_draft[2] == new_color
    assert tuple(row._render_generation for row in view._views) == generations


def test_fiducial_selection_rotates_and_emits_only_semantic_move_delete_requests(
    view: StudyView, application: QApplication,
) -> None:
    study = _fixture(2)
    view.set_study(study)
    annotations = (
        FiducialAnnotation("fid-1", "fid", 0, 1),
        FiducialAnnotation("fid-2", "fid", 0, 1),
    )
    view.set_annotations(annotations)
    _show(view, application)
    moves: list[MoveFiducialRequest] = []
    deletions: list[DeleteFiducialRequest] = []
    view.fiducial_move_requested.connect(moves.append)
    view.fiducial_delete_requested.connect(deletions.append)
    row = view._views[0]
    area = row._plot_rect()
    point = QPoint(
        round(row._x(1 / study.fs_hz, area)),
        round(row._y(study.channels[0].samples[1], area)),
    )
    destination = QPoint(
        round(row._x(3 / study.fs_hz, area)),
        round(row._y(study.channels[0].samples[3], area)),
    )

    QTest.mouseClick(row, Qt.MouseButton.LeftButton, pos=point)
    QTest.mouseClick(row, Qt.MouseButton.LeftButton, pos=point)
    assert view._selected_fiducial_id == "fid-2"
    assert view._views[1]._selected_fiducial_id is None

    QTest.mousePress(row, Qt.MouseButton.LeftButton, pos=point)
    QTest.mouseMove(row, destination)
    QTest.mouseRelease(row, Qt.MouseButton.LeftButton, pos=destination)
    assert moves == [MoveFiducialRequest("fid-1", 3)]
    assert view._selected_fiducial_id == "fid-1"

    QTest.keyClick(row, Qt.Key.Key_Delete)
    assert deletions == [DeleteFiducialRequest("fid-1")]


@pytest.mark.parametrize("channel_count", [6, 20])
def test_different_label_widths_resize_and_scroll_preserve_time_pixels_and_data(
    view: StudyView, application: QApplication, channel_count: int
) -> None:
    channels = tuple(
        Channel((-scale, scale, -scale), 4.0)
        for scale in ((1.0, 123456789012.25, 1e-12) * 7)[:channel_count]
    )
    original = _study(channels)
    view.set_study(original)
    _show(view, application)
    natural_lefts = {SignalView._plot_rect(row).left() for row in view._views}
    assert len(natural_lefts) > 1  # El fixture exige márgenes naturales distintos.
    _assert_aligned(view)
    old_width = view._views[0]._plot_rect().width()
    view.resize(1180, 720)
    application.processEvents()
    assert view._views[0]._plot_rect().width() > old_width
    _assert_aligned(view)
    bar = view._scroll.verticalScrollBar()
    assert bar.maximum() > 0
    bar.setValue(bar.maximum())
    application.processEvents()
    _assert_aligned(view)
    assert view._study is original
    assert all(row._channel is channel for row, channel in zip(view._views, channels))
    assert all(row._time_ticks()[-1] == 0.5 for row in view._views)
    last = view._views[-1]
    point = last.mapTo(view._scroll.viewport(), QPoint(round(last._plot_rect().center().x()), round(last._plot_rect().top() + 8)))
    image = view._scroll.viewport().grab().toImage()
    assert view._scroll.viewport().rect().contains(point)
    assert _blue_near(image, point.x(), point.y())


def test_scroll_reaches_channel_twenty_without_changing_time_or_values(
    view: StudyView, application: QApplication
) -> None:
    original = _fixture(20)
    snapshots = tuple(channel.samples for channel in original.channels)
    view.set_study(original)
    _show(view, application)
    bar = view._scroll.verticalScrollBar()
    assert bar.maximum() > 0
    assert view._views[-1].mapTo(view._scroll.viewport(), QPoint(0, 0)).y() > view._scroll.viewport().height()
    bar.setValue(bar.maximum())
    application.processEvents()
    label = view.findChild(QLabel, "channel_label_19")
    assert label is not None and label.text() == "Canal 20 · índice 19"
    label_center = label.mapTo(view._scroll.viewport(), label.rect().center())
    assert view._scroll.viewport().rect().contains(label_center)
    last = view._views[-1]
    assert last.mapTo(view._scroll.viewport(), last.rect().bottomRight()).y() <= view._scroll.viewport().height()
    assert tuple(channel.samples for channel in original.channels) == snapshots
    assert tuple(row._channel for row in view._views) == original.channels
    assert all(row._time_ticks() == (0.0, 0.5, 1.0, 1.5, 2.0) for row in view._views)
    _assert_aligned(view)


@pytest.mark.parametrize("samples", [(7.0,), (7.0, 7.0, 7.0)])
def test_single_sample_and_constants_keep_each_original_level(
    view: StudyView, application: QApplication, samples: tuple[float, ...]
) -> None:
    original = _study(tuple(Channel(tuple(value + index for value in samples), 10.0) for index in range(3)))
    view.set_study(original)
    _show(view, application)
    for index, row in enumerate(view._views):
        image = row.grab().toImage()
        area = row._plot_rect()
        path = row._sample_path(area)
        assert path.elementCount() == len(samples)
        assert row._amplitude_ticks() == (7.0 + index,)
        assert row._time_ticks()[-1] == (len(samples) - 1) / 10.0
        for sample_index in range(len(samples)):
            point = path.elementAt(sample_index)
            assert point.y == pytest.approx(area.center().y())
            assert _blue_near(image, point.x, point.y)
    _assert_aligned(view)


def test_twenty_channels_keep_original_data_and_bounded_chronological_paths(
    view: StudyView, application: QApplication,
) -> None:
    original = _study(tuple(Channel(tuple(float((i + channel) % 7) for i in range(1001)), 250.0) for channel in range(20)))
    view.set_study(original)
    _show(view, application)
    for row, channel in zip(view._views, original.channels):
        path = row._sample_path(row._plot_rect())
        assert 0 < path.elementCount() <= min(1001, 4 * row._target_key.columns)
        assert row._indices[0] == 0 and row._indices[-1] == 1000
        assert all(path.elementAt(i).x < path.elementAt(i + 1).x for i in range(path.elementCount() - 1))
        assert row._channel is channel
        assert row._channel.samples is channel.samples
        assert row._time_ticks()[-1] == 4.0


@pytest.mark.parametrize(
    ("invalid", "error"),
    [
        (None, TypeError),
        (Channel((1.0,), 1.0), TypeError),
        (_study((Channel((1.0,), 1.0), Channel((True,), 1.0))), TypeError),
        (_study((Channel((1.0,), 1.0), Channel(("2",), 1.0))), TypeError),
        (_study((Channel((1.0,), 1.0), Channel((float("nan"),), 1.0))), ValueError),
        (_study((Channel((1.0,), 1.0), Channel((float("inf"),), 1.0))), ValueError),
        (_study((Channel((1.0,), 1.0), Channel((10**400,), 1.0))), ValueError),
        (_study((Channel((0.0, 1.0), 5e-324),)), ValueError),
    ],
)
def test_invalid_replacement_preserves_previous_widgets_scroll_and_pixels(
    view: StudyView, application: QApplication, invalid: object, error: type[Exception]
) -> None:
    previous = _fixture(6)
    view.set_study(previous)
    _show(view, application)
    bar = view._scroll.verticalScrollBar()
    bar.setValue(bar.maximum())
    application.processEvents()
    before = view.grab().toImage()
    prior_views = view._views
    prior_scroll = bar.value()
    with pytest.raises(error):
        view.set_study(invalid)  # type: ignore[arg-type]
    application.processEvents()
    assert view._study is previous
    assert view._views is prior_views
    assert bar.value() == prior_scroll
    assert view.grab().toImage() == before


def test_valid_replacement_updates_channels_labels_scale_and_scroll(
    view: StudyView, application: QApplication
) -> None:
    view.set_study(_fixture(20))
    _show(view, application)
    view._scroll.verticalScrollBar().setValue(view._scroll.verticalScrollBar().maximum())
    replacement = _study((Channel((50.0, 100.0, 50.0), 4.0),))
    view.set_study(replacement)
    image = _show(view, application)
    assert view._study is replacement
    assert len(view.findChildren(SignalView)) == 1
    assert view.findChild(QLabel, "channel_label_19") is None
    assert view._scroll.verticalScrollBar().maximum() == 0
    row = view._views[0]
    assert row._channel is replacement.channel(0)
    assert row._amplitude_ticks() == (50.0, 75.0, 100.0)
    assert row._time_ticks()[-1] == 0.5
    area = row._plot_rect()
    point = row.mapTo(view, QPoint(round(area.center().x()), round(area.top() + 8)))
    assert _blue_near(image, point.x(), point.y())


def test_repeated_study_replacement_cancels_shared_jobs_before_deleting_rows(
    view: StudyView, application: QApplication, monkeypatch,
) -> None:
    entered, release = Event(), Event()

    def stale_result(samples, key, cancel):
        entered.set()
        assert release.wait(2)
        return (0, len(samples) - 1)

    monkeypatch.setattr(render_cache, "select_indices", stale_result)
    original = _study(tuple(Channel((float(i),) * 80000, 1000.) for i in range(6)))
    view.set_study(original)
    view.show()
    assert entered.wait(2)
    application.processEvents()
    worker = view._render_worker
    assert all(row._render_worker is worker for row in view._views)
    assert worker.pending_count <= 6
    for count in (20, 1, 6, 20, 1):
        replacement = _fixture(count)
        view.set_study(replacement)
        application.processEvents()
        assert view._study is replacement
        assert worker.pending_count == 0
        assert all(row._render_worker is worker for row in view._views)
    release.set()
    deadline = monotonic() + 2
    while worker.is_running:
        application.processEvents()
        assert monotonic() < deadline
        sleep(.001)
    assert worker.result_count == 0
    image = _show(view, application)
    assert not image.isNull()
    _assert_aligned(view)


@pytest.mark.parametrize("channel_count", [1, 6, 20])
def test_demo_event_loop_uses_requested_count_reuses_application_and_preserves_shell(
    application: QApplication, monkeypatch: pytest.MonkeyPatch, channel_count: int
) -> None:
    windows: list[StudyWindow] = []

    def make_window() -> StudyWindow:
        window = StudyWindow()
        windows.append(window)
        return window

    monkeypatch.setattr(
        "anotasig.adapters.inbound.qt.study_view.StudyWindow", make_window
    )
    observed: list[bool] = []

    def inspect_and_close() -> None:
        window = windows[0]
        central = window.centralWidget()
        observed.append(window.isVisible() and isinstance(central, StudyView))
        if isinstance(central, StudyView):
            observed.append(central._study is not None and central._study.channel_count == channel_count)
            observed.append(all(row._time_ticks()[-1] == 2.0 for row in central._views))
        window.close()
        application.quit()

    QTimer.singleShot(0, inspect_and_close)
    assert main(["--channels", str(channel_count)]) == 0
    assert observed == [True, True, True]
    assert QApplication.instance() is application
    plain = StudyWindow()
    try:
        assert isinstance(plain.centralWidget(), QLabel)
        assert plain.centralWidget().text() == "Área reservada para señales"
    finally:
        plain.close()
        plain.deleteLater()
        for window in windows:
            window.deleteLater()
        application.processEvents()
        application.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _wheel(row, application, delta, ctrl, fraction=.5):
    area = row._plot_rect()
    position = QPointF(area.left()+fraction*area.width(), area.center().y())
    window = row.window()
    local = QPointF(row.mapTo(window, QPoint(0, 0))) + position
    global_position = QPointF(row.mapToGlobal(QPoint(0, 0))) + position
    event = QWheelEvent(local, global_position, QPoint(), QPoint(0, delta),
                        Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.ControlModifier if ctrl else Qt.KeyboardModifier.NoModifier,
                        Qt.ScrollPhase.NoScrollPhase, False)
    # Entregar a QWindow permite hit-test/propagación reales de QWidgetWindow.
    application.sendEvent(window.windowHandle(), event)
    application.processEvents()
    return event


def test_empty_and_minimum_studies_have_disabled_zoom_controls(view, application):
    assert view.visible_range is None
    assert not any(button.isEnabled() for button in (view._zoom_in, view._zoom_out, view._zoom_all))
    view.zoom(True)
    view.show_all()
    with pytest.raises(ValueError):
        view.set_visible_range(0, 1)
    for count in (1, 2):
        view.set_study(_study((Channel((7.,)*count, 4.),)))
        _show(view, application)
        view.zoom(True)
        assert view.visible_range == (0, count-1)
        assert not any(button.isEnabled() for button in (view._zoom_in, view._zoom_out, view._zoom_all))


@pytest.mark.parametrize("channels", [1, 6, 20])
def test_buttons_share_range_atomically_preserve_amplitudes_and_align_after_zoom(view, application, monkeypatch, channels):
    original = _study(tuple(Channel(tuple(float(i)*(10.**(c%5)) for i in range(101)), 10.) for c in range(channels)))
    view.set_study(original)
    _show(view, application)
    amplitudes = tuple(row._amplitude_ticks() for row in view._views)
    for row in view._views:
        refresh = row._refresh_cache

        def check_all_first(refresh=refresh):
            assert all(peer.visible_range == view.visible_range for peer in view._views)
            refresh()

        monkeypatch.setattr(row, "_refresh_cache", check_all_first)
    view._zoom_in.click()
    assert view.visible_range == (25, 75)
    assert all(row.visible_range == (25, 75) for row in view._views)
    _show(view, application)
    _assert_aligned(view)
    assert tuple(row._amplitude_ticks() for row in view._views) == amplitudes
    assert view._zoom_out.isEnabled() and view._zoom_all.isEnabled()
    assert "2.5–7.5 s" in view._range_label.text()
    view.resize(1100, 650)
    application.processEvents()
    _assert_aligned(view)
    assert view.visible_range == (25, 75)
    view._zoom_out.click()
    assert view.visible_range == (0, 100)
    view._zoom_in.click()
    view._zoom_all.click()
    assert view.visible_range == (0, 100)
    assert view._study is original


def test_ctrl_wheel_uses_cursor_anchor_for_all_rows_and_plain_wheel_scrolls(view, application):
    original = _study(tuple(Channel(tuple(range(101)), 10.) for _ in range(6)))
    view.set_study(original)
    _show(view, application)
    row = view._views[0]
    assert _wheel(row, application, 120, True, .25).isAccepted()
    assert view.visible_range == (13, 63)
    assert all(peer.visible_range == view.visible_range for peer in view._views)
    bar = view._scroll.verticalScrollBar()
    bar.setValue(0)
    # La entrega sintética QWindow no propaga rueda normal ni para QWidget
    # puro (baseline separado). Comprobar los dos componentes explícitamente.
    position = row._plot_rect().center()
    global_position = QPointF(row.mapToGlobal(QPoint(0, 0))) + position
    plain = QWheelEvent(position, global_position, QPoint(), QPoint(0, -120),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                        Qt.ScrollPhase.NoScrollPhase, False)
    application.sendEvent(row, plain)
    assert not plain.isAccepted()
    viewport_position = QPointF(row.mapTo(view._scroll.viewport(), QPoint(0, 0))) + position
    delivered = QWheelEvent(viewport_position, global_position, QPoint(), QPoint(0, -120),
                            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                            Qt.ScrollPhase.NoScrollPhase, False)
    application.sendEvent(view._scroll.viewport(), delivered)
    application.processEvents()
    assert bar.value() > 0
    assert view.visible_range == (13, 63)
    view._scroll.ensureWidgetVisible(view._views[-1])
    application.processEvents()
    _wheel(view._views[-1], application, -120, True, .75)
    assert view.visible_range == (0, 100)


def test_invalid_range_or_study_preserves_zoom_scroll_and_valid_replacement_resets(view, application):
    view.set_study(_study(tuple(Channel(tuple(range(101)), 10.) for _ in range(6))))
    view.zoom(True)
    _show(view, application)
    bar = view._scroll.verticalScrollBar()
    bar.setValue(bar.maximum())
    before = (view.visible_range, bar.value(), view._views)
    with pytest.raises(ValueError):
        view.set_visible_range(5, 5)
    with pytest.raises(ValueError):
        view.set_study(_study((Channel((float("nan"),), 1.),)))
    assert (view.visible_range, bar.value(), view._views) == before
    view.set_study(_fixture(1))
    assert view.visible_range == (0, 4)


def test_time_controls_empty_full_and_smallest_movable_window(view, application):
    previous = view.findChild(QToolButton, "time_previous")
    following = view.findChild(QToolButton, "time_next")
    assert previous is view._time_previous and following is view._time_next
    assert previous.arrowType() == Qt.ArrowType.LeftArrow
    assert following.arrowType() == Qt.ArrowType.RightArrow
    for button in (previous, following):
        assert not button.isEnabled()
        assert "20 %" in button.accessibleName() and "20 %" in button.toolTip()
    view.shift_time(-1)
    view.shift_time(1)
    assert view.visible_range is None
    for count in (1, 2, 3):
        view.set_study(_study((Channel((7.,) * count, 4.),)))
        _show(view, application)
        before = (view.visible_range, view._views[0]._target_key)
        view.shift_time(-1)
        view.shift_time(1)
        assert (view.visible_range, view._views[0]._target_key) == before
        assert not previous.isEnabled() and not following.isEnabled()
    view.set_visible_range(0, 1)
    assert not previous.isEnabled() and following.isEnabled()
    QTest.mouseClick(following, Qt.MouseButton.LeftButton)
    assert view.visible_range == (1, 2)
    assert previous.isEnabled() and not following.isEnabled()
    QTest.mouseClick(previous, Qt.MouseButton.LeftButton)
    assert view.visible_range == (0, 1)
    view.resize(460, 320)
    application.processEvents()
    assert (view.width(), view.height()) == (460, 320)
    assert not previous.isEnabled() and following.isEnabled()


def test_time_shift_selector_options_grouping_and_zoom_state(view, application):
    selector = view.findChild(QComboBox, "time_shift_percentage")
    label = view.findChild(QLabel, "time_shift_label")
    assert selector is view._time_shift_percentage
    assert label is view._time_shift_label and label.text() == "Avance:"
    assert [selector.itemText(index) for index in range(selector.count())] == [
        "10 %", "20 %", "30 %", "40 %", "50 %",
        "60 %", "70 %", "80 %", "90 %", "100 %",
    ]
    assert [selector.itemData(index) for index in range(selector.count())] == [
        10, 20, 30, 40, 50, 60, 70, 80, 90, 100,
    ]
    assert selector.currentData() == 20
    assert not selector.isEnabled()

    view.set_study(_study((Channel(tuple(range(101)), 10.),)))
    _show(view, application)
    assert not selector.isEnabled()
    view.zoom(True)
    assert selector.isEnabled()
    assert (
        view._zoom_all.geometry().right()
        < label.geometry().left()
        < selector.geometry().left()
        < view._time_previous.geometry().left()
        < view._time_next.geometry().left()
    )

    selector.setCurrentIndex(selector.findData(100))
    for button in (view._time_previous, view._time_next):
        assert "100 %" in button.accessibleName()
        assert "100 %" in button.toolTip()
    assert "100 %" in view._navigation_toolbar.toolTip()
    view.show_all()
    assert not selector.isEnabled()


@pytest.mark.parametrize(
    ("percentage", "expected"),
    [(10, (22, 41)), (20, (24, 43)), (30, (26, 45)),
     (40, (28, 47)), (50, (30, 49)), (60, (32, 51)),
     (70, (34, 53)), (80, (36, 55)), (90, (38, 57)),
     (100, (40, 59))],
)
def test_selected_time_percentage_controls_half_up_step(view, percentage, expected):
    view.set_study(_study((Channel(tuple(range(101)), 10.),)))
    view.set_visible_range(20, 39)
    selector = view.findChild(QComboBox, "time_shift_percentage")
    selector.setCurrentIndex(selector.findData(percentage))

    view.shift_time(1)

    assert view.visible_range == expected
    view.shift_time(-1)
    assert view.visible_range == (20, 39)


def test_selected_time_percentage_rounds_exact_half_up(view):
    view.set_study(_study((Channel(tuple(range(101)), 10.),)))
    view.set_visible_range(20, 24)
    selector = view.findChild(QComboBox, "time_shift_percentage")
    selector.setCurrentIndex(selector.findData(30))

    view.shift_time(1)

    assert view.visible_range == (22, 26)


@pytest.mark.parametrize(
    ("initial", "advanced"),
    [((10, 11), (11, 12)), ((10, 12), (11, 13)), ((10, 15), (11, 16)),
     ((10, 16), (11, 17)), ((10, 20), (12, 22)), ((10, 24), (13, 27))],
)
def test_time_step_rounds_half_up_and_reverses_away_from_edges(view, initial, advanced):
    view.set_study(_study((Channel(tuple(range(41)), 10.),)))
    view.set_visible_range(*initial)
    view.shift_time(1)
    assert view.visible_range == advanced
    view.shift_time(-1)
    assert view.visible_range == initial


def test_time_edges_clamp_without_shortening_and_repeated_edge_is_noop(view, application):
    view.set_study(_study((Channel(tuple(range(40)), 10.),)))
    view.set_visible_range(3, 17)
    _show(view, application)
    view.shift_time(-1)
    assert view.visible_range == (0, 14)
    assert not view._time_previous.isEnabled() and view._time_next.isEnabled()
    key = view._views[0]._target_key
    view.shift_time(-1)
    assert view._views[0]._target_key == key
    actual = []
    while view._time_next.isEnabled():
        QTest.mouseClick(view._time_next, Qt.MouseButton.LeftButton)
        actual.append(view.visible_range)
    assert actual == [
        (3, 17), (6, 20), (9, 23), (12, 26), (15, 29),
        (18, 32), (21, 35), (24, 38), (25, 39),
    ]
    assert view._time_previous.isEnabled()
    key = view._views[0]._target_key
    view.shift_time(1)
    assert view.visible_range == (25, 39) and view._views[0]._target_key == key


@pytest.mark.parametrize(
    ("direction", "error"),
    [(True, TypeError), (False, TypeError), (None, TypeError), (1., TypeError),
     ("-1", TypeError), (0, ValueError), (2, ValueError), (-2, ValueError)],
)
def test_invalid_time_direction_preserves_state_even_without_study(view, application, direction, error):
    with pytest.raises(error):
        view.shift_time(direction)
    view.set_study(_study(tuple(Channel(tuple(range(101)), 10.) for _ in range(6))))
    view.zoom(True)
    view.shift_time(1)
    _show(view, application)
    bar = view._scroll.verticalScrollBar()
    bar.setValue(bar.maximum())
    application.processEvents()
    before = (view.visible_range, view._views, bar.value(), view.grab().toImage())
    with pytest.raises(error):
        view.shift_time(direction)
    application.processEvents()
    assert (view.visible_range, view._views, bar.value(), view.grab().toImage()) == before


@pytest.mark.parametrize("channels", [1, 6, 20])
def test_time_buttons_change_all_rows_before_refresh_and_preserve_originals(view, application, monkeypatch, channels):
    original = _study(tuple(Channel(tuple(float(i) * 10. ** (c % 5) for i in range(101)), 10.) for c in range(channels)))
    view.set_study(original)
    view.zoom(True)
    _show(view, application)
    amplitudes = tuple(row._amplitude_ticks() for row in view._views)
    references = tuple(channel.samples for channel in original.channels)
    bar = view._scroll.verticalScrollBar()
    bar.setValue(bar.maximum())
    application.processEvents()
    prior_scroll = bar.value()
    for row in view._views:
        refresh = row._refresh_cache

        def check_all_first(refresh=refresh):
            assert all(peer.visible_range == view.visible_range for peer in view._views)
            refresh()

        monkeypatch.setattr(row, "_refresh_cache", check_all_first)
    QTest.mouseClick(view._time_next, Qt.MouseButton.LeftButton)
    assert view.visible_range == (35, 85)
    _show(view, application)
    assert all(row._time_ticks() == pytest.approx((3.5, 4.75, 6.0, 7.25, 8.5)) for row in view._views)
    for row in view._views:
        assert row._indices == tuple(range(35, 86))
        path = row._sample_path(row._plot_rect())
        assert path.elementCount() == 51
        assert path.elementAt(0).x == pytest.approx(row._plot_rect().left())
        assert path.elementAt(50).x == pytest.approx(row._plot_rect().right())
    _assert_aligned(view)
    view.resize(1120, 660)
    _show(view, application)
    _assert_aligned(view)
    view._time_previous.click()
    assert view.visible_range == (25, 75)
    assert tuple(row._amplitude_ticks() for row in view._views) == amplitudes
    assert view._study is original
    assert all(row._channel is channel and row._channel.samples is samples
               for row, channel, samples in zip(view._views, original.channels, references))
    # Un resize puede ajustar el máximo vertical; las flechas no mueven la barra.
    assert prior_scroll >= bar.value()
    scroll_after_resize = bar.value()
    view.shift_time(1)
    assert bar.value() == scroll_after_resize


def test_zoom_show_all_and_replacement_refresh_time_control_states(view, application):
    view.set_study(_study(tuple(Channel(tuple(range(101)), 10.) for _ in range(6))))
    _show(view, application)
    assert not view._time_previous.isEnabled() and not view._time_next.isEnabled()
    view._zoom_in.click()
    assert view._time_previous.isEnabled() and view._time_next.isEnabled()
    view.set_visible_range(0, 50)
    assert not view._time_previous.isEnabled() and view._time_next.isEnabled()
    view.shift_time(1)
    before = (view.visible_range, view._views, view._time_previous.isEnabled(), view._time_next.isEnabled())
    with pytest.raises(ValueError):
        view.set_visible_range(1, 1)
    with pytest.raises(ValueError):
        view.set_study(_study((Channel((float("nan"),), 1.),)))
    assert (view.visible_range, view._views, view._time_previous.isEnabled(), view._time_next.isEnabled()) == before
    view._zoom_out.click()
    assert view.visible_range == (0, 100)
    assert not view._time_previous.isEnabled() and not view._time_next.isEnabled()
    view.zoom(True)
    view.shift_time(-1)
    view._zoom_all.click()
    assert view.visible_range == (0, 100)
    assert not view._time_previous.isEnabled() and not view._time_next.isEnabled()
    view.zoom(True)
    view.shift_time(1)
    view.set_study(_fixture(1))
    assert view.visible_range == (0, 4)
    assert not view._time_previous.isEnabled() and not view._time_next.isEnabled()


def test_time_bursts_discard_stale_work_and_close_cancels_pending(view, application, monkeypatch):
    original = _study(tuple(Channel(tuple(float(i % 13) for i in range(80001)), 1000.) for _ in range(6)))
    view.set_study(original)
    _show(view, application)
    worker = view._render_worker
    select = render_cache.select_indices
    entered, release = Event(), Event()
    first = True

    def delayed_stale(samples, key, cancel):
        nonlocal first
        if first:
            first = False
            entered.set()
            assert release.wait(3)
            return (0, len(samples) - 1)  # Resultado obsoleto deliberadamente no cooperativo.
        return select(samples, key, cancel)

    def forbid_revalidation(*args, **kwargs):
        raise AssertionError("Las flechas no vuelven a validar muestras originales.")

    monkeypatch.setattr(render_cache, "select_indices", delayed_stale)
    monkeypatch.setattr(SignalView, "set_channel", forbid_revalidation)
    try:
        view.zoom(True)
        assert entered.wait(2)
        for direction in (1,) * 12 + (-1,) * 12 + (1,) * 3:
            view.shift_time(direction)
            assert worker.pending_count <= len(view._views)
            assert worker.result_count <= len(view._views)
        assert view.visible_range == (24000, 64000)
    finally:
        release.set()
    _show(view, application)
    for row in view._views:
        assert row._indices_key == row._target_key
        assert (row._target_key.first, row._target_key.last) == (24000, 64000)
        assert (row._indices[0], row._indices[-1]) == (24000, 64000)
    _assert_aligned(view)
    entered.clear()
    release.clear()
    first = True
    try:
        view.shift_time(-1)
        assert entered.wait(2)
        assert view.close()
        assert worker.pending_count == 0 and worker.result_count == 0
    finally:
        release.set()
    deadline = monotonic() + 3
    while worker.is_running:
        application.processEvents()
        assert monotonic() < deadline
        sleep(.001)
    assert worker.pending_count == 0 and worker.result_count == 0
    assert view._study is original


def test_finish_editing_preserves_draft_and_pan_moves_shared_viewport(
    view, application,
):
    study = _study(
        tuple(
            Channel(tuple(float(index + channel) for index in range(101)), 10.0)
            for channel in range(3)
        )
    )
    interval = IntervalAnnotation("interval", "type", 0, 25, 50)
    draft = IntervalDraftPreview("type", 0, "interval", 25, 55)
    view.set_study(study)
    view.set_annotations((interval,))
    view.set_interval_interaction(IntervalInteractionMode("end", 0, "interval"))
    view.set_interval_draft(draft)
    view.set_visible_range(20, 60)
    _show(view, application)
    bar = view._scroll.verticalScrollBar()
    bar.setValue(bar.maximum())
    application.processEvents()
    scroll_before = bar.value()

    assert view.annotation_mode_active
    assert view._finish_editing.isEnabled()
    assert "navegación" in view._finish_editing.accessibleName()
    QTest.mouseClick(view._finish_editing, Qt.MouseButton.LeftButton)
    assert not view.annotation_mode_active
    assert not view._finish_editing.isEnabled()
    assert view._interval_interaction == IntervalInteractionMode(
        "end", 0, "interval"
    )
    assert view._interval_draft == draft
    assert view._selected_interval_id == "interval"
    view.set_annotations((interval,))
    assert not view.annotation_mode_active
    assert view._interval_draft == draft

    row = view._views[0]
    area = row._plot_rect()
    origin = area.center().toPoint()
    target = QPoint(round(origin.x() - area.width() / 4), origin.y())
    QTest.mousePress(row, Qt.MouseButton.LeftButton, pos=origin)
    QTest.mouseMove(row, target)
    QTest.mouseRelease(row, Qt.MouseButton.LeftButton, pos=target)
    assert view.visible_range == (30, 70)
    assert all(item.visible_range == (30, 70) for item in view._views)
    assert bar.value() == scroll_before
    QTest.mouseClick(view._time_previous, Qt.MouseButton.LeftButton)
    assert view.visible_range == (22, 62)

    view.resume_annotation_editing()
    assert view.annotation_mode_active
    before = view.visible_range
    QTest.mousePress(row, Qt.MouseButton.LeftButton, pos=origin)
    QTest.mouseMove(row, target)
    QTest.mouseRelease(row, Qt.MouseButton.LeftButton, pos=target)
    assert view.visible_range == before
    assert view._interval_draft == draft
