"""Dockable Variable Editor panel widget for Main QGIS and Layout Designer."""

from __future__ import annotations

from typing import Optional

from qgis.PyQt.QtCore import QModelIndex, QPoint, Qt, QTimer
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)
from qgis.core import (
    QgsLayout,
    QgsLayoutItem,
    QgsLayoutItemPage,
    QgsMapLayer,
    QgsProject,
    QgsSettings,
    QgsVectorLayer,
)

from ..compat import is_deleted
from ..core.engine import CheckStatus, VariableEngine, VariableEntry
from ..core.scopes import ScopeKind, ScopeTarget, build_scope_chain
from .icons import (
    CHANGED_SVG,
    EXPRESSION_SVG,
    OK_SVG,
    OVERRIDE_SVG,
    theme_icon,
)
from .variable_dialog import VariableEditDialog
from .variable_model import VariableFilterProxyModel, VariableTableModel

_AUTO_CHECK_SETTINGS_KEY = "plugins/variable_editor/auto_check"
_SHOW_BUILTIN_SETTINGS_KEY = "plugins/variable_editor/show_builtin"


class VariablePanelWidget(QWidget):
    """Unified variable editor panel supporting Main QGIS and Layout Designer modes."""

    def __init__(
        self,
        mode: str = "main",
        iface=None,
        designer=None,
        layout: Optional[QgsLayout] = None,
        project: Optional[QgsProject] = None,
        engine: Optional[VariableEngine] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        if mode not in ("main", "layout"):
            raise ValueError(f"Unsupported panel mode: {mode}")

        self.mode = mode
        self.iface = iface
        self.designer = designer
        self._layout = layout or (designer.layout() if designer is not None else None)
        self._project = project or (
            self._layout.project()
            if self._layout is not None and self._layout.project() is not None
            else QgsProject.instance()
        )
        self.engine = engine or VariableEngine()
        self._connected_layer: Optional[QgsMapLayer] = None
        self._block_target_signals = False
        self._is_cleaned_up = False

        self._check_timer = QTimer(self)
        self._check_timer.setSingleShot(True)
        self._check_timer.setInterval(250)
        self._check_timer.timeout.connect(self.check_expressions)

        self._build_ui()
        self._connect_signals()
        self._initialize_target_selection()
        self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())

    # ------------------------------------------------------------------
    # UI setup
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        # 1. Target level row
        level_row = QHBoxLayout()
        level_row.setSpacing(6)
        level_row.addWidget(QLabel("Level:"))

        self.level_combo = QComboBox()
        if self.mode == "main":
            self.level_combo.addItem("Global", ScopeKind.GLOBAL)
            self.level_combo.addItem("Project", ScopeKind.PROJECT)
            self.level_combo.addItem("Layer", ScopeKind.LAYER)
        else:
            self.level_combo.addItem("Global", ScopeKind.GLOBAL)
            self.level_combo.addItem("Project", ScopeKind.PROJECT)
            self.level_combo.addItem("Layout", ScopeKind.LAYOUT)
            self.level_combo.addItem("Layout Item", ScopeKind.LAYOUT_ITEM)
        self.level_combo.currentIndexChanged.connect(self._on_level_changed)
        level_row.addWidget(self.level_combo, 1)
        root.addLayout(level_row)

        # Contextual sub-target row (for Layer or Layout Item)
        self.subtarget_row_widget = QWidget()
        sub_row = QHBoxLayout(self.subtarget_row_widget)
        sub_row.setContentsMargins(0, 0, 0, 0)
        sub_row.setSpacing(6)
        self.subtarget_label = QLabel("Layer:" if self.mode == "main" else "Item:")
        self.subtarget_combo = QComboBox()
        self.subtarget_combo.currentIndexChanged.connect(self._on_subtarget_changed)
        self.follow_checkbox = QCheckBox(
            "Follow active" if self.mode == "main" else "Follow selection"
        )
        self.follow_checkbox.setChecked(True)
        self.follow_checkbox.toggled.connect(self._on_follow_toggled)
        sub_row.addWidget(self.subtarget_label)
        sub_row.addWidget(self.subtarget_combo, 1)
        sub_row.addWidget(self.follow_checkbox)
        root.addWidget(self.subtarget_row_widget)

        # 2. Filter & visibility toggles row
        filter_row = QHBoxLayout()
        filter_row.setSpacing(6)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Filter variables…")
        self.search_edit.setClearButtonEnabled(True)
        filter_row.addWidget(self.search_edit, 1)

        settings = QgsSettings()
        show_builtin_default = bool(
            settings.value(_SHOW_BUILTIN_SETTINGS_KEY, False, type=bool)
        )
        self.show_builtin_checkbox = QCheckBox("Built-in")
        self.show_builtin_checkbox.setToolTip(
            "Show read-only built-in QGIS variables so you can inspect or override them"
        )
        self.show_builtin_checkbox.setChecked(show_builtin_default)
        filter_row.addWidget(self.show_builtin_checkbox)

        self.only_target_checkbox = QCheckBox("This level")
        self.only_target_checkbox.setToolTip(
            "Show only variables explicitly defined at the selected target level"
        )
        filter_row.addWidget(self.only_target_checkbox)
        root.addLayout(filter_row)

        # 3. Variables table
        self.model = VariableTableModel(self)
        self.model.valueEdited.connect(self._on_inline_value_edited)
        self.proxy_model = VariableFilterProxyModel(self)
        self.proxy_model.setSourceModel(self.model)
        self.proxy_model.set_show_builtin(show_builtin_default)

        self.search_edit.textChanged.connect(self.proxy_model.set_search_text)
        self.show_builtin_checkbox.toggled.connect(self._on_show_builtin_toggled)
        self.only_target_checkbox.toggled.connect(
            self.proxy_model.set_only_target_level
        )

        self.table_view = QTableView()
        self.table_view.setModel(self.proxy_model)
        self.table_view.setAlternatingRowColors(True)
        self.table_view.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.table_view.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.table_view.setSortingEnabled(True)
        self.table_view.verticalHeader().setVisible(False)
        self.table_view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table_view.customContextMenuRequested.connect(self._on_context_menu)
        self.table_view.doubleClicked.connect(self._on_double_clicked)
        self.table_view.selectionModel().selectionChanged.connect(
            self._update_action_buttons
        )

        header = self.table_view.horizontalHeader()
        header.setSectionResizeMode(
            VariableTableModel.COL_NAME, QHeaderView.ResizeMode.Interactive
        )
        header.setSectionResizeMode(
            VariableTableModel.COL_VALUE, QHeaderView.ResizeMode.Stretch
        )
        header.setSectionResizeMode(
            VariableTableModel.COL_LEVEL, QHeaderView.ResizeMode.Interactive
        )
        header.setSectionResizeMode(
            VariableTableModel.COL_EXPRESSION, QHeaderView.ResizeMode.Interactive
        )
        header.setSectionResizeMode(
            VariableTableModel.COL_STATUS, QHeaderView.ResizeMode.ResizeToContents
        )
        self.table_view.setColumnWidth(VariableTableModel.COL_NAME, 120)
        self.table_view.setColumnWidth(VariableTableModel.COL_LEVEL, 120)
        self.table_view.setColumnWidth(VariableTableModel.COL_EXPRESSION, 120)
        root.addWidget(self.table_view, 1)

        # 4. CRUD & Override action buttons
        btn_row = QHBoxLayout()
        btn_row.setSpacing(4)

        self.add_btn = QPushButton("Add")
        self.add_btn.setIcon(theme_icon("symbologyAdd.svg"))
        self.add_btn.setToolTip("Add a new static or expression variable")
        self.add_btn.clicked.connect(self.add_variable_dialog)

        self.override_btn = QPushButton("Override")
        self.override_btn.setIcon(theme_icon("mActionArrowDown.svg", OVERRIDE_SVG))
        self.override_btn.setToolTip(
            "Override the selected inherited/built-in variable at the current target level"
        )
        self.override_btn.clicked.connect(self.override_selected_variable)

        self.edit_btn = QPushButton("Edit")
        self.edit_btn.setIcon(theme_icon("symbologyEdit.svg", EXPRESSION_SVG))
        self.edit_btn.setToolTip("Edit the selected variable or its expression")
        self.edit_btn.clicked.connect(self.edit_selected_variable)

        self.remove_btn = QPushButton("Remove")
        self.remove_btn.setIcon(theme_icon("symbologyRemove.svg"))
        self.remove_btn.setToolTip("Remove variable or revert override at target level")
        self.remove_btn.clicked.connect(self.remove_selected_variable)

        btn_row.addWidget(self.add_btn)
        btn_row.addWidget(self.override_btn)
        btn_row.addWidget(self.edit_btn)
        btn_row.addWidget(self.remove_btn)
        root.addLayout(btn_row)

        # 5. Expression Check & Refresh bar
        expr_bar = QHBoxLayout()
        expr_bar.setSpacing(6)

        self.status_label = QLabel("No expression variables")
        self.status_label.setWordWrap(True)
        expr_bar.addWidget(self.status_label, 1)

        auto_check_default = bool(
            settings.value(_AUTO_CHECK_SETTINGS_KEY, True, type=bool)
        )
        self.auto_check_checkbox = QCheckBox("Auto-check")
        self.auto_check_checkbox.setToolTip(
            "Automatically check expression variables when project, layers, or layout change"
        )
        self.auto_check_checkbox.setChecked(auto_check_default)
        self.auto_check_checkbox.toggled.connect(self._on_auto_check_toggled)
        expr_bar.addWidget(self.auto_check_checkbox)

        self.check_btn = QPushButton("Check")
        self.check_btn.setIcon(theme_icon("mIconExpression.svg", EXPRESSION_SVG))
        self.check_btn.setToolTip(
            "Evaluate expression variables and check if any values changed"
        )
        self.check_btn.clicked.connect(self.check_expressions)
        expr_bar.addWidget(self.check_btn)

        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.setIcon(theme_icon("mActionRefresh.svg", OK_SVG))
        self.refresh_btn.setToolTip(
            "Re-evaluate expression variables and update changed values"
        )
        self.refresh_btn.clicked.connect(self.refresh_expressions)
        expr_bar.addWidget(self.refresh_btn)

        root.addLayout(expr_bar)

    # ------------------------------------------------------------------
    # Signal wiring
    # ------------------------------------------------------------------

    def _connect_signals(self) -> None:
        if self._project is not None and not is_deleted(self._project):
            self._project.customVariablesChanged.connect(self._on_project_vars_changed)
            self._project.layersAdded.connect(self._on_layers_changed)
            self._project.layersRemoved.connect(self._on_layers_changed)

        if self.mode == "main" and self.iface is not None:
            try:
                self.iface.currentLayerChanged.connect(self._on_active_layer_changed)
            except Exception:
                pass

        if self.mode == "layout" and self._layout is not None and not is_deleted(self._layout):
            self._layout.variablesChanged.connect(self._on_layout_vars_changed)
            self._layout.selectionChanged.connect(self._on_layout_selection_changed)
            self._layout.changed.connect(self._schedule_auto_check)
            items_model = self._layout.itemsModel()
            if items_model is not None and not is_deleted(items_model):
                items_model.rowsInserted.connect(self._on_layout_items_changed)
                items_model.rowsRemoved.connect(self._on_layout_items_changed)
                items_model.dataChanged.connect(self._on_layout_items_changed)

    def cleanup(self) -> None:
        """Disconnect signals cleanly before unloading or closing."""
        if self._is_cleaned_up:
            return
        self._is_cleaned_up = True
        self._check_timer.stop()
        self._disconnect_layer_signals()

        if self._project is not None and not is_deleted(self._project):
            for sig, slot in (
                (self._project.customVariablesChanged, self._on_project_vars_changed),
                (self._project.layersAdded, self._on_layers_changed),
                (self._project.layersRemoved, self._on_layers_changed),
            ):
                try:
                    sig.disconnect(slot)
                except Exception:
                    pass

        if self.mode == "main" and self.iface is not None:
            try:
                self.iface.currentLayerChanged.disconnect(self._on_active_layer_changed)
            except Exception:
                pass

        if self.mode == "layout" and self._layout is not None and not is_deleted(self._layout):
            for sig, slot in (
                (self._layout.variablesChanged, self._on_layout_vars_changed),
                (self._layout.selectionChanged, self._on_layout_selection_changed),
                (self._layout.changed, self._schedule_auto_check),
            ):
                try:
                    sig.disconnect(slot)
                except Exception:
                    pass
            items_model = self._layout.itemsModel()
            if items_model is not None and not is_deleted(items_model):
                for sig, slot in (
                    (items_model.rowsInserted, self._on_layout_items_changed),
                    (items_model.rowsRemoved, self._on_layout_items_changed),
                    (items_model.dataChanged, self._on_layout_items_changed),
                ):
                    try:
                        sig.disconnect(slot)
                    except Exception:
                        pass

    def _connect_layer_signals(self, layer: Optional[QgsMapLayer]) -> None:
        if layer is self._connected_layer:
            return
        self._disconnect_layer_signals()
        if layer is None or is_deleted(layer):
            return
        self._connected_layer = layer
        try:
            layer.customPropertyChanged.connect(self._on_layer_data_changed)
        except Exception:
            pass
        if isinstance(layer, QgsVectorLayer):
            for sig_name in ("featureAdded", "featureDeleted", "attributeValueChanged"):
                sig = getattr(layer, sig_name, None)
                if sig is not None:
                    try:
                        sig.connect(self._schedule_auto_check)
                    except Exception:
                        pass

    def _disconnect_layer_signals(self) -> None:
        layer = self._connected_layer
        self._connected_layer = None
        if layer is None or is_deleted(layer):
            return
        try:
            layer.customPropertyChanged.disconnect(self._on_layer_data_changed)
        except Exception:
            pass
        if isinstance(layer, QgsVectorLayer):
            for sig_name in ("featureAdded", "featureDeleted", "attributeValueChanged"):
                sig = getattr(layer, sig_name, None)
                if sig is not None:
                    try:
                        sig.disconnect(self._schedule_auto_check)
                    except Exception:
                        pass

    # ------------------------------------------------------------------
    # Target resolution & sub-target population
    # ------------------------------------------------------------------

    def _initialize_target_selection(self) -> None:
        self._block_target_signals = True
        try:
            if self.mode == "main":
                self._populate_layers()
                idx = self.level_combo.findData(ScopeKind.PROJECT)
                if idx >= 0:
                    self.level_combo.setCurrentIndex(idx)
            else:
                self._populate_layout_items()
                selected_items = (
                    self._layout.selectedLayoutItems()
                    if self._layout is not None and not is_deleted(self._layout)
                    else []
                )
                target_kind = (
                    ScopeKind.LAYOUT_ITEM if selected_items else ScopeKind.LAYOUT
                )
                idx = self.level_combo.findData(target_kind)
                if idx >= 0:
                    self.level_combo.setCurrentIndex(idx)
        finally:
            self._block_target_signals = False
        self._update_subtarget_visibility()

    def _populate_layers(self, prefer_layer_id: Optional[str] = None) -> None:
        self._block_target_signals = True
        try:
            prev_id = prefer_layer_id
            if prev_id is None:
                cur = self.subtarget_combo.currentData()
                if isinstance(cur, QgsMapLayer) and not is_deleted(cur):
                    prev_id = cur.id()

            self.subtarget_combo.clear()
            layers = list(self._project.mapLayers().values()) if self._project else []
            layers.sort(key=lambda lyr: lyr.name().lower())
            target_idx = 0
            active = self.iface.activeLayer() if self.iface is not None else None
            active_id = active.id() if active is not None and not is_deleted(active) else None

            for idx, lyr in enumerate(layers):
                self.subtarget_combo.addItem(lyr.name(), lyr)
                if prev_id and lyr.id() == prev_id:
                    target_idx = idx
                elif prev_id is None and active_id and lyr.id() == active_id:
                    target_idx = idx

            if self.subtarget_combo.count() > 0:
                self.subtarget_combo.setCurrentIndex(target_idx)
        finally:
            self._block_target_signals = False

    def _populate_layout_items(self, prefer_uuid: Optional[str] = None) -> None:
        self._block_target_signals = True
        try:
            prev_uuid = prefer_uuid
            if prev_uuid is None:
                cur = self.subtarget_combo.currentData()
                if isinstance(cur, QgsLayoutItem) and not is_deleted(cur):
                    prev_uuid = cur.uuid()

            self.subtarget_combo.clear()
            if self._layout is None or is_deleted(self._layout):
                return

            items = [
                it
                for it in self._layout.items()
                if isinstance(it, QgsLayoutItem) and not isinstance(it, QgsLayoutItemPage)
            ]
            items.sort(key=lambda it: it.displayName().lower())

            selected = self._layout.selectedLayoutItems()
            selected_uuid = selected[0].uuid() if selected else None

            target_idx = 0
            for idx, item in enumerate(items):
                label = item.displayName()
                if item.id() and item.id() != label:
                    label = f"{label} ({item.id()})"
                self.subtarget_combo.addItem(label, item)
                if prev_uuid and item.uuid() == prev_uuid:
                    target_idx = idx
                elif prev_uuid is None and selected_uuid and item.uuid() == selected_uuid:
                    target_idx = idx

            if self.subtarget_combo.count() > 0:
                self.subtarget_combo.setCurrentIndex(target_idx)
        finally:
            self._block_target_signals = False

    def _update_subtarget_visibility(self) -> None:
        kind = self.current_scope_kind()
        needs_sub = kind in (ScopeKind.LAYER, ScopeKind.LAYOUT_ITEM)
        self.subtarget_row_widget.setVisible(needs_sub)

    def current_scope_kind(self) -> ScopeKind:
        data = self.level_combo.currentData()
        return data if isinstance(data, ScopeKind) else ScopeKind.PROJECT

    def set_scope_kind(self, kind: ScopeKind) -> None:
        idx = self.level_combo.findData(kind)
        if idx >= 0:
            self.level_combo.setCurrentIndex(idx)

    def current_target(self) -> ScopeTarget:
        kind = self.current_scope_kind()
        if kind == ScopeKind.GLOBAL:
            return ScopeTarget.global_scope()
        if kind == ScopeKind.PROJECT:
            return ScopeTarget.project_scope(self._project)
        if kind == ScopeKind.LAYER:
            lyr = self.subtarget_combo.currentData()
            if isinstance(lyr, QgsMapLayer) and not is_deleted(lyr):
                return ScopeTarget.layer_scope(lyr)
            return ScopeTarget(ScopeKind.LAYER, None)
        if kind == ScopeKind.LAYOUT:
            return ScopeTarget.layout_scope(self._layout)
        if kind == ScopeKind.LAYOUT_ITEM:
            item = self.subtarget_combo.currentData()
            if isinstance(item, QgsLayoutItem) and not is_deleted(item):
                return ScopeTarget.layout_item_scope(item)
            return ScopeTarget(ScopeKind.LAYOUT_ITEM, None)
        return ScopeTarget.project_scope(self._project)

    def available_writable_targets(self) -> list[ScopeTarget]:
        """Return all currently accessible scope targets in this panel."""
        targets = [
            ScopeTarget.global_scope(),
            ScopeTarget.project_scope(self._project),
        ]
        if self.mode == "main":
            lyr = self.subtarget_combo.currentData()
            if isinstance(lyr, QgsMapLayer) and not is_deleted(lyr):
                targets.append(ScopeTarget.layer_scope(lyr))
        else:
            if self._layout is not None and not is_deleted(self._layout):
                targets.append(ScopeTarget.layout_scope(self._layout))
            item = self.subtarget_combo.currentData()
            if isinstance(item, QgsLayoutItem) and not is_deleted(item):
                targets.append(ScopeTarget.layout_item_scope(item))
        return [t for t in targets if t.is_valid()]

    def _active_scope_chain(self) -> list[ScopeTarget]:
        target = self.current_target()
        if target.is_valid():
            return build_scope_chain(target, project=self._project)
        if self.mode == "layout" and self._layout is not None and not is_deleted(self._layout):
            return build_scope_chain(
                ScopeTarget.layout_scope(self._layout), project=self._project
            )
        return build_scope_chain(
            ScopeTarget.project_scope(self._project), project=self._project
        )

    # ------------------------------------------------------------------
    # Event handlers
    # ------------------------------------------------------------------

    def _on_level_changed(self) -> None:
        if self._block_target_signals:
            return
        self._update_subtarget_visibility()
        if self.current_scope_kind() == ScopeKind.LAYER:
            self._populate_layers()
            lyr = self.subtarget_combo.currentData()
            self._connect_layer_signals(lyr if isinstance(lyr, QgsMapLayer) else None)
        elif self.current_scope_kind() == ScopeKind.LAYOUT_ITEM:
            self._populate_layout_items()
        self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())

    def _on_subtarget_changed(self) -> None:
        if self._block_target_signals:
            return
        if self.current_scope_kind() == ScopeKind.LAYER:
            lyr = self.subtarget_combo.currentData()
            self._connect_layer_signals(lyr if isinstance(lyr, QgsMapLayer) else None)
        self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())

    def _on_follow_toggled(self, checked: bool) -> None:
        if not checked:
            return
        if self.mode == "main" and self.iface is not None:
            self._on_active_layer_changed(self.iface.activeLayer())
        elif self.mode == "layout":
            self._on_layout_selection_changed()

    def _on_active_layer_changed(self, layer: Optional[QgsMapLayer]) -> None:
        if not self.follow_checkbox.isChecked():
            return
        if layer is not None and not is_deleted(layer):
            self._populate_layers(prefer_layer_id=layer.id())
            if self.current_scope_kind() == ScopeKind.LAYER:
                self._connect_layer_signals(layer)
                self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())

    def _on_layers_changed(self, *_args) -> None:
        self._populate_layers()
        if self.current_scope_kind() == ScopeKind.LAYER:
            lyr = self.subtarget_combo.currentData()
            self._connect_layer_signals(lyr if isinstance(lyr, QgsMapLayer) else None)
        self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())

    def _on_layout_selection_changed(self) -> None:
        if self._layout is None or is_deleted(self._layout):
            return
        if not self.follow_checkbox.isChecked():
            return
        selected = self._layout.selectedLayoutItems()
        if selected:
            self._populate_layout_items(prefer_uuid=selected[0].uuid())
            if self.current_scope_kind() == ScopeKind.LAYOUT_ITEM:
                self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())

    def _on_layout_items_changed(self, *_args) -> None:
        self._populate_layout_items()
        if self.current_scope_kind() == ScopeKind.LAYOUT_ITEM:
            self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())

    def _on_project_vars_changed(self) -> None:
        self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())

    def _on_layout_vars_changed(self) -> None:
        self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())

    def _on_layer_data_changed(self, key: str = "") -> None:
        if key in ("variableNames", "variableValues", "variable_editor/expressions", ""):
            self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())

    def _on_show_builtin_toggled(self, checked: bool) -> None:
        QgsSettings().setValue(_SHOW_BUILTIN_SETTINGS_KEY, bool(checked))
        self.proxy_model.set_show_builtin(checked)

    def _on_auto_check_toggled(self, checked: bool) -> None:
        QgsSettings().setValue(_AUTO_CHECK_SETTINGS_KEY, bool(checked))
        if checked:
            self.check_expressions()

    def _schedule_auto_check(self, *_args) -> None:
        if self.auto_check_checkbox.isChecked() and not self._is_cleaned_up:
            self._check_timer.start()

    # ------------------------------------------------------------------
    # Data loading, checking & refreshing
    # ------------------------------------------------------------------

    def reload_variables(self, auto_check: bool = False) -> None:
        target = self.current_target()
        if not target.is_valid():
            self.model.set_entries([])
            self._update_status_bar([])
            self._update_action_buttons()
            return

        selected_name = self._selected_entry_name()
        entries = self.engine.list_variables(
            target, project=self._project, check_now=auto_check
        )
        self.model.set_entries(entries)
        if selected_name:
            self._reselect_by_name(selected_name)
        self._update_status_bar(entries)
        self._update_action_buttons()

    def check_expressions(self) -> None:
        """Evaluate all expression variables in the active chain and highlight changes."""
        chain = self._active_scope_chain()
        self.engine.check_expressions(chain)
        self.reload_variables(auto_check=False)

    def refresh_expressions(self) -> None:
        """Re-evaluate and write updated values for expression variables."""
        chain = self._active_scope_chain()
        summary = self.engine.refresh_expressions(chain)
        self.reload_variables(auto_check=False)

        # Trigger visual redraw of layouts / map canvas when values updated
        if summary.updated_count > 0:
            if self._layout is not None and not is_deleted(self._layout):
                self._layout.refresh()
            if self.iface is not None and self.iface.mapCanvas() is not None:
                self.iface.mapCanvas().refreshAllLayers()

        if summary.error_count > 0:
            first_scope, first_name, first_err = summary.errors[0]
            self.status_label.setStyleSheet("color: #b91c1c;")
            self.status_label.setText(
                f"Updated {summary.updated_count}; {summary.error_count} error(s) "
                f"({first_scope} @{first_name}: {first_err})"
            )
        elif summary.updated_count > 0:
            names = ", ".join(f"@{name}" for _, name, _, _ in summary.updated[:3])
            if summary.updated_count > 3:
                names += f" +{summary.updated_count - 3} more"
            self.status_label.setStyleSheet("color: #065f46;")
            self.status_label.setText(
                f"Refreshed {summary.updated_count} variable(s): {names}"
            )

    def _update_status_bar(self, entries: list[VariableEntry]) -> None:
        expr_entries = [e for e in entries if e.is_expression]
        changed = [e for e in expr_entries if e.check_status == CheckStatus.CHANGED]
        errors = [e for e in expr_entries if e.check_status == CheckStatus.ERROR]

        self.check_btn.setEnabled(bool(expr_entries))
        self.refresh_btn.setEnabled(bool(expr_entries))

        if changed:
            self.refresh_btn.setText(f"Refresh ({len(changed)})")
            self.refresh_btn.setIcon(theme_icon("mIconWarning.svg", CHANGED_SVG))
            self.refresh_btn.setStyleSheet(
                "QPushButton { background-color: #fef3c7; color: #92400e; "
                "border: 1px solid #f59e0b; font-weight: bold; padding: 3px 8px; }"
            )
            self.status_label.setStyleSheet("color: #b45309; font-weight: bold;")
            self.status_label.setText(
                f"{len(changed)} expression variable(s) changed"
            )
        elif errors:
            self.refresh_btn.setText("Refresh")
            self.refresh_btn.setIcon(theme_icon("mActionRefresh.svg", OK_SVG))
            self.refresh_btn.setStyleSheet("")
            self.status_label.setStyleSheet("color: #b91c1c;")
            self.status_label.setText(f"{len(errors)} expression error(s)")
        elif expr_entries:
            self.refresh_btn.setText("Refresh")
            self.refresh_btn.setIcon(theme_icon("mActionRefresh.svg", OK_SVG))
            self.refresh_btn.setStyleSheet("")
            unchecked = sum(
                1 for e in expr_entries if e.check_status == CheckStatus.UNCHECKED
            )
            self.status_label.setStyleSheet("color: #4b5563;")
            if unchecked:
                self.status_label.setText(
                    f"{len(expr_entries)} expression variable(s) ({unchecked} unchecked)"
                )
            else:
                self.status_label.setText(
                    f"{len(expr_entries)} expression variable(s) up to date"
                )
        else:
            self.refresh_btn.setText("Refresh")
            self.refresh_btn.setIcon(theme_icon("mActionRefresh.svg", OK_SVG))
            self.refresh_btn.setStyleSheet("")
            self.status_label.setStyleSheet("color: #6b7280;")
            self.status_label.setText("No expression variables")

    # ------------------------------------------------------------------
    # Selection & CRUD actions
    # ------------------------------------------------------------------

    def _selected_entry(self) -> Optional[VariableEntry]:
        sel = self.table_view.selectionModel().selectedRows()
        if not sel:
            return None
        source_idx = self.proxy_model.mapToSource(sel[0])
        return self.model.entry_at(source_idx.row())

    def _selected_entry_name(self) -> Optional[str]:
        entry = self._selected_entry()
        return entry.name if entry is not None else None

    def _reselect_by_name(self, name: str) -> None:
        for row in range(self.proxy_model.rowCount()):
            proxy_idx = self.proxy_model.index(row, VariableTableModel.COL_NAME)
            src_idx = self.proxy_model.mapToSource(proxy_idx)
            entry = self.model.entry_at(src_idx.row())
            if entry is not None and entry.name == name:
                self.table_view.selectRow(row)
                return

    def _update_action_buttons(self) -> None:
        target_valid = self.current_target().is_valid()
        self.add_btn.setEnabled(target_valid)

        entry = self._selected_entry()
        if not target_valid or entry is None:
            self.override_btn.setEnabled(False)
            self.edit_btn.setEnabled(False)
            self.remove_btn.setEnabled(False)
            self.remove_btn.setText("Remove")
            return

        self.override_btn.setEnabled(not entry.defined_in_target)
        self.edit_btn.setEnabled(True)
        self.remove_btn.setEnabled(entry.defined_in_target)
        if entry.overrides_parent:
            self.remove_btn.setText("Revert")
            self.remove_btn.setIcon(theme_icon("mActionUndo.svg"))
        else:
            self.remove_btn.setText("Remove")
            self.remove_btn.setIcon(theme_icon("symbologyRemove.svg"))

    def _on_inline_value_edited(self, name: str, new_value: str) -> None:
        target = self.current_target()
        if not target.is_valid():
            return
        self.engine.set_static_variable(target, name, new_value)
        self._trigger_canvas_or_layout_refresh(target)
        self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())

    def _on_double_clicked(self, index: QModelIndex) -> None:
        if not index.isValid():
            return
        source_idx = self.proxy_model.mapToSource(index)
        entry = self.model.entry_at(source_idx.row())
        if entry is None:
            return
        # Allow inline editor on static target Value column
        if (
            source_idx.column() == VariableTableModel.COL_VALUE
            and entry.defined_in_target
            and not entry.is_read_only
            and not entry.is_expression
        ):
            return
        if entry.defined_in_target:
            self.edit_selected_variable()
        else:
            self.override_selected_variable()

    def add_variable_dialog(self) -> None:
        target = self.current_target()
        targets = self.available_writable_targets()
        if not target.is_valid() and targets:
            target = targets[0]
        if not target.is_valid():
            return

        dlg = VariableEditDialog(
            available_targets=targets,
            initial_target=target,
            engine=self.engine,
            parent=self,
        )
        if dlg.exec() == dlg.DialogCode.Accepted:
            self._apply_dialog_result(dlg)

    def override_selected_variable(
        self, override_target: Optional[ScopeTarget] = None
    ) -> None:
        entry = self._selected_entry()
        if entry is None:
            return
        target = override_target or self.current_target()
        targets = self.available_writable_targets()
        if not target.is_valid():
            return

        note = (
            f"Creating an override for @{entry.name} "
            f"(currently defined at {entry.effective_scope_label} = "
            f"{entry.effective_value or '(empty)'})."
        )
        dlg = VariableEditDialog(
            available_targets=targets,
            initial_target=target,
            engine=self.engine,
            name=entry.name,
            static_value=entry.effective_value,
            expression=entry.expression or "",
            lock_name=True,
            override_note=note,
            parent=self,
        )
        if dlg.exec() == dlg.DialogCode.Accepted:
            self._apply_dialog_result(dlg)

    def edit_selected_variable(self) -> None:
        entry = self._selected_entry()
        if entry is None:
            return
        if not entry.defined_in_target:
            self.override_selected_variable()
            return

        target = self.current_target()
        targets = self.available_writable_targets()
        dlg = VariableEditDialog(
            available_targets=targets,
            initial_target=target,
            engine=self.engine,
            name=entry.name,
            static_value=entry.effective_value,
            expression=entry.target_expression or "",
            lock_name=True,
            parent=self,
        )
        if dlg.exec() == dlg.DialogCode.Accepted:
            self._apply_dialog_result(dlg)

    def _apply_dialog_result(self, dlg: VariableEditDialog) -> None:
        chosen_target = dlg.current_target()
        name = dlg.variable_name()
        if dlg.is_expression_mode():
            ok, _val, err = self.engine.set_expression_variable(
                chosen_target, name, dlg.expression_text()
            )
            if not ok and err:
                QMessageBox.warning(
                    self,
                    "Expression Error",
                    f"Saved expression for @{name}, but evaluation failed:\n{err}",
                )
        else:
            self.engine.set_static_variable(chosen_target, name, dlg.static_value())

        self._switch_to_target_if_needed(chosen_target)
        self._trigger_canvas_or_layout_refresh(chosen_target)
        self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())
        self._reselect_by_name(name)

    def _switch_to_target_if_needed(self, chosen_target: ScopeTarget) -> None:
        cur = self.current_target()
        if cur.key() == chosen_target.key():
            return
        self._block_target_signals = True
        try:
            idx = self.level_combo.findData(chosen_target.kind)
            if idx >= 0:
                self.level_combo.setCurrentIndex(idx)
            self._update_subtarget_visibility()
            if chosen_target.kind == ScopeKind.LAYER:
                self._populate_layers(prefer_layer_id=chosen_target.obj.id())
            elif chosen_target.kind == ScopeKind.LAYOUT_ITEM:
                self._populate_layout_items(prefer_uuid=chosen_target.obj.uuid())
        finally:
            self._block_target_signals = False

    def remove_selected_variable(self) -> None:
        entry = self._selected_entry()
        target = self.current_target()
        if entry is None or not entry.defined_in_target or not target.is_valid():
            return
        self.engine.remove_variable(target, entry.name)
        self._trigger_canvas_or_layout_refresh(target)
        self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())

    def _refresh_single_variable(self, entry: VariableEntry) -> None:
        chain = self._active_scope_chain()
        matching = [t for t in chain if t.key() == entry.effective_scope_key]
        if not matching:
            return
        self.engine.refresh_expressions(
            matching, only_keys={(entry.effective_scope_key, entry.name)}
        )
        self._trigger_canvas_or_layout_refresh(matching[0])
        self.reload_variables(auto_check=False)

    def _trigger_canvas_or_layout_refresh(self, target: ScopeTarget) -> None:
        if target.kind in (ScopeKind.LAYOUT, ScopeKind.LAYOUT_ITEM):
            if self._layout is not None and not is_deleted(self._layout):
                self._layout.refresh()
        elif self.iface is not None and self.iface.mapCanvas() is not None:
            self.iface.mapCanvas().refreshAllLayers()

    # ------------------------------------------------------------------
    # Context menu
    # ------------------------------------------------------------------

    def _on_context_menu(self, pos: QPoint) -> None:
        index = self.table_view.indexAt(pos)
        if not index.isValid():
            return
        self.table_view.selectRow(index.row())
        entry = self._selected_entry()
        if entry is None:
            return

        menu = QMenu(self)
        target = self.current_target()
        writable_targets = self.available_writable_targets()

        if entry.defined_in_target:
            edit_act = menu.addAction(
                theme_icon("symbologyEdit.svg", EXPRESSION_SVG), "Edit / Expression…"
            )
            edit_act.triggered.connect(self.edit_selected_variable)

            if entry.is_expression:
                ref_act = menu.addAction(
                    theme_icon("mActionRefresh.svg", OK_SVG), "Refresh Value"
                )
                ref_act.triggered.connect(lambda: self._refresh_single_variable(entry))

            rem_label = "Revert Override" if entry.overrides_parent else "Delete Variable"
            rem_icon = (
                theme_icon("mActionUndo.svg")
                if entry.overrides_parent
                else theme_icon("symbologyRemove.svg")
            )
            rem_act = menu.addAction(rem_icon, rem_label)
            rem_act.triggered.connect(self.remove_selected_variable)
        else:
            if target.is_valid():
                ovr_act = menu.addAction(
                    theme_icon("mActionArrowDown.svg", OVERRIDE_SVG),
                    f"Override at {target.short_label()}…",
                )
                ovr_act.triggered.connect(lambda: self.override_selected_variable(target))

        if writable_targets:
            sub_menu = menu.addMenu(
                theme_icon("mActionArrowDown.svg", OVERRIDE_SVG), "Override at Level"
            )
            for wt in writable_targets:
                act = sub_menu.addAction(wt.label())
                act.triggered.connect(
                    lambda _checked=False, t=wt: self.override_selected_variable(t)
                )

        menu.addSeparator()
        copy_name = menu.addAction(
            theme_icon("mActionEditCopy.svg"), f"Copy @{entry.name}"
        )
        copy_name.triggered.connect(
            lambda: QApplication.clipboard().setText(f"@{entry.name}")
        )
        copy_val = menu.addAction(theme_icon("mActionEditCopy.svg"), "Copy Value")
        copy_val.triggered.connect(
            lambda: QApplication.clipboard().setText(entry.effective_value)
        )

        menu.exec(self.table_view.viewport().mapToGlobal(pos))
