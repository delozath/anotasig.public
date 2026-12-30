"""Decodificación ACQ desde una instantánea binaria y metadatos internos."""

from __future__ import annotations

from hashlib import sha256
from io import BytesIO
import struct
import zlib

import bioread

from anotasig.domain import Channel, Study
from anotasig.ports import DecodeError, DecodeErrorKind, MetadataInputPort


_BIOREAD_FORMAT_ERRORS = (
    EOFError,
    IndexError,
    OSError,
    UnicodeDecodeError,
    ValueError,
    struct.error,
    zlib.error,
)


class AcqDecoder:
    """Adapta un archivo ACQ a ``Study`` sin consultar metadatos externos."""

    def decode(
        self,
        source_file: str,
        metadata_input_port: MetadataInputPort[object, object],
    ) -> Study[float] | DecodeError:
        """Decodifica los mismos bytes usados para calcular la identidad."""

        if not isinstance(source_file, str):
            raise TypeError("source_file debe ser una cadena.")

        try:
            with open(source_file, "rb") as source:
                source_bytes = source.read()
        except OSError:
            return DecodeError(
                kind=DecodeErrorKind.UNAVAILABLE,
                source_file=source_file,
                operation="read_acq_source",
                message="No se pudo leer la fuente ACQ.",
            )

        file_sha256 = sha256(source_bytes).hexdigest()
        try:
            datafile = bioread.read_file(BytesIO(source_bytes))
        except _BIOREAD_FORMAT_ERRORS:
            return self._invalid_data(source_file, "decode_acq")
        except AttributeError as error:
            # bioread 2025.5.2 deja Datafile en None al rechazar una cabecera
            # corta y después accede a is_compressed. Esta forma concreta se
            # observó con una fuente no ACQ; otros AttributeError se propagan.
            if error.name != "is_compressed" or error.obj is not None:
                raise
            return self._invalid_data(source_file, "decode_acq")

        revision = datafile.graph_header.file_revision
        if (
            isinstance(revision, bool)
            or not isinstance(revision, int)
            or revision <= 0
        ):
            return self._invalid_data(source_file, "validate_acq_metadata")

        domain_channels: list[Channel[float]] = []
        for decoded_channel in datafile.channels:
            samples = decoded_channel.data
            if samples is None or getattr(samples, "ndim", 1) != 1:
                return self._invalid_data(source_file, "validate_acq_study")
            try:
                domain_channels.append(
                    Channel(
                        samples=samples,
                        fs_hz=decoded_channel.samples_per_second,
                        name=(
                            decoded_channel.name
                            if isinstance(getattr(decoded_channel, "name", None), str)
                            else None
                        ),
                    )
                )
            except ValueError:
                return self._invalid_data(source_file, "validate_acq_study")

        try:
            return Study(
                source_file=source_file,
                source_format="ACQ",
                file_sha256=file_sha256,
                channels=domain_channels,
            )
        except ValueError:
            return self._invalid_data(source_file, "validate_acq_study")

    @staticmethod
    def _invalid_data(source_file: str, operation: str) -> DecodeError:
        return DecodeError(
            kind=DecodeErrorKind.INVALID_DATA,
            source_file=source_file,
            operation=operation,
            message="La fuente ACQ no contiene un estudio válido.",
        )
