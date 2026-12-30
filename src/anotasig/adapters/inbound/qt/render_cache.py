"""Caché visual interna: índices originales, sin widgets ni copias de muestras."""

from dataclasses import dataclass
from threading import Condition, Event, Thread
from time import perf_counter, sleep


@dataclass(frozen=True, slots=True)
class RenderKey:
    channel_id: int
    first: int
    last: int
    columns: int
    generation: int


@dataclass(frozen=True, slots=True)
class RenderResult:
    key: RenderKey
    indices: tuple[int, ...]
    elapsed_s: float


def select_indices(
    samples: tuple[float, ...], key: RenderKey, cancel: Event
) -> tuple[int, ...] | None:
    """Primero/min/max/último por columna, siempre en orden de índice.

    Asignación exacta: floor((i-first)*(B-1)/(M-1)); el extremo final
    ocupa la última columna. Los empates conservan la primera aparición.
    No rebanar la tupla: memoria O(B), cancelación cada <=2048 muestras.
    """
    first, last, columns = key.first, key.last, key.columns
    count = last - first + 1
    if cancel.is_set():
        return None
    if count <= columns:
        return tuple(range(first, last + 1))
    selected: list[int] = []
    scale = columns - 1
    for column in range(columns):
        left = first + (column * (count - 1) + scale - 1) // scale
        right = min(last + 1, first + ((column + 1) * (count - 1) + scale - 1) // scale)
        if cancel.is_set():
            return None
        if left >= right:
            continue
        low = high = left
        for chunk in range(left + 1, right, 2048):
            if cancel.is_set():
                return None
            for index in range(chunk, min(right, chunk + 2048)):
                if samples[index] < samples[low]:
                    low = index
                if samples[index] > samples[high]:
                    high = index
            # Un solo trabajador y cesión explícita: no competir con la GUI.
            sleep(0)
        selected.extend(sorted({left, low, high, right - 1}))
    return tuple(selected)


@dataclass(slots=True)
class _Job:
    owner: int
    key: RenderKey
    samples: tuple[float, ...]
    cancel: Event
    priority: int


class RenderWorker:
    """Un trabajador transitorio y buzones acotados por las <=20 filas.

    No conserva callbacks, QObject ni QWidget. El hilo termina al vaciar
    pendientes; cancel_all no espera y permite reutilizar el servicio al
    mostrar una vista cerrada. Destrucción/cierre GUI sólo señalan Event.
    """

    def __init__(self) -> None:
        self._condition = Condition()
        self._pending: dict[int, _Job] = {}
        self._results: dict[int, RenderResult] = {}
        self._latest: dict[int, RenderKey] = {}
        self._active: _Job | None = None
        self._thread: Thread | None = None

    def request(
        self, owner: int, key: RenderKey, samples: tuple[float, ...], priority: int
    ) -> None:
        with self._condition:
            active = self._active
            if self._latest.get(owner) == key:
                if owner in self._pending:
                    self._pending[owner].priority = priority
                    return
                if active is not None and active.owner == owner and not active.cancel.is_set():
                    return
                if owner in self._results:
                    return
            self._cancel(owner)
            self._latest[owner] = key
            self._pending[owner] = _Job(owner, key, samples, Event(), priority)
            if self._thread is None:
                self._thread = Thread(target=self._run, name="anotasig-render", daemon=True)
                self._thread.start()

    def prioritize(self, owner: int, priority: int) -> None:
        with self._condition:
            if owner in self._pending:
                self._pending[owner].priority = priority

    def _cancel(self, owner: int) -> None:
        if self._active is not None and self._active.owner == owner:
            self._active.cancel.set()
        self._pending.pop(owner, None)
        self._results.pop(owner, None)
        self._latest.pop(owner, None)

    def cancel(self, owner: int) -> None:
        with self._condition:
            self._cancel(owner)

    def cancel_all(self) -> None:
        with self._condition:
            if self._active is not None:
                self._active.cancel.set()
            self._pending.clear()
            self._results.clear()
            self._latest.clear()

    def take(self, owner: int) -> RenderResult | None:
        with self._condition:
            return self._results.pop(owner, None)

    @property
    def is_running(self) -> bool:
        with self._condition:
            return self._thread is not None

    @property
    def pending_count(self) -> int:
        with self._condition:
            return len(self._pending)

    @property
    def result_count(self) -> int:
        with self._condition:
            return len(self._results)

    def _run(self) -> None:
        try:
            while True:
                with self._condition:
                    if not self._pending:
                        self._thread = None
                        return
                    owner = min(self._pending, key=lambda owner: self._pending[owner].priority)
                    job = self._pending.pop(owner)
                    self._active = job
                started = perf_counter()
                indices = select_indices(job.samples, job.key, job.cancel)
                with self._condition:
                    self._active = None
                    if indices is not None and self._latest.get(owner) == job.key:
                        self._results[owner] = RenderResult(job.key, indices, perf_counter() - started)
        except BaseException:
            # No acceso a Qt, incluso si la vista desapareció durante el trabajo.
            with self._condition:
                self._active = None
                self._thread = None
            raise
