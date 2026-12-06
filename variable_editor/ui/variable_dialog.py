"""Dialog for adding, editing, or overriding a static or expression-based variable."""

from __future__ import annotations

from typing import Optional

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QFontDatabase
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
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from qgis.core import QgsVectorLayer
from qgis.gui import QgsExpressionBuilderDialog

from ..core.engine import VariableEngine
from ..core.scopes import ScopeKind, ScopeTarget
from .icons import EXPRESSION_SVG, theme_icon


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
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._targets = [t for t in available_targets if t.is_valid()]
        if not self._targets:
            self._targets = [initial_target]
        self._engine = engine
        self._lock_name = lock_name

        title = "Override Variable" if lock_name and override_note else (
            "Edit Variable" if lock_name else "Add Variable"
        )
        self.setWindowTitle(title)
        self.setMinimumWidth(460)

        layout = QVBoxLayout(self)

        if override_note:
            note_lbl = QLabel(override_note)
            note_lbl.setWordWrap(True)
            note_lbl.setStyleSheet(
                "QLabel { background: #eff6ff; color: #1e3a8a; border: 1px solid #bfdbfe; "
                "border-radius: 4px; padding: 6px 8px; }"
            )
            layout.addWidget(note_lbl)

        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        # Target Level combo
        self.target_combo = QComboBox()
        selected_idx = 0
        for idx, tgt in enumerate(self._targets):
            self.target_combo.addItem(tgt.label(), tgt)
            if tgt.key() == initial_target.key():
                selected_idx = idx
        self.target_combo.setCurrentIndex(selected_idx)
        self.target_combo.currentIndexChanged.connect(self._update_preview)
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

        # Expression field + Builder button
        expr_row = QWidget()
        expr_layout = QHBoxLayout(expr_row)
        expr_layout.setContentsMargins(0, 0, 0, 0)
        self.expr_edit = QLineEdit(expression)
        self.expr_edit.setPlaceholderText("e.g. 'Project: ' || @project_title")
        mono_font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        self.expr_edit.setFont(mono_font)
        self.expr_edit.textChanged.connect(self._update_preview)

        self.builder_btn = QToolButton()
        self.builder_btn.setIcon(theme_icon("mIconExpression.svg", EXPRESSION_SVG))
        self.builder_btn.setToolTip("Expression Dialog")
        self.builder_btn.clicked.connect(self._open_expression_builder)

        expr_layout.addWidget(self.expr_edit, 1)
        expr_layout.addWidget(self.builder_btn)
        form.addRow("Expression:", expr_row)

        # Live expression preview
        self.preview_label = QLabel("")
        self.preview_label.setWordWrap(True)
        self.preview_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        form.addRow("Preview:", self.preview_label)

        layout.addLayout(form)

        # Dialog buttons
        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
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
        self._sync_mode_ui()
        self._update_preview()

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
        return self.expr_edit.text().strip()

    def _sync_mode_ui(self) -> None:
        is_expr = self.expr_radio.isChecked()
        self.value_edit.setEnabled(not is_expr)
        self.expr_edit.setEnabled(is_expr)
        self.builder_btn.setEnabled(is_expr)
        self.preview_label.setVisible(is_expr)
        if is_expr:
            self._update_preview()

    def _update_preview(self) -> None:
        if not self.expr_radio.isChecked():
            return
        expr_text = self.expr_edit.text().strip()
        if not expr_text:
            self.preview_label.setStyleSheet("color: #6b7280;")
            self.preview_label.setText("(enter an expression)")
            return
        ok, val, err = self._engine.evaluate_expression(self.current_target(), expr_text)
        if ok:
            self.preview_label.setStyleSheet("color: #065f46;")
            display = val if val != "" else "(empty string)"
            self.preview_label.setText(display)
        else:
            self.preview_label.setStyleSheet("color: #b91c1c;")
            self.preview_label.setText(f"Error: {err}")

    def _open_expression_builder(self) -> None:
        target = self.current_target()
        layer = (
            target.obj
            if target.kind == ScopeKind.LAYER and isinstance(target.obj, QgsVectorLayer)
            else None
        )
        ctx = target.create_expression_context()
        dlg = QgsExpressionBuilderDialog(
            layer, self.expr_edit.text(), self, "generic", ctx
        )
        dlg.setWindowTitle(f"Expression for {self.variable_name() or 'variable'}")
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.expr_edit.setText(dlg.expressionText())

    def _on_accept(self) -> None:
        name = self.variable_name()
        if not name:
            QMessageBox.warning(
                self, "Invalid Name", "Please enter a variable name."
            )
            self.name_edit.setFocus()
            return
        if self.is_expression_mode() and not self.expression_text():
            QMessageBox.warning(
                self, "Missing Expression", "Please enter an expression or switch to Static Value."
            )
            self.expr_edit.setFocus()
            return
        self.accept()
