"""Contrato de decodificación y captura semántica; sin implementaciones ni E/S."""

from dataclasses import dataclass
from enum import Enum
from typing import Generic, Protocol, TypeVar

from anotasig.domain import Study


Sample = TypeVar("Sample")
Query = TypeVar("Query")
Metadata = TypeVar("Metadata")


class DecodeErrorKind(Enum):
    """Categorías de fallo previsto, independientes del formato de señales."""

    INVALID_DATA = "invalid_data"
    UNAVAILABLE = "unavailable"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class DecodeError:
    """Resultado de fallo; source_file conserva la ruta de entrada exacta."""

    kind: DecodeErrorKind
    source_file: str
    operation: str
    message: str


@dataclass(frozen=True, slots=True)
class MetadataRequest(Generic[Query]):
    """Solicitud semántica del adaptador; payload no es un esquema de archivo."""

    source_file: str
    operation: str
    payload: Query


@dataclass(frozen=True, slots=True)
class MetadataProvided(Generic[Metadata]):
    """Respuesta de éxito, incluso si el tipo del payload admite None."""

    payload: Metadata


class MetadataInputErrorKind(Enum):
    """La captura se canceló o no está disponible para esta solicitud."""

    CANCELLED = "cancelled"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class MetadataInputError:
    """Fallo de captura, asociado a la solicitud que devuelve este resultado."""

    kind: MetadataInputErrorKind
    message: str


class MetadataInputPort(Protocol[Query, Metadata]):
    """Captura sustituible de datos semánticos, sin widgets ni políticas de IO."""

    def request(
        self, request: MetadataRequest[Query]
    ) -> MetadataProvided[Metadata] | MetadataInputError:
        """Devuelve datos, cancelación o no disponibilidad para la solicitud."""
        ...


class Decoder(Protocol[Sample, Query, Metadata]):
    """Un adaptador entrega un Study válido o un fallo previsto como dato."""

    def decode(
        self,
        source_file: str,
        metadata_input_port: MetadataInputPort[Query, Metadata],
    ) -> Study[Sample] | DecodeError:
        """Conserva source_file y usa captura solo cuando el adaptador la necesita."""
        ...
