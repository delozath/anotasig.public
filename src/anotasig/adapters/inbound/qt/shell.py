"""Ventana Qt mínima para seleccionar una fuente de señales."""

import sys
from collections.abc import Callable

from PyQt6.QtCore import QEvent, QObject, Qt, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QAbstractButton, QApplication, QDockWidget, QFileDialog, QLabel, QMainWindow,
    QMenu, QMessageBox, QPlainTextEdit, QTabWidget,
)

from PyQt6 import QtGui,QtCore#

_SOURCE_FILE_FILTER = (
    "Archivos de señal (*.acq *.csv);;"
    "Archivos ACQ (*.acq);;"
    "Archivos CSV (*.csv)"
)


class StudyWindow(QMainWindow):
    """Shell de escritorio que sólo solicita una ruta de estudio."""

    source_selected = pyqtSignal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("study_window")
        self.setWindowTitle("Anotasig")
        self.resize(1200, 800)
        #
        palette = QtGui.QPalette()
        brush = QtGui.QBrush(QtGui.QColor(255, 255, 255))
        palette.setBrush(QtGui.QPalette.ColorGroup.Active, QtGui.QPalette.ColorRole.WindowText, brush)

        brush = QtGui.QBrush(QtGui.QColor(0, 0, 0))
        palette.setBrush(QtGui.QPalette.ColorGroup.Active, QtGui.QPalette.ColorRole.Button, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Active, QtGui.QPalette.ColorRole.Light, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Active, QtGui.QPalette.ColorRole.Midlight, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Active, QtGui.QPalette.ColorRole.Dark, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Active, QtGui.QPalette.ColorRole.Mid, brush)

        brush = QtGui.QBrush(QtGui.QColor(255, 255, 255))
        palette.setBrush(QtGui.QPalette.ColorGroup.Active, QtGui.QPalette.ColorRole.Text, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Active, QtGui.QPalette.ColorRole.BrightText, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Active, QtGui.QPalette.ColorRole.ButtonText, brush)

        brush = QtGui.QBrush(QtGui.QColor(0, 0, 0))
        palette.setBrush(QtGui.QPalette.ColorGroup.Active, QtGui.QPalette.ColorRole.Base, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Active, QtGui.QPalette.ColorRole.Window, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Active, QtGui.QPalette.ColorRole.Shadow, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Active, QtGui.QPalette.ColorRole.AlternateBase, brush)

        brush = QtGui.QBrush(QtGui.QColor(255, 255, 220))
        palette.setBrush(QtGui.QPalette.ColorGroup.Active, QtGui.QPalette.ColorRole.ToolTipBase, brush)

        brush = QtGui.QBrush(QtGui.QColor(0, 0, 0))
        palette.setBrush(QtGui.QPalette.ColorGroup.Active, QtGui.QPalette.ColorRole.ToolTipText, brush)

        brush = QtGui.QBrush(QtGui.QColor(255, 255, 255, 128))
        palette.setBrush(QtGui.QPalette.ColorGroup.Active, QtGui.QPalette.ColorRole.PlaceholderText, brush)

        brush = QtGui.QBrush(QtGui.QColor(255, 255, 255))
        palette.setBrush(QtGui.QPalette.ColorGroup.Inactive, QtGui.QPalette.ColorRole.WindowText, brush)

        brush = QtGui.QBrush(QtGui.QColor(0, 0, 0))
        palette.setBrush(QtGui.QPalette.ColorGroup.Inactive, QtGui.QPalette.ColorRole.Button, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Inactive, QtGui.QPalette.ColorRole.Light, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Inactive, QtGui.QPalette.ColorRole.Midlight, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Inactive, QtGui.QPalette.ColorRole.Dark, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Inactive, QtGui.QPalette.ColorRole.Mid, brush)

        brush = QtGui.QBrush(QtGui.QColor(255, 255, 255))
        palette.setBrush(QtGui.QPalette.ColorGroup.Inactive, QtGui.QPalette.ColorRole.Text, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Inactive, QtGui.QPalette.ColorRole.BrightText, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Inactive, QtGui.QPalette.ColorRole.ButtonText, brush)

        brush = QtGui.QBrush(QtGui.QColor(0, 0, 0))
        palette.setBrush(QtGui.QPalette.ColorGroup.Inactive, QtGui.QPalette.ColorRole.Base, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Inactive, QtGui.QPalette.ColorRole.Window, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Inactive, QtGui.QPalette.ColorRole.Shadow, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Inactive, QtGui.QPalette.ColorRole.AlternateBase, brush)

        brush = QtGui.QBrush(QtGui.QColor(255, 255, 220))
        palette.setBrush(QtGui.QPalette.ColorGroup.Inactive, QtGui.QPalette.ColorRole.ToolTipBase, brush)

        brush = QtGui.QBrush(QtGui.QColor(0, 0, 0))
        palette.setBrush(QtGui.QPalette.ColorGroup.Inactive, QtGui.QPalette.ColorRole.ToolTipText, brush)

        brush = QtGui.QBrush(QtGui.QColor(255, 255, 255, 128))
        palette.setBrush(QtGui.QPalette.ColorGroup.Inactive, QtGui.QPalette.ColorRole.PlaceholderText, brush)

        brush = QtGui.QBrush(QtGui.QColor(0, 0, 0))
        palette.setBrush(QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.WindowText, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.Button, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.Light, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.Midlight, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.Dark, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.Mid, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.Text, brush)

        brush = QtGui.QBrush(QtGui.QColor(255, 255, 255))
        palette.setBrush(QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.BrightText, brush)

        brush = QtGui.QBrush(QtGui.QColor(0, 0, 0))
        palette.setBrush(QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.ButtonText, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.Base, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.Window, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.Shadow, brush)
        palette.setBrush(QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.AlternateBase, brush)

        brush = QtGui.QBrush(QtGui.QColor(255, 255, 220))
        palette.setBrush(QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.ToolTipBase, brush)

        brush = QtGui.QBrush(QtGui.QColor(0, 0, 0))
        palette.setBrush(QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.ToolTipText, brush)

        brush = QtGui.QBrush(QtGui.QColor(255, 255, 255, 128))
        palette.setBrush(QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.PlaceholderText, brush)

        self.setPalette(palette)

        font = QtGui.QFont()
        font.setPointSize(12)
        self.setFont(font)
        #
        file_menu = self.menuBar().addMenu("&Archivo")
        file_menu.setObjectName("file_menu")

        open_action = QAction("Abrir…", self)
        open_action.setObjectName("open_source_action")
        open_action.triggered.connect(self._select_source)
        file_menu.addAction(open_action)

        signal_region = QLabel("Área reservada para señales", self)
        signal_region.setObjectName("signal_region")
        signal_region.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCentralWidget(signal_region)

    @pyqtSlot()
    def _select_source(self) -> None:
        source_file, _ = QFileDialog.getOpenFileName(
            self,
            "Abrir estudio",
            "",
            _SOURCE_FILE_FILTER,
        )
        if source_file:
            self.source_selected.emit(source_file)


class _ButtonMenuAction(QAction):
    """Compartir disponibilidad y ejecución del botón, sin duplicar su comando."""

    def __init__(
        self, button: QAbstractButton, text: str, parent: QMenu,
        reveal: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(text, parent)
        self.setObjectName("menu_" + button.objectName())
        self._button = button
        self._reveal = reveal
        self.setCheckable(button.isCheckable())
        self.setToolTip(button.toolTip() or button.accessibleName())
        button.installEventFilter(self)
        button.toggled.connect(self._sync)
        self.triggered.connect(self._activate)
        parent.aboutToShow.connect(self._sync)
        self._sync()

    def _sync(self, *_args) -> None:
        self.setEnabled(self._button.isEnabled())
        if self.isCheckable():
            self.setChecked(self._button.isChecked())

    def _activate(self) -> None:
        if self._button.isEnabled():
            if self._reveal is not None:
                self._reveal()
            self._button.click()
            self._sync()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.EnabledChange:
            self._sync()
        return super().eventFilter(watched, event)


def install_workspace(window: QMainWindow) -> None:
    """Instalar presentación después de componer la ventana existente."""
    study = window.findChild(QMenu, "file_menu")
    study.setTitle("Estudio")
    window.findChild(QAction, "open_source_action").setText("Abrir señales…")
    alternative = window.findChild(QAction, "select_alternative_yaml_action")
    study.removeAction(alternative)
    load_annotations = QAction("Cargar otro archivo de anotaciones…", study)
    load_annotations.setObjectName("menu_select_alternative_yaml_action")
    load_annotations.setEnabled(alternative.isEnabled())
    load_annotations.setToolTip(alternative.statusTip())
    alternative.changed.connect(lambda: load_annotations.setEnabled(alternative.isEnabled()))
    load_annotations.triggered.connect(alternative.trigger)
    study.addAction(load_annotations)
    dock = window.findChild(QDockWidget, "marker_types_dock")
    tabs = dock.findChild(QTabWidget, "annotation_workspace_tabs")

    def show_annotations() -> None:
        dock.show()
        dock.raise_()
        tabs.setCurrentIndex(0)

    def show_properties() -> None:
        dock.show()
        dock.raise_()
        tabs.setCurrentIndex(1)
        dock.findChild(QPlainTextEdit, "marker_label").setFocus(Qt.FocusReason.MenuBarFocusReason)

    def bind(menu: QMenu, name: str, text: str, reveal=None) -> None:
        button = window.findChild(QAbstractButton, name)
        menu.addAction(_ButtonMenuAction(button, text, menu, reveal))

    study.addSeparator()
    bind(study, "import_marker_template", "Importar tipos desde plantilla…", show_properties)
    bind(study, "export_marker_template", "Exportar tipos como plantilla…", show_properties)
    #
    mbar = window.menuBar()
    mbar.setStyleSheet("""
        QMenuBar {
            color: black;
        }
    """)
    #
    navigation = window.menuBar().addMenu("Navegación")
    navigation.setObjectName("navigation_menu")
    bind(navigation, "time_previous", "Retroceder un tramo")
    bind(navigation, "time_next", "Avanzar un tramo")
    navigation.addSeparator()
    bind(navigation, "zoom_in", "Acercar la señal")
    bind(navigation, "zoom_out", "Alejar la señal")
    bind(navigation, "zoom_all", "Mostrar toda la señal")

    annotations = window.menuBar().addMenu("Anotaciones")
    annotations.setObjectName("annotations_menu")
    bind(annotations, "select_interval_mode", "Marcar intervalo en la señal", show_annotations)
    bind(annotations, "new_interval", "Nuevo intervalo", show_annotations)
    bind(annotations, "confirm_interval", "Confirmar intervalo", show_annotations)
    annotations.addSeparator()
    bind(annotations, "copy_interval_limits", "Copiar límites de otro intervalo…", show_annotations)
    bind(annotations, "apply_interval_to_all", "Aplicar a todos los canales…", show_annotations)
    annotations.addSeparator()
    bind(annotations, "new_marker_type", "Crear un tipo de anotación…", show_properties)
    properties = annotations.addAction("Editar tipos y plantillas…")
    properties.setObjectName("show_marker_properties")
    properties.triggered.connect(show_properties)

    view = window.menuBar().addMenu("Vista")
    view.setObjectName("view_menu")
    visible_channels = window.findChild(QAction, "select_visible_channels_action")
    view.addAction(visible_channels)
    view.addSeparator()
    panel = dock.toggleViewAction()
    panel.setText("Panel de anotaciones")
    view.addAction(panel)
    log = window.findChild(QDockWidget, "annotation_log_dock").toggleViewAction()
    log.setText("Registro de cambios y avisos")
    view.addAction(log)
    view.addSeparator()
    help_action = view.addAction("Cómo navegar y anotar…")
    help_action.setObjectName("show_navigation_help")
    help_action.triggered.connect(lambda: QMessageBox.information(
        window, "Navegar y anotar",
        "Abre señales desde Estudio y elige un tipo en el panel Anotaciones.\n\n"
        "Puntos: haz clic sobre la señal.\n"
        "Intervalos: indica inicio y fin y pulsa Confirmar.\n\n"
        + window.findChild(QLabel, "navigation_help_text").text()
        + "\n\nNavegar conserva el borrador y permite desplazar la señal. "
        "Los cambios confirmados se guardan inmediatamente.",
    ))
    window.resizeDocks([dock], [300], Qt.Orientation.Horizontal)


def main() -> int:
    """Mostrar el shell Qt y devolver el código de salida del event loop."""

    application = QApplication.instance()
    if application is None:
        application = QApplication(sys.argv)

    window = StudyWindow()
    window.show()
    return application.exec()


if __name__ == "__main__":
    raise SystemExit(main())
