"""Caso de uso de apertura con decodificadores inyectados, independiente de GUI."""

from collections.abc import Mapping
from pathlib import Path
from typing import Generic, TypeVar

from anotasig.domain import Study
from anotasig.ports import DecodeError, DecodeErrorKind, Decoder, MetadataInputPort


Sample = TypeVar("Sample")
Query = TypeVar("Query")
Metadata = TypeVar("Metadata")


class OpenStudy(Generic[Sample, Query, Metadata]):
    """Seleccionar por sufijo, sin cambiar la ruta ni interpretar metadatos."""

    def __init__(self, decoders: Mapping[str, Decoder[Sample, Query, Metadata]]) -> None:
        self._decoders = dict(decoders)

    def open(
        self,
        source_file: str,
        metadata_input_port: MetadataInputPort[Query, Metadata],
    ) -> Study[Sample] | DecodeError:
        """Entregar el mismo resultado del adaptador; excepciones inesperadas salen."""
        if not isinstance(source_file, str):
            raise TypeError("source_file debe ser una cadena.")
        suffix = Path(source_file).suffix.lower()
        decoder = self._decoders.get(suffix)
        if decoder is None:
            return DecodeError(
                DecodeErrorKind.UNAVAILABLE,
                source_file,
                "select_decoder",
                f"No hay un decodificador registrado para {suffix or '(sin extensión)' }.",
            )
        return decoder.decode(source_file, metadata_input_port)
