"""Puerto de entrada para anotaciones, independiente de GUI y adaptadores."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Protocol, TypeAlias

from anotasig.domain import (
    AnnotationErrorCode,
    AnnotationState,
    CommandRejected,
    MarkerKind,
    Study,
)

from .annotation_storage import AnnotationDocument, AnnotationStorageError
from .marker_definition_templates import (
    MarkerDefinitionTemplateSaveResult,
    MarkerDefinitionTemplateStorageError,
)


class ActiveAnnotationErrorKind(Enum):
    """Motivos estables por los que un candidato no llega a activarse."""

    SIGNAL_UNAVAILABLE = "signal_unavailable"
    SIGNAL_IDENTITY_MISMATCH = "signal_identity_mismatch"
    DOCUMENT_IDENTITY_MISMATCH = "document_identity_mismatch"
    STUDY_DIMENSIONS_MISMATCH = "study_dimensions_mismatch"
    STORAGE = "storage"


@dataclass(frozen=True, slots=True)
class ActiveAnnotationError:
    kind: ActiveAnnotationErrorKind
    path: str
    operation: str
    message: str
    storage_error: AnnotationStorageError | None = None


class ActiveAnnotationWarningKind(Enum):
    SAMPLING_RATE_CORRECTED = "sampling_rate_corrected"


@dataclass(frozen=True, slots=True)
class ActiveAnnotationWarning:
    kind: ActiveAnnotationWarningKind
    previous_sampling_rate: int | float
    sampling_rate: int | float
    message: str


@dataclass(frozen=True, slots=True)
class ActiveAnnotations:
    """Ruta y documento confirmados como una instantánea de aplicación."""

    path: str
    document: AnnotationDocument
    warnings: tuple[ActiveAnnotationWarning, ...] = ()

    @property
    def state(self) -> AnnotationState:
        return self.document.state


@dataclass(frozen=True, slots=True)
class ActiveAnnotationFailure:
    """Fallo que conserva por identidad el activo confirmado anterior."""

    error: ActiveAnnotationError
    active: ActiveAnnotations | None


ActivationResult: TypeAlias = ActiveAnnotations | ActiveAnnotationFailure


@dataclass(frozen=True, slots=True)
class CreateFiducialRequest:
    """Solicita un fiducial semántico; la aplicación genera su identidad."""

    type_id: str
    channel_index: int
    sample_index: int


@dataclass(frozen=True, slots=True)
class MoveFiducialRequest:
    """Solicita mover un fiducial identificado a un índice de muestra."""

    annotation_id: str
    sample_index: int


@dataclass(frozen=True, slots=True)
class DeleteFiducialRequest:
    """Solicita eliminar exclusivamente un fiducial identificado."""

    annotation_id: str


@dataclass(frozen=True, slots=True)
class CreateIntervalRequest:
    """Solicita un intervalo semántico; la aplicación genera su identidad."""

    type_id: str
    channel_index: int
    start_index: int
    end_exclusive: int


@dataclass(frozen=True, slots=True)
class DeleteIntervalRequest:
    """Solicita eliminar exclusivamente un intervalo confirmado."""

    annotation_id: str


@dataclass(frozen=True, slots=True)
class UpdateIntervalRequest:
    """Solicita actualizar límites sin cambiar identidad, tipo ni canal."""

    annotation_id: str
    start_index: int
    end_exclusive: int


@dataclass(frozen=True, slots=True)
class ApplyIntervalToAllRequest:
    """Solicita copias independientes del intervalo confirmado identificado."""

    annotation_id: str


@dataclass(frozen=True, slots=True)
class ApplyPointEventToAllRequest:
    """Solicita copias independientes del evento puntual identificado."""

    annotation_id: str


@dataclass(frozen=True, slots=True)
class AnnotationTransactionFailure:
    """Fallo de guardado que conserva el activo confirmado por identidad."""

    error: AnnotationStorageError
    active: ActiveAnnotations


AnnotationTransactionResult: TypeAlias = (
    ActiveAnnotations | CommandRejected | AnnotationTransactionFailure
)


@dataclass(frozen=True, slots=True)
class UpdateVisibleChannelsRequest:
    """Solicita persistir un subconjunto no vacío de índices canónicos."""

    visible_channel_indices: tuple[int, ...]

    def __post_init__(self) -> None:
        values = self.visible_channel_indices
        if not isinstance(values, tuple):
            raise TypeError("visible_channel_indices debe ser una tupla.")
        if not values:
            raise ValueError("Debe permanecer al menos un canal visible.")
        previous = -1
        for channel_index in values:
            if isinstance(channel_index, bool) or not isinstance(channel_index, int):
                raise TypeError(
                    "visible_channel_indices debe contener enteros sin booleanos."
                )
            if channel_index <= previous:
                raise ValueError(
                    "visible_channel_indices debe contener índices únicos y ordenados."
                )
            previous = channel_index


VisibleChannelsTransactionResult: TypeAlias = (
    ActiveAnnotations | AnnotationTransactionFailure
)


@dataclass(frozen=True, slots=True)
class UpdateMarkerDefinition:
    """Solicita nuevos datos para una definición seleccionada por ``type_id``."""

    type_id: str
    label: str
    numeric_value: int | float


@dataclass(frozen=True, slots=True)
class CreateMarkerDefinition:
    """Solicita una definición nueva cuya identidad genera la aplicación."""

    kind: MarkerKind
    label: str
    numeric_value: int | float


@dataclass(frozen=True, slots=True)
class MarkerDefinitionUpdateRejected:
    """Rechazo de dominio que conserva por identidad el estado previo."""

    code: AnnotationErrorCode
    message: str
    state: AnnotationState


@dataclass(frozen=True, slots=True)
class MarkerDefinitionCreateRejected:
    """Rechazo de alta que conserva por identidad el estado previo."""

    code: AnnotationErrorCode
    message: str
    state: AnnotationState


@dataclass(frozen=True, slots=True)
class MarkerDefinitionTransactionFailure:
    """Fallo de guardado que conserva el activo confirmado por identidad."""

    error: AnnotationStorageError
    active: ActiveAnnotations


MarkerDefinitionUpdateResult: TypeAlias = (
    AnnotationState | MarkerDefinitionUpdateRejected
)
MarkerDefinitionTransactionResult: TypeAlias = (
    ActiveAnnotations
    | MarkerDefinitionUpdateRejected
    | MarkerDefinitionTransactionFailure
)
MarkerDefinitionCreateResult: TypeAlias = (
    AnnotationState | MarkerDefinitionCreateRejected
)
MarkerDefinitionCreateTransactionResult: TypeAlias = (
    ActiveAnnotations
    | MarkerDefinitionCreateRejected
    | MarkerDefinitionTransactionFailure
)


class MarkerDefinitionTemplateImportErrorKind(Enum):
    """Rechazos estables de la importación sin fusión."""

    TARGET_DOCUMENT_EXISTS = "target_document_exists"
    SIGNAL_UNAVAILABLE = "signal_unavailable"
    SIGNAL_IDENTITY_MISMATCH = "signal_identity_mismatch"
    TEMPLATE_STORAGE = "template_storage"
    ANNOTATION_STORAGE = "annotation_storage"


@dataclass(frozen=True, slots=True)
class MarkerDefinitionTemplateImportError:
    kind: MarkerDefinitionTemplateImportErrorKind
    target_path: str
    template_path: str
    operation: str
    message: str
    template_error: MarkerDefinitionTemplateStorageError | None = None
    storage_error: AnnotationStorageError | None = None


@dataclass(frozen=True, slots=True)
class MarkerDefinitionTemplateImportFailure:
    """Fallo que conserva el activo confirmado y nunca fusiona catálogos."""

    error: MarkerDefinitionTemplateImportError
    active: ActiveAnnotations | None


MarkerDefinitionTemplateImportResult: TypeAlias = (
    ActiveAnnotations | MarkerDefinitionTemplateImportFailure
)


class AnnotationApplication(Protocol):
    """Casos de uso de anotación que puede invocar cualquier adaptador de entrada."""

    @property
    def active(self) -> ActiveAnnotations | None:
        """Devuelve el último activo confirmado, nunca un candidato preparado."""
        ...

    def prepare_activation(self, study: Study[object]) -> ActivationResult:
        """Valida/carga un candidato sin publicarlo como activo confirmado."""
        ...

    def prepare_alternative_activation(
        self, study: Study[object], candidate_path: str
    ) -> ActivationResult:
        """Valida un YAML alternativo existente sin publicarlo como activo."""
        ...

    def confirm_activation(self, candidate: ActiveAnnotations) -> ActiveAnnotations:
        """Confirma exactamente el último candidato preparado por el servicio."""
        ...

    def update_marker_definition(
        self, command: UpdateMarkerDefinition
    ) -> MarkerDefinitionTransactionResult:
        """Valida, persiste y sólo entonces publica una actualización."""
        ...

    def create_marker_definition(
        self, command: CreateMarkerDefinition
    ) -> MarkerDefinitionCreateTransactionResult:
        """Valida, persiste y sólo entonces publica una definición nueva."""
        ...

    def update_visible_channels(
        self, request: UpdateVisibleChannelsRequest
    ) -> VisibleChannelsTransactionResult:
        """Persiste y sólo entonces publica los índices de filas visibles."""
        ...

    def create_fiducial(
        self, request: CreateFiducialRequest
    ) -> AnnotationTransactionResult:
        """Genera identidad, persiste y publica un fiducial semántico."""
        ...

    def move_fiducial(
        self, request: MoveFiducialRequest
    ) -> AnnotationTransactionResult:
        """Persiste y publica el movimiento de un fiducial existente."""
        ...

    def delete_fiducial(
        self, request: DeleteFiducialRequest
    ) -> AnnotationTransactionResult:
        """Persiste y publica el borrado de un fiducial existente."""
        ...

    def create_interval(
        self, request: CreateIntervalRequest
    ) -> AnnotationTransactionResult:
        """Genera identidad, persiste y publica un intervalo semántico."""
        ...

    def delete_interval(
        self, request: DeleteIntervalRequest
    ) -> AnnotationTransactionResult:
        """Persiste y publica el borrado de un intervalo confirmado."""
        ...

    def update_interval(
        self, request: UpdateIntervalRequest
    ) -> AnnotationTransactionResult:
        """Persiste nuevos límites de un intervalo existente."""
        ...

    def apply_interval_to_all(
        self, request: ApplyIntervalToAllRequest
    ) -> AnnotationTransactionResult:
        """Copia a los otros canales y persiste la operación completa una vez."""
        ...

    def apply_point_event_to_all(
        self, request: ApplyPointEventToAllRequest
    ) -> AnnotationTransactionResult:
        """Copia un evento puntual a los otros canales y persiste una vez."""
        ...

    def prepare_activation_from_template(
        self, study: Study[object], template_path: str
    ) -> MarkerDefinitionTemplateImportResult:
        """Crea exclusivamente un YAML nuevo y prepara su activación."""
        ...

    def export_marker_definition_template(
        self, path: str
    ) -> MarkerDefinitionTemplateSaveResult:
        """Exporta sólo las definiciones del activo confirmado."""
        ...
