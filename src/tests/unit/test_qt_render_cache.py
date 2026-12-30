"""Reducción de extremos y ciclo de vida del trabajador sin Qt/NumPy."""

from threading import Event, get_ident
from time import monotonic, sleep

import pytest

from anotasig.adapters.inbound.qt import render_cache as cache
from anotasig.adapters.inbound.qt.render_cache import (
    RenderKey,
    RenderWorker,
    select_indices,
)


def _key(samples, columns=11, generation=1, first=0, last=None):
    return RenderKey(id(samples), first, len(samples) - 1 if last is None else last, columns, generation)


def _wait(predicate):
    deadline = monotonic() + 2
    while not predicate():
        assert monotonic() < deadline, "trabajador no terminó"
        sleep(.001)


@pytest.mark.parametrize("samples", [(7.,), (7., 7., 7.), (2., -2., 0., 1.)])
def test_exact_original_indices_when_resolution_is_sufficient(samples):
    assert select_indices(samples, _key(samples, 50), Event()) == tuple(range(len(samples)))


@pytest.mark.parametrize("columns", [2, 3, 11, 33, 101])
def test_narrow_spikes_extremes_borders_and_chronology_in_each_column(columns):
    samples = tuple(-1.7e308 if i == 171 else 1.7e308 if i == 172 else float(i % 7) for i in range(1001))
    selected = select_indices(samples, _key(samples, columns), Event())
    assert selected == tuple(sorted(set(selected)))
    assert selected[0] == 0 and selected[-1] == 1000
    assert 171 in selected and 172 in selected
    assert len(selected) <= 4 * columns
    for column in range(columns):
        members = [i for i in range(len(samples)) if i * (columns - 1) // (len(samples) - 1) == column]
        if members:
            assert members[0] in selected and members[-1] in selected
            assert min(members, key=samples.__getitem__) in selected
            assert max(members, key=samples.__getitem__) in selected


def test_nonzero_range_and_tied_extremes_keep_first_and_last_without_slice():
    class NoSlice(tuple):
        def __getitem__(self, key):
            assert not isinstance(key, slice)
            return super().__getitem__(key)

    samples = NoSlice((100.,) * 5 + (7.,) * 100 + (-100.,) * 5)
    selected = select_indices(samples, _key(samples, 5, first=5, last=104), Event())
    assert selected == (5, 29, 30, 54, 55, 79, 80, 103, 104)
    assert all(samples[i] == 7. for i in selected)


def test_cooperative_cancel_is_checked_within_one_chunk():
    cancel = Event()
    comparisons = 0

    class Watched(float):
        def __lt__(self, other):
            nonlocal comparisons
            comparisons += 1
            cancel.set()
            return super().__lt__(other)

    samples = (Watched(0.),) * 10000
    assert select_indices(samples, _key(samples, 2), cancel) is None
    assert 0 < comparisons <= 2048
    assert select_indices(samples, _key(samples), cancel) is None


def test_worker_coalesces_replacements_discards_even_uncooperative_stale_result(monkeypatch):
    worker = RenderWorker()
    entered, release = Event(), Event()
    samples = (1.,) * 10000
    gui_thread = get_ident()
    threads = []

    def gated(values, key, cancel):
        assert values is samples
        threads.append(get_ident())
        if key.generation == 1:
            entered.set()
            assert release.wait(2)
        # Simular finalización simultánea a cancelación: el servicio aún descarta.
        return (0, len(values) - 1)

    monkeypatch.setattr(cache, "select_indices", gated)
    try:
        worker.request(1, _key(samples), samples, 1)
        assert entered.wait(2)
        for generation in range(2, 102):
            worker.request(1, _key(samples, generation=generation), samples, 0)
            assert worker.pending_count == 1
        release.set()
        _wait(lambda: not worker.is_running)
        result = worker.take(1)
        assert result.key.generation == 101
        assert worker.result_count == worker.pending_count == 0
        assert threads and all(thread != gui_thread for thread in threads)
    finally:
        release.set()
        worker.cancel_all()
        _wait(lambda: not worker.is_running)


def test_pending_visible_row_has_priority_and_close_clears_all_references(monkeypatch):
    worker = RenderWorker()
    entered, release = Event(), Event()
    samples = (0.,) * 10000
    order = []

    def gated(values, key, cancel):
        order.append(key.channel_id)
        if key.channel_id == 1:
            entered.set()
            assert release.wait(2)
        return (0, len(values) - 1)

    monkeypatch.setattr(cache, "select_indices", gated)
    try:
        worker.request(1, RenderKey(1, 0, 9999, 10, 1), samples, 1)
        assert entered.wait(2)
        for owner in range(2, 21):
            worker.request(owner, RenderKey(owner, 0, 9999, 10, 1), samples, 1)
        worker.prioritize(20, 0)
        assert worker.pending_count == 19
        release.set()
        _wait(lambda: not worker.is_running)
        assert order[:2] == [1, 20]
        assert worker.result_count == 20
        worker.cancel_all()
        assert worker.result_count == worker.pending_count == 0
        assert not worker._latest and worker._active is None
        # El mismo servicio puede volver a usarse después de ocultar la vista.
        worker.request(1, _key(samples), samples, 0)
        _wait(lambda: not worker.is_running)
        assert worker.take(1) is not None
    finally:
        release.set()
        worker.cancel_all()
        _wait(lambda: not worker.is_running)


def test_cancel_active_and_pending_ends_thread_without_join(monkeypatch):
    worker = RenderWorker()
    entered = Event()
    samples = (0.,) * 10000

    def cancellable(values, key, cancel):
        entered.set()
        assert cancel.wait(2)
        return None

    monkeypatch.setattr(cache, "select_indices", cancellable)
    worker.request(1, _key(samples), samples, 0)
    assert entered.wait(2)
    worker.request(2, _key(samples), samples, 1)
    worker.cancel_all()
    _wait(lambda: not worker.is_running)
    assert worker.pending_count == worker.result_count == 0
    assert worker._active is None and not worker._latest
