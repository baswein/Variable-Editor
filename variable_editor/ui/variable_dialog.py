"""Dialog for adding, editing, or overriding a static or expression-based variable."""

from __future__ import annotations

from qgis.core import (
    QgsExpressionContext,
    QgsExpressionContextGenerator,
    QgsVectorLayer,
)
from qgis.gui import QgsExpressionLineEdit
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from ..compat import is_deleted, qt_enum
from ..core.engine import VariableEngine
from ..core.scopes import ScopeKind, ScopeTarget
from .icons import info_banner_stylesheet, muted_text_color, status_colors


class _TargetContextGenerator(QgsExpressionContextGenerator):
    """Supplies the active target scope's QgsExpressionContext to QgsExpressionLineEdit."""

    def __init__(self, dialog: VariableEditDialog) -> None:
        super().__init__()
        self._dialog = dialog

    def createExpressionContext(self) -> QgsExpressionContext:
        if is_deleted(self._dialog):
            return QgsExpressionContext()
        return self._dialog.current_target().create_expression_context()


class VariableEditDialog(QDialog):
    """Create, edit, or override a QGIS variable at a chosen scope target."""

    def __init__(
        self,
        available_targets: list[ScopeTarget],
        initial_target: ScopeTarget,
        engine: VariableEngine,
        name: str = "",
        static_value: str = "",
        expression: str = "",
        lock_name: bool = False,
        override_note: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._targets = [t for t in available_targets if t.is_valid()]
        if not self._targets:
            self._targets = [initial_target]
        self._engine = engine
        self._lock_name = lock_name
        self._context_generator = _TargetContextGenerator(self)

        title = (
            "Override Variable"
            if lock_name and override_note
            else ("Edit Variable" if lock_name else "Add Variable")
        )
        self.setWindowTitle(title)
        self.setMinimumWidth(460)

        layout = QVBoxLayout(self)

        if override_note:
            note_lbl = QLabel(override_note)
            note_lbl.setWordWrap(True)
            note_lbl.setStyleSheet(info_banner_stylesheet())
            layout.addWidget(note_lbl)

        form = QFormLayout()
        form.setFieldGrowthPolicy(qt_enum(QFormLayout, "FieldGrowthPolicy", "ExpandingFieldsGrow"))

        # Target Level combo
        self.target_combo = QComboBox()
        selected_idx = 0
        for idx, tgt in enumerate(self._targets):
            self.target_combo.addItem(tgt.label(), tgt)
            if tgt.key() == initial_target.key():
                selected_idx = idx
        self.target_combo.setCurrentIndex(selected_idx)
        if lock_name and not override_note and len(self._targets) <= 1:
            self.target_combo.setEnabled(False)
        self.target_combo.currentIndexChanged.connect(self._on_target_changed)
        form.addRow("Target Level:", self.target_combo)

        # Variable Name
        self.name_edit = QLineEdit(name)
        self.name_edit.setPlaceholderText("e.g. map_subtitle")
        if lock_name:
            self.name_edit.setReadOnly(True)
        form.addRow("Variable Name:", self.name_edit)

        # Value mode radio buttons
        mode_widget = QWidget()
        mode_layout = QHBoxLayout(mode_widget)
        mode_layout.setContentsMargins(0, 0, 0, 0)
        self.static_radio = QRadioButton("Static Value")
        self.expr_radio = QRadioButton("Expression")
        self._mode_group = QButtonGroup(self)
        self._mode_group.addButton(self.static_radio)
        self._mode_group.addButton(self.expr_radio)
        mode_layout.addWidget(self.static_radio)
        mode_layout.addWidget(self.expr_radio)
        mode_layout.addStretch(1)
        form.addRow("Source:", mode_widget)

        # Static value field
        self.value_edit = QLineEdit(static_value)
        self.value_edit.setPlaceholderText("Enter static variable value")
        form.addRow("Value:", self.value_edit)

        # Native QGIS expression line edit (includes built-in builder button & validation)
        self.expr_edit = QgsExpressionLineEdit(self)
        self.expr_edit.registerExpressionContextGenerator(self._context_generator)
        self.expr_edit.setExpressionDialogTitle(f"Expression for {name or 'variable'}")
        if expression:
            self.expr_edit.setExpression(expression)
        self.expr_edit.expressionChanged.connect(self._update_preview)
        form.addRow("Expression:", self.expr_edit)

        # Live expression preview
        self.preview_label = QLabel("")
        self.preview_label.setWordWrap(True)
        self.preview_label.setTextInteractionFlags(
            qt_enum(Qt, "TextInteractionFlag", "TextSelectableByMouse")
        )
        form.addRow("Preview:", self.preview_label)

        layout.addLayout(form)

        # Dialog buttons
        self.button_box = QDialogButtonBox(
            qt_enum(QDialogButtonBox, "StandardButton", "Ok")
            | qt_enum(QDialogButtonBox, "StandardButton", "Cancel")
        )
        self.button_box.accepted.connect(self._on_accept)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)

        self.static_radio.toggled.connect(self._sync_mode_ui)
        self.expr_radio.toggled.connect(self._sync_mode_ui)

        if expression:
            self.expr_radio.setChecked(True)
        else:
            self.static_radio.setChecked(True)
        self._on_target_changed()
        self._sync_mode_ui()

    def current_target(self) -> ScopeTarget:
        tgt = self.target_combo.currentData()
        return tgt if isinstance(tgt, ScopeTarget) else self._targets[0]

    def variable_name(self) -> str:
        return self.name_edit.text().strip()

    def is_expression_mode(self) -> bool:
        return self.expr_radio.isChecked()

    def static_value(self) -> str:
        return self.value_edit.text()

    def expression_text(self) -> str:
        return self.expr_edit.expression().strip()

    def _on_target_changed(self) -> None:
        target = self.current_target()
        layer = (
            target.obj
            if target.kind == ScopeKind.LAYER and isinstance(target.obj, QgsVectorLayer)
            else None
        )
        self.expr_edit.setLayer(layer)
        self._update_preview()

    def _sync_mode_ui(self) -> None:
        is_expr = self.expr_radio.isChecked()
        self.value_edit.setEnabled(not is_expr)
        self.expr_edit.setEnabled(is_expr)
        self.preview_label.setVisible(is_expr)
        if is_expr:
            self._update_preview()

    def _update_preview(self) -> None:
        if not self.expr_radio.isChecked():
            return
        expr_text = self.expression_text()
        if not expr_text:
            self.preview_label.setStyleSheet(f"color: {muted_text_color().name()};")
            self.preview_label.setText("(enter an expression)")
            return
        ok, val, err = self._engine.evaluate_expression(self.current_target(), expr_text)
        if ok:
            fg, _ = status_colors("success")
            self.preview_label.setStyleSheet(f"color: {fg.name()};" if fg else "")
            display = val if val != "" else "(empty string)"
            self.preview_label.setText(display)
        else:
            fg, _ = status_colors("error")
            self.preview_label.setStyleSheet(f"color: {fg.name()};" if fg else "")
            self.preview_label.setText(f"Error: {err}")

    def _on_accept(self) -> None:
        name = self.variable_name()
        if not name:
            QMessageBox.warning(self, "Invalid Name", "Please enter a variable name.")
            self.name_edit.setFocus()
            return
        target = self.current_target()
        if target.is_valid():
            _, read_only = target.read_scope_variables()
            if name in read_only:
                QMessageBox.warning(
                    self,
                    "Read-Only Variable",
                    f"@{name} is a built-in read-only variable at {target.short_label()} "
                    "and cannot be overwritten at this level.",
                )
                self.name_edit.setFocus()
                return
        if self.is_expression_mode() and not self.expression_text():
            QMessageBox.warning(
                self,
                "Missing Expression",
                "Please enter an expression or switch to Static Value.",
            )
            self.expr_edit.setFocus()
            return
        self.accept()
