"""Canales originales y estudio con índices y tiempo comunes."""

from collections.abc import Iterable
from dataclasses import dataclass
from math import isfinite
from typing import Generic, TypeVar


Sample = TypeVar("Sample")


def _checked_index(index: int, length: int) -> int:
    if isinstance(index, bool) or not isinstance(index, int):
        raise TypeError("El índice debe ser un entero.")
    if not 0 <= index < length:
        raise IndexError("El índice está fuera del registro.")
    return index


@dataclass(frozen=True, slots=True, init=False)
class Channel(Generic[Sample]):
    """Secuencia original inmutable y frecuencia suministrada, sin E/S."""

    samples: tuple[Sample, ...]
    fs_hz: float
    name: str | None
    replaced_sample_indices: tuple[int, ...]

    def __init__(
        self,
        samples: Iterable[Sample],
        fs_hz: float,
        name: str | None = None,
        replaced_sample_indices: Iterable[int] = (),
    ) -> None:
        if isinstance(fs_hz, bool) or not isinstance(fs_hz, (int, float)):
            raise TypeError("fs_hz debe ser un número int o float.")
        if fs_hz <= 0 or (isinstance(fs_hz, float) and not isfinite(fs_hz)):
            raise ValueError("fs_hz debe ser positiva y finita.")
        if name is not None and not isinstance(name, str):
            raise TypeError("name debe ser una cadena o None.")
        sample_tuple = tuple(samples)
        replacement_tuple = tuple(replaced_sample_indices)
        if any(isinstance(index, bool) or not isinstance(index, int)
               for index in replacement_tuple):
            raise TypeError("Los índices sustituidos deben ser enteros sin booleanos.")
        if (
            replacement_tuple != tuple(sorted(set(replacement_tuple)))
            or any(not 0 <= index < len(sample_tuple) for index in replacement_tuple)
        ):
            raise ValueError(
                "Los índices sustituidos deben ser únicos, crecientes y estar dentro del canal."
            )
        normalized_name = name.strip() if name is not None else None
        object.__setattr__(self, "samples", sample_tuple)
        object.__setattr__(self, "fs_hz", fs_hz)
        object.__setattr__(self, "name", normalized_name or None)
        object.__setattr__(self, "replaced_sample_indices", replacement_tuple)

    @property
    def sample_count(self) -> int:
        return len(self.samples)

    def sample(self, sample_index: int) -> Sample:
        return self.samples[_checked_index(sample_index, self.sample_count)]


@dataclass(frozen=True, slots=True, init=False)
class Study(Generic[Sample]):
    """1–20 canales con N positivo y fs exacta compartidos, sin E/S."""

    source_file: str
    source_format: str
    file_sha256: str
    channels: tuple[Channel[Sample], ...]

    def __init__(
        self,
        *,
        source_file: str,
        source_format: str,
        file_sha256: str,
        channels: Iterable[Channel[Sample]],
    ) -> None:
        for name, value in (
            ("source_file", source_file),
            ("source_format", source_format),
            ("file_sha256", file_sha256),
        ):
            if not isinstance(value, str):
                raise TypeError(f"{name} debe ser una cadena.")
        channel_tuple = tuple(channels)
        if not 1 <= len(channel_tuple) <= 20:
            raise ValueError("Un estudio debe contener de 1 a 20 canales.")
        if any(not isinstance(channel, Channel) for channel in channel_tuple):
            raise TypeError("channels debe contener instancias de Channel.")
        first = channel_tuple[0]
        if first.sample_count == 0:
            raise ValueError("Un estudio debe contener muestras.")
        if any(channel.sample_count != first.sample_count for channel in channel_tuple):
            raise ValueError("Todos los canales deben compartir N.")
        if any(channel.fs_hz != first.fs_hz for channel in channel_tuple):
            raise ValueError("Todos los canales deben compartir fs_hz exacta.")
        object.__setattr__(self, "source_file", source_file)
        object.__setattr__(self, "source_format", source_format)
        object.__setattr__(self, "file_sha256", file_sha256)
        object.__setattr__(self, "channels", channel_tuple)

    @property
    def channel_count(self) -> int:
        return len(self.channels)

    @property
    def sample_count(self) -> int:
        return self.channels[0].sample_count

    @property
    def fs_hz(self) -> float:
        return self.channels[0].fs_hz

    def channel(self, channel_index: int) -> Channel[Sample]:
        return self.channels[_checked_index(channel_index, self.channel_count)]

    def sample(self, channel_index: int, sample_index: int) -> Sample:
        return self.channel(channel_index).sample(sample_index)

    def time(self, sample_index: int) -> float:
        return _checked_index(sample_index, self.sample_count) / self.fs_hz
