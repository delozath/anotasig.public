"""Diálogo Qt para elegir un subconjunto no vacío de canales visibles."""

from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)


class ChannelVisibilityDialog(QDialog):
    """Presentar nombres sin convertirlos en identidad semántica."""

    def __init__(
        self,
        channel_names: tuple[str | None, ...],
        selected_indices: tuple[int, ...],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        if not isinstance(channel_names, tuple) or not channel_names:
            raise TypeError("channel_names debe ser una tupla no vacía.")
        for name in channel_names:
            if name is not None and not isinstance(name, str):
                raise TypeError("Cada nombre debe ser texto o None.")
        if not isinstance(selected_indices, tuple):
            raise TypeError("selected_indices debe ser una tupla.")
        selected = set(selected_indices)
        if not selected or any(
            isinstance(index, bool)
            or not isinstance(index, int)
            or not 0 <= index < len(channel_names)
            for index in selected_indices
        ) or len(selected) != len(selected_indices) or selected_indices != tuple(
            sorted(selected_indices)
        ):
            raise ValueError("selected_indices debe identificar al menos un canal único.")

        self.setObjectName("channel_visibility_dialog")
        self.setWindowTitle("Seleccionar canales visibles")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            "Elige los canales que se mostrarán en el área de señales.", self
        ))
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        content = QWidget(scroll)
        choices = QVBoxLayout(content)
        self._checkboxes: tuple[QCheckBox, ...] = tuple(
            self._make_checkbox(index, name, index in selected, content)
            for index, name in enumerate(channel_names)
        )
        for checkbox in self._checkboxes:
            choices.addWidget(checkbox)
        choices.addStretch(1)
        scroll.setWidget(content)
        layout.addWidget(scroll)
        self._validation = QLabel(self)
        self._validation.setObjectName("channel_visibility_validation")
        self._validation.setWordWrap(True)
        layout.addWidget(self._validation)
        self._buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)
        layout.addWidget(self._buttons)
        for checkbox in self._checkboxes:
            checkbox.toggled.connect(self._sync_validation)
        self._sync_validation()

    @staticmethod
    def _make_checkbox(
        index: int,
        name: str | None,
        checked: bool,
        parent: QWidget,
    ) -> QCheckBox:
        checkbox = QCheckBox(name or f"Canal {index + 1} · índice {index}", parent)
        checkbox.setObjectName(f"visible_channel_{index}")
        checkbox.setChecked(checked)
        return checkbox

    @property
    def selected_indices(self) -> tuple[int, ...]:
        return tuple(
            index
            for index, checkbox in enumerate(self._checkboxes)
            if checkbox.isChecked()
        )

    def _sync_validation(self) -> None:
        valid = bool(self.selected_indices)
        self._buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(valid)
        self._validation.setText(
            "" if valid else "Debe permanecer al menos un canal visible."
        )

    def accept(self) -> None:
        if not self.selected_indices:
            self._sync_validation()
            return
        super().accept()
