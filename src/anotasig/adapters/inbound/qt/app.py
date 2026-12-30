"""Composición Qt: abrir señales mediante S03 y mostrar el Study original."""

import argparse
import sys
from collections.abc import Sequence
from functools import partial

from PyQt6.QtCore import Qt, QTimer, pyqtSlot
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QDockWidget,
    QFormLayout,
    QFileDialog,
    QMessageBox,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from anotasig.adapters.acq_decoder import AcqDecoder
from anotasig.adapters.csv_decoder import CsvDecoder
from anotasig.adapters.csv_metadata import CsvDimensions, CsvSamplingRate, parse_hea
from anotasig.adapters.yaml_annotation_storage import YamlAnnotationStorage
from anotasig.adapters.yaml_marker_definition_templates import (
    YamlMarkerDefinitionTemplateStorage,
)
from anotasig.application.annotation_application import AnnotationApplicationService
from anotasig.application.opening import OpenStudy
from anotasig.domain import (
    CommandRejected,
    FiducialAnnotation,
    IntervalAnnotation,
    MarkerDefinition,
    MarkerKind,
    Study,
)
from anotasig.ports.annotation_application import (
    ApplyIntervalToAllRequest,
    ApplyPointEventToAllRequest,
    ActiveAnnotationFailure,
    ActiveAnnotations,
    AnnotationApplication,
    AnnotationTransactionFailure,
    CreateFiducialRequest,
    CreateIntervalRequest,
    CreateMarkerDefinition,
    DeleteIntervalRequest,
    DeleteFiducialRequest,
    MarkerDefinitionCreateRejected,
    MarkerDefinitionTransactionFailure,
    MarkerDefinitionTemplateImportFailure,
    MarkerDefinitionUpdateRejected,
    MoveFiducialRequest,
    UpdateIntervalRequest,
    UpdateMarkerDefinition,
    UpdateVisibleChannelsRequest,
)
from anotasig.ports.marker_definition_templates import (
    MarkerDefinitionTemplateStorageError,
)
from anotasig.ports import (
    DecodeError,
    DecodeErrorKind,
    MetadataInputError,
    MetadataInputErrorKind,
    MetadataInputPort,
    MetadataProvided,
    MetadataRequest,
)
from .marker_types import MarkerTypesDock
from .channel_visibility_dialog import ChannelVisibilityDialog
from .shell import StudyWindow, _SOURCE_FILE_FILTER, install_workspace
from .study_view import StudyView


def _point_marker_display_name(
    definitions: Sequence[MarkerDefinition], type_id: str
) -> str:
    definition = next(
        (value for value in definitions if value.type_id == type_id),
        None,
    )
    if definition is not None and definition.kind is MarkerKind.POINT_EVENT:
        return "Evento temporal puntual"
    return "Fiducial"


class SamplingRateDialog(QDialog):
    """Pedir fs sin valor inicial ni límites numéricos ajenos al contrato S04."""

    def __init__(
        self, request: MetadataRequest[CsvDimensions], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        if not isinstance(request.payload, CsvDimensions):
            raise TypeError("Se requieren dimensiones CSV observadas.")
        self.setObjectName("sampling_rate_dialog")
        self.setWindowTitle("Metadatos CSV — frecuencia de muestreo")
        self._request = request
        self.sampling_rate: CsvSamplingRate | None = None
        layout = QVBoxLayout(self)
        source = QLabel(request.source_file, self)
        source.setWordWrap(True)
        layout.addWidget(source)
        dimensions = request.payload
        layout.addWidget(QLabel(
            f"CSV sin HEA · {dimensions.channel_count} canales · "
            f"{dimensions.sample_count} muestras por canal", self
        ))
        layout.addWidget(QLabel(
            "Introduce la frecuencia real; se guardará en el archivo .hea asociado.", self
        ))
        form = QFormLayout()
        self._input = QLineEdit(self)
        self._input.setObjectName("sampling_rate_input")
        form.addRow("Frecuencia (Hz):", self._input)
        layout.addLayout(form)
        self._validation = QLabel(self)
        self._validation.setObjectName("metadata_validation")
        self._validation.setWordWrap(True)
        layout.addWidget(self._validation)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._input.setFocus()

    def accept(self) -> None:
        """Validar con S04; una entrada inválida sigue abierta y no confirma nada."""
        token = self._input.text().strip(" \t")
        if not token or any(character.isspace() for character in token):
            self._invalid()
            return
        dimensions = self._request.payload
        metadata = parse_hea(
            f"anotasig {dimensions.channel_count} {token} {dimensions.sample_count}\n",
            self._request.source_file,
            dimensions,
        )
        if isinstance(metadata, DecodeError):
            self._invalid()
            return
        self.sampling_rate = CsvSamplingRate(metadata.fs_hz)
        super().accept()

    def _invalid(self) -> None:
        self._validation.setText(
            "Introduce una frecuencia positiva y finita en Hz (decimal o exponente)."
        )
        self.adjustSize()
        self._input.setFocus()


class QtMetadataInputPort:
    """Adaptar la captura síncrona S03 al event loop modal de Qt."""

    def __init__(self, parent: QWidget | None = None) -> None:
        self._parent = parent

    def request(
        self, request: MetadataRequest[CsvDimensions]
    ) -> MetadataProvided[CsvSamplingRate] | MetadataInputError:
        dialog = SamplingRateDialog(request, self._parent)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return MetadataInputError(
                    MetadataInputErrorKind.CANCELLED, "Captura de frecuencia cancelada."
                )
            if dialog.sampling_rate is None:
                raise RuntimeError("El diálogo confirmó sin una frecuencia válida.")
            return MetadataProvided(dialog.sampling_rate)
        finally:
            dialog.deleteLater()


class StudyAppWindow(StudyWindow):
    """Conectar la selección existente al caso de uso y a StudyView sin alterarlos."""

    def __init__(
        self,
        opener: OpenStudy[float, CsvDimensions, CsvSamplingRate],
        metadata_input_port: MetadataInputPort[CsvDimensions, CsvSamplingRate] | None = None,
        annotation_application: AnnotationApplication | None = None,
    ) -> None:
        super().__init__()
        self._opener = opener
        self._metadata_input_port = (
            metadata_input_port if metadata_input_port is not None else QtMetadataInputPort(self)
        )
        self._annotation_application = annotation_application
        self._active_study: Study[float] | None = None
        file_menu = self.findChild(QMenu, "file_menu")
        if file_menu is None:
            raise RuntimeError("La ventana no contiene el menú Archivo esperado.")
        self._alternative_yaml_action = QAction(
            "Seleccionar YAML alternativo…", self
        )
        self._alternative_yaml_action.setObjectName(
            "select_alternative_yaml_action"
        )
        self._alternative_yaml_action.setStatusTip(
            "Sustituir catálogo y anotaciones por otro YAML del estudio"
        )
        self._alternative_yaml_action.setEnabled(False)
        self._alternative_yaml_action.triggered.connect(
            self._select_alternative_yaml
        )
        file_menu.addAction(self._alternative_yaml_action)
        self._visible_channels_action = QAction(
            "Seleccionar canales…", self
        )
        self._visible_channels_action.setObjectName(
            "select_visible_channels_action"
        )
        self._visible_channels_action.setStatusTip(
            "Elegir qué canales del estudio se muestran"
        )
        self._visible_channels_action.setEnabled(False)
        self._visible_channels_action.triggered.connect(
            self._select_visible_channels
        )
        self.study_view = StudyView(self)
        self.setCentralWidget(self.study_view)
        self.marker_types_dock = MarkerTypesDock(self)
        self.marker_types_dock.update_requested.connect(
            self._update_marker_definition
        )
        self.marker_types_dock.create_requested.connect(
            self._create_marker_definition
        )
        self.marker_types_dock.fiducial_type_selected.connect(
            self.study_view.set_fiducial_type
        )
        self.marker_types_dock.annotation_mode_requested.connect(
            self.study_view.resume_annotation_editing
        )
        self.study_view.fiducial_requested.connect(self._create_fiducial)
        self.study_view.fiducial_move_requested.connect(self._move_fiducial)
        self.study_view.fiducial_delete_requested.connect(self._delete_fiducial)
        self.study_view.point_annotation_selected.connect(self._select_point_event)
        self.marker_types_dock.interval_create_requested.connect(
            self._create_interval
        )
        self.marker_types_dock.interval_update_requested.connect(
            self._update_interval
        )
        self.marker_types_dock.interval_apply_all_requested.connect(
            self._apply_interval_to_all
        )
        self.marker_types_dock.point_event_apply_all_requested.connect(
            self._apply_point_event_to_all
        )
        self.marker_types_dock.interval_copy_limits_requested.connect(
            self._begin_copy_interval_limits
        )
        self.marker_types_dock.interval_interaction_changed.connect(
            self.study_view.set_interval_interaction
        )
        self.marker_types_dock.interval_target_changed.connect(
            self.study_view.set_selected_interval
        )
        self.marker_types_dock.interval_draft_changed.connect(
            self.study_view.set_interval_draft
        )
        self.study_view.interval_selected.connect(self._edit_interval)
        self.study_view.interval_delete_requested.connect(self._delete_interval)
        self.study_view.interval_delete_blocked.connect(
            self._show_interval_delete_blocked
        )
        self.study_view.interval_copy_source_selected.connect(self._confirm_copy_interval_limits)
        self.study_view.interval_boundary_requested.connect(
            self.marker_types_dock.apply_interval_boundary
        )
        self.study_view.interval_endpoint_activated.connect(
            self.marker_types_dock.activate_interval_endpoint
        )
        self.study_view.interval_cancel_requested.connect(
            self.marker_types_dock.cancel_interval_edit
        )
        self.marker_types_dock.import_template_requested.connect(
            self._select_template_import
        )
        self.marker_types_dock.export_template_requested.connect(
            self._select_template_export
        )
        self.marker_types_dock.set_template_actions_enabled(
            annotation_application is not None
        )
        self.addDockWidget(
            Qt.DockWidgetArea.RightDockWidgetArea, self.marker_types_dock
        )
        self._interval_copies_explained = False
        self._point_copies_explained = False
        self._annotation_log = QPlainTextEdit(self)
        self._annotation_log.setObjectName("annotation_log")
        self._annotation_log.setAccessibleName("Registro de anotaciones")
        self._annotation_log.setReadOnly(True)
        self._log_dock = QDockWidget("Registro", self)
        self._log_dock.setObjectName("annotation_log_dock")
        self._log_dock.setWidget(self._annotation_log)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self._log_dock)
        self._log_dock.hide()
        self.source_selected.connect(self.open_source)
        self.statusBar().showMessage("Selecciona un archivo CSV o ACQ con Abrir…")
        install_workspace(self)

    @property
    def _active_annotations(self) -> ActiveAnnotations | None:
        """Compatibilidad de lectura; el activo pertenece al servicio."""
        if self._annotation_application is None:
            return None
        return self._annotation_application.active

    def _record_activation_warnings(self, active: ActiveAnnotations) -> None:
        """Conservar los avisos del núcleo después de publicar el YAML activo."""
        for warning in active.warnings:
            self._annotation_log.appendPlainText(
                f"Aviso · YAML activo: {active.path} · {warning.message}"
            )
        if active.warnings:
            self._log_dock.show()

    def _record_signal_replacements(self, study: Study[float]) -> None:
        """Mostrar correcciones CSV derivadas, sin convertirlas en anotaciones."""
        if study.source_format != "csv":
            return
        warned = False
        for channel_index, channel in enumerate(study.channels):
            if not channel.replaced_sample_indices:
                continue
            label = f"Canal {channel_index + 1}"
            if channel.name is not None:
                label += f" ({channel.name})"
            indices = ", ".join(map(str, channel.replaced_sample_indices))
            self._annotation_log.appendPlainText(
                f"Aviso · CSV: {study.source_file} · {label} · "
                f"índices base cero: {indices} · "
                f"valores faltantes sustituidos por máximo {max(channel.samples)}"
            )
            warned = True
        if warned:
            self._log_dock.show()

    def open_source(
        self, source_file: str, template_path: str | None = None
    ) -> (
        Study[float]
        | DecodeError
        | ActiveAnnotationFailure
        | MarkerDefinitionTemplateImportFailure
    ):
        """Publicar estudio, activo y panel sólo tras una activación completa."""
        if template_path is not None and not isinstance(template_path, str):
            raise TypeError("template_path debe ser una cadena o None.")
        if template_path is not None and self._annotation_application is None:
            raise RuntimeError("Las plantillas requieren anotaciones habilitadas.")
        result = self._opener.open(source_file, self._metadata_input_port)
        if isinstance(result, Study):
            activated: ActiveAnnotations | None = None
            if self._annotation_application is not None:
                activation = (
                    self._annotation_application.prepare_activation(result)
                    if template_path is None
                    else self._annotation_application.prepare_activation_from_template(
                        result, template_path
                    )
                )
                if isinstance(activation, ActiveAnnotationFailure):
                    error = activation.error
                    self.statusBar().showMessage(
                        f"Error de activación YAML: {error.path} · "
                        f"{error.operation}: {error.message}"
                    )
                    return activation
                if isinstance(activation, MarkerDefinitionTemplateImportFailure):
                    error = activation.error
                    message = f"{error.operation}: {error.message}"
                    self.marker_types_dock.show_template_error(message)
                    self.statusBar().showMessage(
                        f"No se importó la plantilla {error.template_path} · "
                        f"destino {error.target_path} · {message}"
                    )
                    return activation
                if not isinstance(activation, ActiveAnnotations):
                    raise TypeError(
                        "La activación debe devolver ActiveAnnotations o "
                        "ActiveAnnotationFailure."
                    )
                activated = activation
            try:
                self.study_view.set_study(result)
                if activated is not None:
                    self.study_view.set_visible_channels(
                        activated.document.visible_channel_indices
                    )
            except (ValueError, OverflowError) as error:
                # S08a documenta límites numéricos de representación para datos
                # válidos del dominio; no convertir TypeError ni fallos inesperados.
                result = DecodeError(
                    DecodeErrorKind.UNAVAILABLE, source_file, "render_study",
                    f"La vista Qt no puede representar este estudio: {error}",
                )
            else:
                status = (
                    f"Abierto: {source_file} · {result.channel_count} canales · "
                    f"{result.sample_count} muestras/canal · {result.fs_hz} Hz"
                )
                self._record_signal_replacements(result)
                if activated is not None:
                    self._annotation_application.confirm_activation(activated)
                    self.marker_types_dock.set_interval_context(
                        result.channel_count,
                        result.sample_count,
                        result.fs_hz,
                        tuple(channel.name for channel in result.channels),
                    )
                    self.study_view.set_annotations(
                        activated.state.annotations,
                        activated.state.definitions,
                    )
                    self.marker_types_dock.set_catalog(
                        activated.path, activated.document.state.definitions
                    )
                    status += f" · YAML activo: {activated.path}"
                    self._record_activation_warnings(activated)
                    if activated.warnings:
                        status += f" · Aviso: {activated.warnings[0].message}"
                    if template_path is not None:
                        status += f" · Plantilla importada: {template_path}"
                else:
                    self.marker_types_dock.set_no_study(
                        "Anotaciones deshabilitadas para esta ventana."
                    )
                self._active_study = result
                self._alternative_yaml_action.setEnabled(activated is not None)
                self._visible_channels_action.setEnabled(activated is not None)
                self.statusBar().showMessage(status)
                return result
        if not isinstance(result, DecodeError):
            raise TypeError("El decodificador debe devolver Study o DecodeError.")
        state = "Apertura cancelada" if result.kind is DecodeErrorKind.CANCELLED else "Error de apertura"
        self.statusBar().showMessage(
            f"{state}: {result.source_file} · {result.operation}: {result.message}"
        )
        return result

    @pyqtSlot()
    def _select_alternative_yaml(self) -> None:
        active = self._active_annotations
        if (
            self._annotation_application is None
            or self._active_study is None
            or active is None
        ):
            return
        candidate_path, _ = QFileDialog.getOpenFileName(
            self,
            "Seleccionar YAML alternativo",
            active.path,
            "Anotaciones YAML (*.yaml *.yml)",
        )
        if candidate_path:
            self._activate_alternative_yaml(candidate_path)

    def _activate_alternative_yaml(
        self, candidate_path: str
    ) -> ActiveAnnotations | ActiveAnnotationFailure:
        """Sustituir la instantánea visual sólo tras validar el candidato completo."""

        if self._annotation_application is None or self._active_study is None:
            raise RuntimeError("No hay un estudio con anotaciones para sustituir.")
        result = self._annotation_application.prepare_alternative_activation(
            self._active_study,
            candidate_path,
        )
        if isinstance(result, ActiveAnnotationFailure):
            error = result.error
            self.statusBar().showMessage(
                f"No se activó el YAML alternativo {error.path} · "
                f"{error.operation}: {error.message}"
            )
            return result
        if not isinstance(result, ActiveAnnotations):
            raise TypeError(
                "La alternativa debe devolver ActiveAnnotations o "
                "ActiveAnnotationFailure."
            )

        self.study_view.set_annotations(
            result.state.annotations,
            result.state.definitions,
        )
        self.study_view.set_visible_channels(
            result.document.visible_channel_indices
        )
        self.marker_types_dock.set_catalog(
            result.path,
            result.state.definitions,
        )
        self._annotation_application.confirm_activation(result)
        self._record_activation_warnings(result)
        message = (
            f"YAML alternativo activo: {result.path} · "
            f"{len(result.state.definitions)} tipos · "
            f"{len(result.state.annotations)} anotaciones"
        )
        if result.warnings:
            message += f" · Aviso: {result.warnings[0].message}"
        self.statusBar().showMessage(message)
        return result

    @pyqtSlot()
    def _select_visible_channels(self) -> None:
        active = self._active_annotations
        study = self._active_study
        if (
            self._annotation_application is None
            or active is None
            or study is None
        ):
            return
        dialog = ChannelVisibilityDialog(
            tuple(channel.name for channel in study.channels),
            active.document.visible_channel_indices,
            self,
        )
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self._update_visible_channels(dialog.selected_indices)
        finally:
            dialog.deleteLater()

    def _update_visible_channels(
        self, channel_indices: tuple[int, ...]
    ) -> ActiveAnnotations | AnnotationTransactionFailure:
        if self._annotation_application is None:
            raise RuntimeError("La selección de canales requiere anotaciones activas.")
        result = self._annotation_application.update_visible_channels(
            UpdateVisibleChannelsRequest(channel_indices)
        )
        if isinstance(result, AnnotationTransactionFailure):
            error = result.error
            self.statusBar().showMessage(
                "No se guardó la selección de canales · "
                f"{error.operation}: {error.message}"
            )
            return result
        if not isinstance(result, ActiveAnnotations):
            raise TypeError(
                "La selección debe devolver ActiveAnnotations o "
                "AnnotationTransactionFailure."
            )
        self.study_view.set_visible_channels(
            result.document.visible_channel_indices
        )
        self.statusBar().showMessage(
            f"Canales visibles: {len(result.document.visible_channel_indices)} · "
            f"YAML activo: {result.path}"
        )
        return result

    @pyqtSlot()
    def _select_template_import(self) -> None:
        if self._annotation_application is None:
            return
        source_file, _ = QFileDialog.getOpenFileName(
            self,
            "Seleccionar estudio sin YAML para importar plantilla",
            "",
            _SOURCE_FILE_FILTER,
        )
        if not source_file:
            return
        template_path, _ = QFileDialog.getOpenFileName(
            self,
            "Seleccionar plantilla YAML de tipos",
            "",
            "Plantillas YAML (*.yaml *.yml)",
        )
        if not template_path:
            return
        self.open_source(source_file, template_path)

    @pyqtSlot()
    def _select_template_export(self) -> None:
        if self._annotation_application is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Exportar tipos como plantilla YAML",
            "",
            "Plantillas YAML (*.yaml *.yml)",
        )
        if not path:
            return
        result = self._annotation_application.export_marker_definition_template(path)
        if isinstance(result, MarkerDefinitionTemplateStorageError):
            message = f"{result.operation}: {result.message}"
            self.marker_types_dock.show_template_error(message)
            self.statusBar().showMessage(
                f"No se exportó la plantilla {result.path} · {message}"
            )
            return
        if result is not None:
            raise TypeError("La exportación de plantilla devolvió un tipo no soportado.")
        active = self._annotation_application.active
        if active is None:
            raise RuntimeError("La exportación terminó sin un activo confirmado.")
        count = len(active.state.definitions)
        message = f"Plantilla exportada: {path} · {count} tipos"
        self.marker_types_dock.show_template_success(message)
        self.statusBar().showMessage(message)

    @pyqtSlot(object)
    def _update_marker_definition(
        self, command: UpdateMarkerDefinition
    ) -> (
        ActiveAnnotations
        | MarkerDefinitionUpdateRejected
        | MarkerDefinitionTransactionFailure
    ):
        """Delegar validación/guardado a G04a y reflejar el resultado."""
        if self._annotation_application is None:
            raise RuntimeError("No hay un YAML activo para actualizar.")
        result = self._annotation_application.update_marker_definition(command)
        if isinstance(result, ActiveAnnotations):
            self.marker_types_dock.set_catalog(
                result.path,
                result.document.state.definitions,
                selected_type_id=command.type_id,
            )
            self.statusBar().showMessage(
                f"Tipo actualizado y guardado: {command.type_id} · "
                f"YAML activo: {result.path}"
            )
            return result
        if isinstance(result, MarkerDefinitionUpdateRejected):
            message = f"{result.code.value}: {result.message}"
            self.marker_types_dock.show_update_error(message)
            self.statusBar().showMessage(f"Cambio de tipo rechazado · {message}")
            return result
        if isinstance(result, MarkerDefinitionTransactionFailure):
            error = result.error
            message = f"{error.operation}: {error.message}"
            self.marker_types_dock.show_update_error(message)
            self.statusBar().showMessage(
                f"Error al guardar tipo en {error.path} · {message}"
            )
            return result
        raise TypeError("La transacción G04a devolvió un resultado no soportado.")

    @pyqtSlot(object)
    def _create_marker_definition(
        self, command: CreateMarkerDefinition
    ) -> (
        ActiveAnnotations
        | MarkerDefinitionCreateRejected
        | MarkerDefinitionTransactionFailure
    ):
        """Generar identidad, persistir el alta y publicarla sólo tras éxito."""
        if self._annotation_application is None:
            raise RuntimeError("No hay un YAML activo para crear un tipo.")
        result = self._annotation_application.create_marker_definition(command)
        if isinstance(result, ActiveAnnotations):
            created = result.document.state.definitions[-1]
            self.marker_types_dock.set_catalog(
                result.path,
                result.document.state.definitions,
                selected_type_id=created.type_id,
            )
            self.statusBar().showMessage(
                f"Tipo creado y guardado: {created.type_id} · "
                f"YAML activo: {result.path}"
            )
            return result
        if isinstance(result, MarkerDefinitionCreateRejected):
            message = f"{result.code.value}: {result.message}"
            self.marker_types_dock.show_update_error(message)
            self.statusBar().showMessage(f"Alta de tipo rechazada · {message}")
            return result
        if isinstance(result, MarkerDefinitionTransactionFailure):
            error = result.error
            message = f"{error.operation}: {error.message}"
            self.marker_types_dock.show_update_error(message)
            self.statusBar().showMessage(
                f"Error al guardar tipo nuevo en {error.path} · {message}"
            )
            return result
        raise TypeError("La transacción G04c devolvió un resultado no soportado.")

    @pyqtSlot(object)
    def _create_fiducial(
        self, request: CreateFiducialRequest
    ) -> ActiveAnnotations | CommandRejected | AnnotationTransactionFailure:
        """Persistir primero y representar sólo el fiducial confirmado."""

        if self._annotation_application is None:
            raise RuntimeError("No hay un YAML activo para crear un fiducial.")
        active = self._active_annotations
        marker_name = (
            "Marca puntual"
            if active is None
            else _point_marker_display_name(
                active.state.definitions,
                request.type_id,
            )
        )
        result = self._annotation_application.create_fiducial(request)
        if isinstance(result, ActiveAnnotations):
            created = result.state.annotations[-1]
            marker_name = _point_marker_display_name(
                result.state.definitions,
                created.type_id,
            )
            self.study_view.set_annotations(
                result.state.annotations,
                result.state.definitions,
            )
            message = (
                f"{marker_name} creado y guardado: canal {created.channel_index}, "
                f"muestra {created.sample_index} · YAML activo: {result.path}"
            )
            self.marker_types_dock.show_fiducial_success(message)
            self.statusBar().showMessage(message)
            return result
        if isinstance(result, CommandRejected):
            message = f"{result.code.value}: {result.message}"
            self.marker_types_dock.show_fiducial_error(message)
            self.statusBar().showMessage(
                f"Creación de {marker_name.lower()} rechazada · {message}"
            )
            return result
        if isinstance(result, AnnotationTransactionFailure):
            error = result.error
            message = f"{error.operation}: {error.message}"
            self.marker_types_dock.show_fiducial_error(message)
            self.statusBar().showMessage(
                f"Error al guardar {marker_name.lower()} en {error.path} · {message}"
            )
            return result
        raise TypeError("La transacción G05 devolvió un resultado no soportado.")

    @pyqtSlot(object)
    def _move_fiducial(
        self, request: MoveFiducialRequest
    ) -> ActiveAnnotations | CommandRejected | AnnotationTransactionFailure:
        """Persistir el movimiento confirmado de una marca seleccionada."""

        if self._annotation_application is None:
            raise RuntimeError("No hay un YAML activo para mover un fiducial.")
        active = self._active_annotations
        target = None if active is None else next(
            (
                value
                for value in active.state.annotations
                if value.annotation_id == request.annotation_id
            ),
            None,
        )
        marker_name = (
            "Marca puntual"
            if active is None or not isinstance(target, FiducialAnnotation)
            else _point_marker_display_name(
                active.state.definitions,
                target.type_id,
            )
        )
        result = self._annotation_application.move_fiducial(request)
        if isinstance(result, ActiveAnnotations):
            moved = next(
                annotation
                for annotation in result.state.annotations
                if annotation.annotation_id == request.annotation_id
            )
            if not isinstance(moved, FiducialAnnotation):
                raise RuntimeError("G06 confirmó un objetivo que no es fiducial.")
            marker_name = _point_marker_display_name(
                result.state.definitions,
                moved.type_id,
            )
            self.study_view.set_annotations(
                result.state.annotations,
                result.state.definitions,
            )
            message = (
                f"{marker_name} movido y guardado: canal {moved.channel_index}, "
                f"muestra {moved.sample_index} · YAML activo: {result.path}"
            )
            self.marker_types_dock.show_fiducial_success(message)
            self.statusBar().showMessage(message)
            return result
        if isinstance(result, CommandRejected):
            message = f"{result.code.value}: {result.message}"
            self.marker_types_dock.show_fiducial_error(message)
            self.statusBar().showMessage(
                f"Movimiento de {marker_name.lower()} rechazado · {message}"
            )
            return result
        if isinstance(result, AnnotationTransactionFailure):
            error = result.error
            message = f"{error.operation}: {error.message}"
            self.marker_types_dock.show_fiducial_error(message)
            self.statusBar().showMessage(
                f"Error al guardar movimiento de {marker_name.lower()} "
                f"en {error.path} · {message}"
            )
            return result
        raise TypeError("La transacción G06 de movimiento devolvió un tipo no soportado.")

    @pyqtSlot(object)
    def _delete_fiducial(
        self, request: DeleteFiducialRequest
    ) -> ActiveAnnotations | CommandRejected | AnnotationTransactionFailure:
        """Persistir el borrado de la marca seleccionada, nunca de un intervalo."""

        if self._annotation_application is None:
            raise RuntimeError("No hay un YAML activo para borrar un fiducial.")
        active = self._active_annotations
        target = None if active is None else next(
            (
                value
                for value in active.state.annotations
                if value.annotation_id == request.annotation_id
            ),
            None,
        )
        marker_name = (
            "Marca puntual"
            if active is None or not isinstance(target, FiducialAnnotation)
            else _point_marker_display_name(
                active.state.definitions,
                target.type_id,
            )
        )
        result = self._annotation_application.delete_fiducial(request)
        if isinstance(result, ActiveAnnotations):
            self.study_view.set_annotations(
                result.state.annotations,
                result.state.definitions,
            )
            self.marker_types_dock.clear_point_event_selection(
                request.annotation_id
            )
            message = (
                f"{marker_name} eliminado y guardado · YAML activo: {result.path}"
            )
            self.marker_types_dock.show_fiducial_success(message)
            self.statusBar().showMessage(message)
            return result
        if isinstance(result, CommandRejected):
            message = f"{result.code.value}: {result.message}"
            self.marker_types_dock.show_fiducial_error(message)
            self.statusBar().showMessage(
                f"Borrado de {marker_name.lower()} rechazado · {message}"
            )
            return result
        if isinstance(result, AnnotationTransactionFailure):
            error = result.error
            message = f"{error.operation}: {error.message}"
            self.marker_types_dock.show_fiducial_error(message)
            self.statusBar().showMessage(
                f"Error al guardar borrado de {marker_name.lower()} "
                f"en {error.path} · {message}"
            )
            return result
        raise TypeError("La transacción G06 de borrado devolvió un tipo no soportado.")

    @pyqtSlot(str)
    def _select_point_event(self, annotation_id: str) -> None:
        active = self._active_annotations
        if active is None:
            return
        annotation = next(
            (
                value
                for value in active.state.annotations
                if value.annotation_id == annotation_id
            ),
            None,
        )
        if not isinstance(annotation, FiducialAnnotation):
            return
        definition = next(
            (
                value
                for value in active.state.definitions
                if value.type_id == annotation.type_id
            ),
            None,
        )
        if definition is not None and definition.kind is MarkerKind.POINT_EVENT:
            self.marker_types_dock.select_point_event(annotation)
        else:
            self.marker_types_dock.clear_point_event_selection()

    @pyqtSlot(str)
    def _edit_interval(self, annotation_id: str) -> None:
        active = self._active_annotations
        if active is None:
            return
        annotation = next(
            (
                value
                for value in active.state.annotations
                if value.annotation_id == annotation_id
            ),
            None,
        )
        if not isinstance(annotation, IntervalAnnotation):
            return
        self.marker_types_dock.edit_interval(annotation)

    @pyqtSlot(object)
    def _create_interval(
        self, request: CreateIntervalRequest
    ) -> ActiveAnnotations | CommandRejected | AnnotationTransactionFailure:
        """Persistir una sola vez el borrador de intervalo confirmado."""

        if self._annotation_application is None:
            raise RuntimeError("No hay un YAML activo para crear un intervalo.")
        result = self._annotation_application.create_interval(request)
        if isinstance(result, ActiveAnnotations):
            created = result.state.annotations[-1]
            if not isinstance(created, IntervalAnnotation):
                raise RuntimeError("G07a confirmó un objetivo que no es intervalo.")
            self.study_view.set_annotations(
                result.state.annotations,
                result.state.definitions,
            )
            message = (
                f"Intervalo creado y guardado: canal {created.channel_index}, "
                f"[{created.start_index}, {created.end_exclusive}) · "
                f"YAML activo: {result.path}"
            )
            self.marker_types_dock.show_interval_success(message, created)
            self.statusBar().showMessage(message)
            return result
        return self._show_interval_failure(result, "Creación")

    @pyqtSlot(object)
    def _update_interval(
        self, request: UpdateIntervalRequest
    ) -> ActiveAnnotations | CommandRejected | AnnotationTransactionFailure:
        """Persistir límites editados conservando identidad, tipo y canal."""

        if self._annotation_application is None:
            raise RuntimeError("No hay un YAML activo para actualizar un intervalo.")
        result = self._annotation_application.update_interval(request)
        if isinstance(result, ActiveAnnotations):
            updated = next(
                value
                for value in result.state.annotations
                if value.annotation_id == request.annotation_id
            )
            if not isinstance(updated, IntervalAnnotation):
                raise RuntimeError("G07a actualizó un objetivo que no es intervalo.")
            self.study_view.set_annotations(
                result.state.annotations,
                result.state.definitions,
            )
            message = (
                f"Intervalo actualizado y guardado: canal {updated.channel_index}, "
                f"[{updated.start_index}, {updated.end_exclusive}) · "
                f"YAML activo: {result.path}"
            )
            self.marker_types_dock.show_interval_success(message, updated)
            self.statusBar().showMessage(message)
            return result
        return self._show_interval_failure(result, "Actualización")

    @pyqtSlot(object)
    def _delete_interval(
        self, request: DeleteIntervalRequest
    ) -> ActiveAnnotations | CommandRejected | AnnotationTransactionFailure:
        """Persistir el borrado del intervalo confirmado seleccionado."""

        if self._annotation_application is None:
            raise RuntimeError("No hay un YAML activo para borrar un intervalo.")
        active = self._active_annotations
        target = None if active is None else next(
            (
                value
                for value in active.state.annotations
                if value.annotation_id == request.annotation_id
            ),
            None,
        )
        result = self._annotation_application.delete_interval(request)
        if isinstance(result, ActiveAnnotations):
            if not isinstance(target, IntervalAnnotation):
                raise RuntimeError("G07a-R8 eliminó un objetivo que no es intervalo.")
            self.study_view.set_annotations(
                result.state.annotations,
                result.state.definitions,
            )
            # Reconstruir el editor con el mismo tipo conserva el contexto de
            # trabajo, pero descarta el objetivo confirmado que ya no existe.
            self.marker_types_dock.set_catalog(
                result.path,
                result.state.definitions,
                selected_type_id=target.type_id,
            )
            self.marker_types_dock.cancel_interval_edit()
            message = (
                f"Intervalo eliminado y guardado: canal {target.channel_index}, "
                f"[{target.start_index}, {target.end_exclusive}) · "
                f"YAML activo: {result.path}"
            )
            self.statusBar().showMessage(message)
            return result
        return self._show_interval_failure(result, "Borrado")

    @pyqtSlot()
    def _show_interval_delete_blocked(self) -> None:
        """Explicar el bloqueo sin alterar ni persistir el borrador pendiente."""

        message = (
            "No se eliminó el intervalo: confirma los límites pendientes o "
            "pulsa Esc para cancelarlos y vuelve a seleccionarlo."
        )
        self.marker_types_dock.show_interval_error(message)
        self.statusBar().showMessage(message)

    @pyqtSlot(object)
    def _apply_interval_to_all(
        self, request: ApplyIntervalToAllRequest
    ) -> ActiveAnnotations | CommandRejected | AnnotationTransactionFailure | None:
        """Solicitar la copia atómica del intervalo seleccionado por identidad."""

        if self._annotation_application is None:
            raise RuntimeError("No hay un YAML activo para copiar un intervalo.")
        active = self._active_annotations
        if active is None:
            return None
        if not self._confirm_apply_to_all(
            "confirm_apply_interval_to_all",
            "¿Aplicar el intervalo de tiempo seleccionado a todos los canales?",
            active.state.channel_count - 1,
        ):
            return None
        result = self._annotation_application.apply_interval_to_all(request)
        if isinstance(result, ActiveAnnotations):
            source = next(
                value for value in result.state.annotations
                if value.annotation_id == request.annotation_id
            )
            self.study_view.set_annotations(
                result.state.annotations, result.state.definitions
            )
            message = (
                f"Intervalo aplicado a todos: {result.state.channel_count - 1} copias guardadas · "
                f"YAML activo: {result.path}"
            )
            self.marker_types_dock.show_interval_success(message, source)
            self.statusBar().showMessage(message)
            if not self._interval_copies_explained:
                self._annotation_log.appendPlainText(
                    "Aplicar a todos crea copias independientes en los demás canales. "
                    "Modificar un intervalo no modifica los otros."
                )
                self._interval_copies_explained = True
            self._log_dock.show()
            return result
        return self._show_interval_failure(result, "Copia")

    def _confirm_apply_to_all(
        self,
        object_name: str,
        question: str,
        copy_count: int,
    ) -> bool:
        confirmation = QMessageBox(self)
        confirmation.setObjectName(object_name)
        confirmation.setWindowTitle("Aplicar a todos los canales")
        confirmation.setIcon(QMessageBox.Icon.Warning)
        confirmation.setText(question)
        copy_message = (
            "Se creará 1 copia independiente"
            if copy_count == 1
            else f"Se crearán {copy_count} copias independientes"
        )
        confirmation.setInformativeText(
            f"{copy_message} en los canales restantes y el YAML activo se "
            "guardará inmediatamente."
        )
        accept = confirmation.addButton("Aceptar", QMessageBox.ButtonRole.AcceptRole)
        cancel = confirmation.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        confirmation.setDefaultButton(cancel)
        confirmation.setEscapeButton(cancel)
        confirmation.exec()
        accepted = confirmation.clickedButton() is accept
        confirmation.deleteLater()
        return accepted

    @pyqtSlot(object)
    def _apply_point_event_to_all(
        self, request: ApplyPointEventToAllRequest
    ) -> ActiveAnnotations | CommandRejected | AnnotationTransactionFailure | None:
        """Confirmar y persistir copias puntuales independientes en una transacción."""

        if self._annotation_application is None:
            raise RuntimeError("No hay un YAML activo para copiar un evento puntual.")
        active = self._active_annotations
        if active is None:
            return None
        if not self._confirm_apply_to_all(
            "confirm_apply_point_event_to_all",
            "¿Aplicar la marca de tiempo puntual seleccionada a todos los canales?",
            active.state.channel_count - 1,
        ):
            return None
        result = self._annotation_application.apply_point_event_to_all(request)
        if isinstance(result, ActiveAnnotations):
            source = next(
                value
                for value in result.state.annotations
                if value.annotation_id == request.annotation_id
            )
            if not isinstance(source, FiducialAnnotation):
                raise RuntimeError("G10c confirmó un objetivo que no es puntual.")
            self.study_view.set_annotations(
                result.state.annotations, result.state.definitions
            )
            message = (
                "Evento temporal puntual aplicado a todos: "
                f"{result.state.channel_count - 1} copias guardadas · "
                f"YAML activo: {result.path}"
            )
            self.marker_types_dock.show_fiducial_success(message)
            self.statusBar().showMessage(message)
            if not self._point_copies_explained:
                self._annotation_log.appendPlainText(
                    "Aplicar a todos crea copias independientes en los demás canales. "
                    "Modificar una marca no modifica las otras."
                )
                self._point_copies_explained = True
            self._log_dock.show()
            return result
        if isinstance(result, CommandRejected):
            message = f"{result.code.value}: {result.message}"
            self.marker_types_dock.show_fiducial_error(message)
            self.statusBar().showMessage(
                f"Copia de evento temporal puntual rechazada · {message}"
            )
            return result
        if isinstance(result, AnnotationTransactionFailure):
            error = result.error
            message = f"{error.operation}: {error.message}"
            self.marker_types_dock.show_fiducial_error(message)
            self.statusBar().showMessage(
                "Error al guardar copia de evento temporal puntual en "
                f"{error.path} · {message}"
            )
            return result
        raise TypeError("La transacción G10c devolvió un tipo no soportado.")

    @pyqtSlot(str)
    def _begin_copy_interval_limits(self, annotation_id: str) -> None:
        active = self._active_annotations
        if active is None:
            return
        if not any(isinstance(value, IntervalAnnotation)
                   and value.annotation_id != annotation_id
                   for value in active.state.annotations):
            self.marker_types_dock.cancel_interval_edit()
            message = "No hay otro intervalo guardado del que copiar tiempos."
            self.marker_types_dock.show_interval_error(message)
            self.statusBar().showMessage(message)
            return

    @pyqtSlot(str, str)
    def _confirm_copy_interval_limits(self, target_id: str, source_id: str) -> None:
        active = self._active_annotations
        if active is None:
            return
        by_id = {value.annotation_id: value for value in active.state.annotations}
        target, source = by_id.get(target_id), by_id.get(source_id)
        if (not isinstance(target, IntervalAnnotation)
                or not isinstance(source, IntervalAnnotation) or target_id == source_id):
            return
        self.marker_types_dock.cancel_interval_edit()
        confirmation = QMessageBox(self)
        confirmation.setObjectName("confirm_copy_interval_times")
        confirmation.setWindowTitle("Copiar tiempos")
        confirmation.setIcon(QMessageBox.Icon.Question)
        confirmation.setText(
            f"¿Copiar [{source.start_index}, {source.end_exclusive}) del canal "
            f"{source.channel_index + 1} al intervalo seleccionado del canal "
            f"{target.channel_index + 1}?"
        )
        accept = confirmation.addButton("Aceptar", QMessageBox.ButtonRole.AcceptRole)
        cancel = confirmation.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        confirmation.setDefaultButton(cancel)
        confirmation.setEscapeButton(cancel)
        confirmation.exec()
        accepted = confirmation.clickedButton() is accept
        confirmation.deleteLater()
        if accepted:
            self._update_interval(UpdateIntervalRequest(
                annotation_id=target_id,
                start_index=source.start_index,
                end_exclusive=source.end_exclusive,
            ))

    def _show_interval_failure(
        self,
        result: CommandRejected | AnnotationTransactionFailure,
        operation: str,
    ) -> CommandRejected | AnnotationTransactionFailure:
        if isinstance(result, CommandRejected):
            message = f"{result.code.value}: {result.message}"
            self.marker_types_dock.show_interval_error(message)
            self.statusBar().showMessage(f"{operation} de intervalo rechazada · {message}")
            return result
        if isinstance(result, AnnotationTransactionFailure):
            error = result.error
            message = f"{error.operation}: {error.message}"
            self.marker_types_dock.show_interval_error(message)
            self.statusBar().showMessage(
                f"Error al guardar intervalo en {error.path} · {message}"
            )
            return result
        raise TypeError("La transacción G07a devolvió un tipo no soportado.")


def create_window() -> StudyAppWindow:
    """Componer exclusivamente aquí los adaptadores concretos y su registro."""
    return StudyAppWindow(
        OpenStudy({".csv": CsvDecoder(), ".acq": AcqDecoder()}),
        annotation_application=AnnotationApplicationService(
            YamlAnnotationStorage(),
            YamlMarkerDefinitionTemplateStorage(),
        ),
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Ejecutar el visor real; la ruta inicial opcional conserva su texto exacto."""
    parser = argparse.ArgumentParser(description="Visor Anotasig CSV/ACQ")
    parser.add_argument("source_file", nargs="?")
    arguments = parser.parse_args(argv)
    application = QApplication.instance()
    if application is None:
        application = QApplication(sys.argv)
    window = create_window()
    window.show()
    if arguments.source_file is not None:
        QTimer.singleShot(0, partial(window.open_source, arguments.source_file))
    return application.exec()


if __name__ == "__main__":
    raise SystemExit(main())
