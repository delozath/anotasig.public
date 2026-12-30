"""Servicio de aplicación que coordina anotaciones detrás del puerto de entrada."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from uuid import UUID, uuid4

from anotasig.application.active_annotations import activate_annotations
from anotasig.application.annotation_transactions import apply_annotation_transaction
from anotasig.domain import (
    ApplyIntervalToAll,
    ApplyPointEventToAll,
    AnnotationErrorCode,
    CommandRejected,
    CreateFiducial,
    CreateInterval,
    DeleteAnnotation,
    FiducialAnnotation,
    IntervalAnnotation,
    MarkerKind,
    UpdateInterval,
    MoveFiducial,
    Study,
)
from anotasig.application.marker_definition_transactions import (
    apply_marker_definition_create_transaction,
    apply_marker_definition_transaction,
)
from anotasig.application.marker_definition_templates import (
    export_marker_definition_template,
    prepare_marker_definition_template_import,
)
from anotasig.ports.annotation_application import (
    ApplyIntervalToAllRequest,
    ApplyPointEventToAllRequest,
    ActivationResult,
    ActiveAnnotations,
    AnnotationTransactionFailure,
    AnnotationTransactionResult,
    CreateFiducialRequest,
    CreateIntervalRequest,
    CreateMarkerDefinition,
    DeleteIntervalRequest,
    DeleteFiducialRequest,
    MarkerDefinitionCreateTransactionResult,
    MarkerDefinitionTransactionResult,
    MarkerDefinitionTemplateImportResult,
    MoveFiducialRequest,
    UpdateIntervalRequest,
    UpdateMarkerDefinition,
    UpdateVisibleChannelsRequest,
    VisibleChannelsTransactionResult,
)
from anotasig.ports.annotation_storage import AnnotationStorage, AnnotationStorageError
from anotasig.ports.marker_definition_templates import (
    MarkerDefinitionTemplateSaveResult,
    MarkerDefinitionTemplateStorage,
)


class AnnotationApplicationService:
    """Posee almacenamiento/activo y ejecuta los casos de uso de anotación."""

    def __init__(
        self,
        storage: AnnotationStorage,
        template_storage: MarkerDefinitionTemplateStorage | None = None,
        *,
        annotation_id_factory: Callable[[], UUID] = uuid4,
    ) -> None:
        save = getattr(storage, "save", None)
        load = getattr(storage, "load", None)
        if not callable(save) or not callable(load):
            raise TypeError("storage debe proporcionar load y save invocables.")
        self._storage = storage
        self._template_storage = template_storage
        if not callable(annotation_id_factory):
            raise TypeError("annotation_id_factory debe ser invocable.")
        self._annotation_id_factory = annotation_id_factory
        self._active: ActiveAnnotations | None = None
        self._prepared: ActiveAnnotations | None = None

    @property
    def active(self) -> ActiveAnnotations | None:
        return self._active

    def prepare_activation(self, study: Study[object]) -> ActivationResult:
        result = activate_annotations(
            study,
            self._storage,
            current=self._active,
        )
        self._prepared = result if isinstance(result, ActiveAnnotations) else None
        return result

    def prepare_alternative_activation(
        self, study: Study[object], candidate_path: str
    ) -> ActivationResult:
        """Preparar un YAML existente y conservar el activo ante cualquier fallo."""

        result = activate_annotations(
            study,
            self._storage,
            candidate_path=candidate_path,
            current=self._active,
        )
        self._prepared = result if isinstance(result, ActiveAnnotations) else None
        return result

    def confirm_activation(self, candidate: ActiveAnnotations) -> ActiveAnnotations:
        if not isinstance(candidate, ActiveAnnotations):
            raise TypeError("candidate debe ser ActiveAnnotations.")
        if candidate is not self._prepared:
            raise ValueError("Sólo puede confirmarse el último candidato preparado.")
        self._active = candidate
        self._prepared = None
        return candidate

    def update_marker_definition(
        self, command: UpdateMarkerDefinition
    ) -> MarkerDefinitionTransactionResult:
        active = self._require_active()
        result = apply_marker_definition_transaction(active, self._storage, command)
        if isinstance(result, ActiveAnnotations):
            self._active = result
        return result

    def create_marker_definition(
        self, command: CreateMarkerDefinition
    ) -> MarkerDefinitionCreateTransactionResult:
        active = self._require_active()
        result = apply_marker_definition_create_transaction(
            active,
            self._storage,
            command,
        )
        if isinstance(result, ActiveAnnotations):
            self._active = result
        return result

    def update_visible_channels(
        self, request: UpdateVisibleChannelsRequest
    ) -> VisibleChannelsTransactionResult:
        if not isinstance(request, UpdateVisibleChannelsRequest):
            raise TypeError("request debe ser UpdateVisibleChannelsRequest.")
        active = self._require_active()
        candidate_document = replace(
            active.document,
            visible_channel_indices=request.visible_channel_indices,
        )
        save_result = self._storage.save(active.path, candidate_document)
        if save_result is None:
            updated = ActiveAnnotations(
                active.path,
                candidate_document,
                active.warnings,
            )
            self._active = updated
            return updated
        if isinstance(save_result, AnnotationStorageError):
            return AnnotationTransactionFailure(save_result, active)
        raise TypeError("AnnotationStorage.save devolvió un tipo no admitido.")

    def create_fiducial(
        self, request: CreateFiducialRequest
    ) -> AnnotationTransactionResult:
        if not isinstance(request, CreateFiducialRequest):
            raise TypeError("request debe ser CreateFiducialRequest.")
        active = self._require_active()
        command = CreateFiducial(
            annotation_id=self._new_annotation_id(active),
            type_id=request.type_id,
            channel_index=request.channel_index,
            sample_index=request.sample_index,
        )
        result = apply_annotation_transaction(active, self._storage, command)
        if isinstance(result, ActiveAnnotations):
            self._active = result
        return result

    def move_fiducial(
        self, request: MoveFiducialRequest
    ) -> AnnotationTransactionResult:
        """Mover un fiducial existente sin alterar su identidad ni su canal."""

        if not isinstance(request, MoveFiducialRequest):
            raise TypeError("request debe ser MoveFiducialRequest.")
        active = self._require_active()
        result = apply_annotation_transaction(
            active,
            self._storage,
            MoveFiducial(
                annotation_id=request.annotation_id,
                sample_index=request.sample_index,
            ),
        )
        if isinstance(result, ActiveAnnotations):
            self._active = result
        return result

    def delete_fiducial(
        self, request: DeleteFiducialRequest
    ) -> AnnotationTransactionResult:
        """Eliminar sólo un fiducial; intervalos siguen fuera del alcance G06."""

        if not isinstance(request, DeleteFiducialRequest):
            raise TypeError("request debe ser DeleteFiducialRequest.")
        active = self._require_active()
        target = next(
            (
                annotation
                for annotation in active.state.annotations
                if annotation.annotation_id == request.annotation_id
            ),
            None,
        )
        if target is not None and not isinstance(target, FiducialAnnotation):
            return CommandRejected(
                code=AnnotationErrorCode.ANNOTATION_KIND_MISMATCH,
                message="Eliminar con G06 requiere que el objetivo sea fiducial.",
                state=active.state,
            )
        result = apply_annotation_transaction(
            active,
            self._storage,
            DeleteAnnotation(annotation_id=request.annotation_id),
        )
        if isinstance(result, ActiveAnnotations):
            self._active = result
        return result

    def create_interval(
        self, request: CreateIntervalRequest
    ) -> AnnotationTransactionResult:
        """Crear y persistir un intervalo; el traslape es válido."""

        if not isinstance(request, CreateIntervalRequest):
            raise TypeError("request debe ser CreateIntervalRequest.")
        active = self._require_active()
        result = apply_annotation_transaction(
            active,
            self._storage,
            CreateInterval(
                annotation_id=self._new_annotation_id(active),
                type_id=request.type_id,
                channel_index=request.channel_index,
                start_index=request.start_index,
                end_exclusive=request.end_exclusive,
            ),
        )
        if isinstance(result, ActiveAnnotations):
            self._active = result
        return result

    def delete_interval(
        self, request: DeleteIntervalRequest
    ) -> AnnotationTransactionResult:
        """Eliminar sólo un intervalo confirmado y publicar tras persistir."""

        if not isinstance(request, DeleteIntervalRequest):
            raise TypeError("request debe ser DeleteIntervalRequest.")
        active = self._require_active()
        target = next(
            (
                annotation
                for annotation in active.state.annotations
                if annotation.annotation_id == request.annotation_id
            ),
            None,
        )
        if target is not None and not isinstance(target, IntervalAnnotation):
            return CommandRejected(
                code=AnnotationErrorCode.ANNOTATION_KIND_MISMATCH,
                message="Eliminar con G07a-R8 requiere un intervalo confirmado.",
                state=active.state,
            )
        result = apply_annotation_transaction(
            active,
            self._storage,
            DeleteAnnotation(annotation_id=request.annotation_id),
        )
        if isinstance(result, ActiveAnnotations):
            self._active = result
        return result

    def update_interval(
        self, request: UpdateIntervalRequest
    ) -> AnnotationTransactionResult:
        """Actualizar límites sin alterar identidad, tipo ni canal."""

        if not isinstance(request, UpdateIntervalRequest):
            raise TypeError("request debe ser UpdateIntervalRequest.")
        active = self._require_active()
        result = apply_annotation_transaction(
            active,
            self._storage,
            UpdateInterval(
                annotation_id=request.annotation_id,
                start_index=request.start_index,
                end_exclusive=request.end_exclusive,
            ),
        )
        if isinstance(result, ActiveAnnotations):
            self._active = result
        return result

    def apply_interval_to_all(
        self, request: ApplyIntervalToAllRequest
    ) -> AnnotationTransactionResult:
        """Generar identidades y guardar todas las copias como una operación."""

        if not isinstance(request, ApplyIntervalToAllRequest):
            raise TypeError("request debe ser ApplyIntervalToAllRequest.")
        active = self._require_active()
        source = next(
            (value for value in active.state.annotations
             if value.annotation_id == request.annotation_id),
            None,
        )
        copy_ids: list[str] = []
        if isinstance(source, IntervalAnnotation):
            for _channel in range(active.state.channel_count - 1):
                copy_ids.append(self._new_annotation_id(active, reserved=set(copy_ids)))
        result = apply_annotation_transaction(
            active,
            self._storage,
            ApplyIntervalToAll(request.annotation_id, tuple(copy_ids)),
        )
        if isinstance(result, ActiveAnnotations):
            self._active = result
        return result

    def apply_point_event_to_all(
        self, request: ApplyPointEventToAllRequest
    ) -> AnnotationTransactionResult:
        """Generar identidades y guardar todas las copias puntuales una vez."""

        if not isinstance(request, ApplyPointEventToAllRequest):
            raise TypeError("request debe ser ApplyPointEventToAllRequest.")
        active = self._require_active()
        source = next(
            (value for value in active.state.annotations
             if value.annotation_id == request.annotation_id),
            None,
        )
        definition = next(
            (
                value
                for value in active.state.definitions
                if isinstance(source, FiducialAnnotation)
                and value.type_id == source.type_id
            ),
            None,
        )
        copy_ids: list[str] = []
        if (
            isinstance(source, FiducialAnnotation)
            and definition is not None
            and definition.kind is MarkerKind.POINT_EVENT
        ):
            for _channel in range(active.state.channel_count - 1):
                copy_ids.append(
                    self._new_annotation_id(active, reserved=set(copy_ids))
                )
        result = apply_annotation_transaction(
            active,
            self._storage,
            ApplyPointEventToAll(request.annotation_id, tuple(copy_ids)),
        )
        if isinstance(result, ActiveAnnotations):
            self._active = result
        return result

    def prepare_activation_from_template(
        self, study: Study[object], template_path: str
    ) -> MarkerDefinitionTemplateImportResult:
        result = prepare_marker_definition_template_import(
            study,
            self._storage,
            self._require_template_storage(),
            template_path,
            current=self._active,
        )
        self._prepared = result if isinstance(result, ActiveAnnotations) else None
        return result

    def export_marker_definition_template(
        self, path: str
    ) -> MarkerDefinitionTemplateSaveResult:
        return export_marker_definition_template(
            self._require_active(),
            self._require_template_storage(),
            path,
        )

    def _require_active(self) -> ActiveAnnotations:
        if self._active is None:
            raise RuntimeError("No hay un YAML activo confirmado.")
        return self._active

    def _new_annotation_id(
        self, active: ActiveAnnotations, *, reserved: set[str] | None = None
    ) -> str:
        existing = {
            annotation.annotation_id for annotation in active.state.annotations
        }
        if reserved is not None:
            existing.update(reserved)
        for _attempt in range(100):
            generated = self._annotation_id_factory()
            if not isinstance(generated, UUID):
                raise TypeError("annotation_id_factory debe devolver UUID.")
            annotation_id = str(generated)
            if annotation_id not in existing:
                return annotation_id
        raise RuntimeError("No fue posible generar un annotation_id único.")

    def _require_template_storage(self) -> MarkerDefinitionTemplateStorage:
        storage = self._template_storage
        if storage is None:
            raise RuntimeError("El almacenamiento de plantillas no está configurado.")
        if not callable(getattr(storage, "load", None)) or not callable(
            getattr(storage, "save", None)
        ):
            raise TypeError("template_storage debe proporcionar load y save invocables.")
        return storage
