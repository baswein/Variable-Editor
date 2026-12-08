"""Dockable Variable Editor panel widget with expandable per-level groups."""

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
    QTreeView,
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
from ..core.engine import (
    CheckStatus,
    ScopeGroup,
    ScopedVariableEntry,
    VariableEngine,
)
from ..core.scopes import ScopeKind, ScopeTarget
from .icons import (
    CHANGED_SVG,
    EXPRESSION_SVG,
    OK_SVG,
    OVERRIDE_SVG,
    theme_icon,
)
from .variable_dialog import VariableEditDialog
from .variable_model import VariableTreeFilterProxyModel, VariableTreeModel

_AUTO_CHECK_SETTINGS_KEY = "plugins/variable_editor/auto_check"
_SHOW_BUILTIN_SETTINGS_KEY = "plugins/variable_editor/show_builtin"


class VariablePanelWidget(QWidget):
    """Unified variable editor panel with expandable scope groups."""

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
        self._block_expand_tracking = False
        self._expanded_keys: dict[str, bool] = {}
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

        # 1. Contextual sub-target row (active Layer in main mode, Item in layout mode)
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

        self.only_changed_checkbox = QCheckBox("Only changed")
        self.only_changed_checkbox.setToolTip(
            "Show only expression variables whose value has changed"
        )
        filter_row.addWidget(self.only_changed_checkbox)
        root.addLayout(filter_row)

        # 3. Expandable per-level Tree View
        self.model = VariableTreeModel(self)
        self.model.valueEdited.connect(self._on_inline_value_edited)
        self.proxy_model = VariableTreeFilterProxyModel(self)
        self.proxy_model.setSourceModel(self.model)
        self.proxy_model.set_show_builtin(show_builtin_default)

        self.search_edit.textChanged.connect(self._on_filter_changed)
        self.show_builtin_checkbox.toggled.connect(self._on_show_builtin_toggled)
        self.only_changed_checkbox.toggled.connect(self._on_only_changed_toggled)

        self.tree_view = QTreeView()
        self.tree_view.setModel(self.proxy_model)
        self.tree_view.setAlternatingRowColors(True)
        self.tree_view.setUniformRowHeights(True)
        self.tree_view.setAnimated(True)
        self.tree_view.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.tree_view.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.tree_view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree_view.customContextMenuRequested.connect(self._on_context_menu)
        self.tree_view.doubleClicked.connect(self._on_double_clicked)
        self.tree_view.expanded.connect(self._on_group_expanded)
        self.tree_view.collapsed.connect(self._on_group_collapsed)
        self.tree_view.selectionModel().selectionChanged.connect(
            self._update_action_buttons
        )

        header = self.tree_view.header()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        self.tree_view.setColumnWidth(VariableTreeModel.COL_NAME, 150)
        self.tree_view.setColumnWidth(VariableTreeModel.COL_VALUE, 140)
        self.tree_view.setColumnWidth(VariableTreeModel.COL_EXPRESSION, 120)
        self.tree_view.setColumnWidth(VariableTreeModel.COL_STATUS, 110)
        root.addWidget(self.tree_view, 1)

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
            "Override the selected variable at a narrower scope level"
        )
        self.override_btn.clicked.connect(self.override_selected_variable)

        self.edit_btn = QPushButton("Edit")
        self.edit_btn.setIcon(theme_icon("symbologyEdit.svg", EXPRESSION_SVG))
        self.edit_btn.setToolTip("Edit the selected variable or its expression")
        self.edit_btn.clicked.connect(self.edit_selected_variable)

        self.remove_btn = QPushButton("Remove")
        self.remove_btn.setIcon(theme_icon("symbologyRemove.svg"))
        self.remove_btn.setToolTip("Remove selected variable(s) or revert override")
        self.remove_btn.clicked.connect(self.remove_selected_variables)

        btn_row.addWidget(self.add_btn)
        btn_row.addWidget(self.override_btn)
        btn_row.addWidget(self.edit_btn)
        btn_row.addWidget(self.remove_btn)
        root.addLayout(btn_row)

        # 5. Expression Check & Refresh bar (status + Auto-check + Check + Refresh Selected + Refresh All)
        status_row = QHBoxLayout()
        status_row.setSpacing(6)
        self.status_label = QLabel("No expression variables")
        self.status_label.setWordWrap(True)
        status_row.addWidget(self.status_label, 1)

        auto_check_default = bool(
            settings.value(_AUTO_CHECK_SETTINGS_KEY, True, type=bool)
        )
        self.auto_check_checkbox = QCheckBox("Auto-check")
        self.auto_check_checkbox.setToolTip(
            "Automatically check expression variables when project, layers, or layout change"
        )
        self.auto_check_checkbox.setChecked(auto_check_default)
        self.auto_check_checkbox.toggled.connect(self._on_auto_check_toggled)
        status_row.addWidget(self.auto_check_checkbox)
        root.addLayout(status_row)

        expr_bar = QHBoxLayout()
        expr_bar.setSpacing(4)

        self.check_btn = QPushButton("Check")
        self.check_btn.setIcon(theme_icon("mIconExpression.svg", EXPRESSION_SVG))
        self.check_btn.setToolTip(
            "Evaluate expression variables across all levels and flag changes"
        )
        self.check_btn.clicked.connect(self.check_expressions)

        self.refresh_selected_btn = QPushButton("Refresh Selected")
        self.refresh_selected_btn.setIcon(theme_icon("mActionRefresh.svg", OK_SVG))
        self.refresh_selected_btn.setToolTip(
            "Re-evaluate and update only the selected expression variable(s) or level"
        )
        self.refresh_selected_btn.clicked.connect(self.refresh_selected_expressions)

        self.refresh_all_btn = QPushButton("Refresh All")
        self.refresh_all_btn.setIcon(theme_icon("mActionRefresh.svg", OK_SVG))
        self.refresh_all_btn.setToolTip(
            "Re-evaluate and update all expression variables across all levels"
        )
        self.refresh_all_btn.clicked.connect(self.refresh_all_expressions)

        expr_bar.addWidget(self.check_btn)
        expr_bar.addWidget(self.refresh_selected_btn)
        expr_bar.addWidget(self.refresh_all_btn)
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
    # Scope target & sub-target population
    # ------------------------------------------------------------------

    def _initialize_target_selection(self) -> None:
        self._block_target_signals = True
        try:
            if self.mode == "main":
                self._populate_layers()
                lyr = self.subtarget_combo.currentData()
                self._connect_layer_signals(lyr if isinstance(lyr, QgsMapLayer) else None)
            else:
                self._populate_layout_items()
        finally:
            self._block_target_signals = False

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
            active_id = (
                active.id() if active is not None and not is_deleted(active) else None
            )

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

    def available_writable_targets(self) -> list[ScopeTarget]:
        """Return visible writable ScopeTargets ordered broadest -> narrowest."""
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

    def select_layer(self, layer_id: str) -> None:
        """Programmatically select a Layer sub-target by layer ID."""
        for idx in range(self.subtarget_combo.count()):
            lyr = self.subtarget_combo.itemData(idx)
            if isinstance(lyr, QgsMapLayer) and lyr.id() == layer_id:
                self.subtarget_combo.setCurrentIndex(idx)
                return

    def select_layout_item(self, item_uuid: str) -> None:
        """Programmatically select a Layout Item sub-target by UUID."""
        for idx in range(self.subtarget_combo.count()):
            item = self.subtarget_combo.itemData(idx)
            if isinstance(item, QgsLayoutItem) and item.uuid() == item_uuid:
                self.subtarget_combo.setCurrentIndex(idx)
                return

    def _default_target_for_add(self) -> ScopeTarget:
        """Choose default target based on selection, falling back to narrowest level."""
        selected_groups = self._selected_groups()
        if selected_groups:
            return selected_groups[0].scope
        selected_vars = self._selected_variables()
        if selected_vars:
            return selected_vars[0].scope
        targets = self.available_writable_targets()
        return targets[-1] if targets else ScopeTarget.project_scope(self._project)

    def _default_override_target(self, entry: ScopedVariableEntry) -> ScopeTarget:
        """Pick the narrowest writable scope narrower than `entry.scope` (or narrowest)."""
        targets = self.available_writable_targets()
        narrower = [t for t in targets if t.kind.rank > entry.scope.kind.rank]
        if narrower:
            return narrower[-1]
        return targets[-1] if targets else ScopeTarget.project_scope(self._project)

    # ------------------------------------------------------------------
    # Event handlers
    # ------------------------------------------------------------------

    def _on_subtarget_changed(self) -> None:
        if self._block_target_signals:
            return
        if self.mode == "main":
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
            self._connect_layer_signals(layer)
            self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())

    def _on_layers_changed(self, *_args) -> None:
        self._populate_layers()
        if self.mode == "main":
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
            self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())

    def _on_layout_items_changed(self, *_args) -> None:
        self._populate_layout_items()
        self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())

    def _on_project_vars_changed(self) -> None:
        self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())

    def _on_layout_vars_changed(self) -> None:
        self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())

    def _on_layer_data_changed(self, key: str = "") -> None:
        if key in ("variableNames", "variableValues", "variable_editor/expressions", ""):
            self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())

    def _on_filter_changed(self, text: str) -> None:
        self.proxy_model.set_search_text(text)
        self._apply_expansion_state()

    def _on_show_builtin_toggled(self, checked: bool) -> None:
        QgsSettings().setValue(_SHOW_BUILTIN_SETTINGS_KEY, bool(checked))
        self.proxy_model.set_show_builtin(checked)
        self._apply_expansion_state()

    def _on_only_changed_toggled(self, checked: bool) -> None:
        self.proxy_model.set_only_changed(checked)
        self._apply_expansion_state()

    def _on_auto_check_toggled(self, checked: bool) -> None:
        QgsSettings().setValue(_AUTO_CHECK_SETTINGS_KEY, bool(checked))
        if checked:
            self.check_expressions()

    def _schedule_auto_check(self, *_args) -> None:
        if self.auto_check_checkbox.isChecked() and not self._is_cleaned_up:
            self._check_timer.start()

    def _on_group_expanded(self, proxy_index: QModelIndex) -> None:
        if self._block_expand_tracking:
            return
        src_idx = self.proxy_model.mapToSource(proxy_index)
        group = self.model.group_at_index(src_idx)
        if group is not None:
            self._expanded_keys[group.key] = True

    def _on_group_collapsed(self, proxy_index: QModelIndex) -> None:
        if self._block_expand_tracking:
            return
        src_idx = self.proxy_model.mapToSource(proxy_index)
        group = self.model.group_at_index(src_idx)
        if group is not None:
            self._expanded_keys[group.key] = False

    # ------------------------------------------------------------------
    # Data loading, expansion, checking & refreshing
    # ------------------------------------------------------------------

    def reload_variables(self, auto_check: bool = False) -> None:
        targets = self.available_writable_targets()
        if not targets:
            self.model.set_groups([])
            self._update_status_bar([])
            self._update_action_buttons()
            return

        prev_selection = self._capture_selection_keys()
        groups = self.engine.list_scope_groups(
            targets, check_now=auto_check, narrowest_first=True
        )
        self.model.set_groups(groups)
        self._apply_expansion_state()
        self._restore_selection_keys(prev_selection)
        self._update_status_bar(groups)
        self._update_action_buttons()

    def _apply_expansion_state(self) -> None:
        self._block_expand_tracking = True
        try:
            filtering = bool(
                self.search_edit.text().strip()
                or self.only_changed_checkbox.isChecked()
            )
            for row in range(self.proxy_model.rowCount()):
                proxy_idx = self.proxy_model.index(row, 0)
                src_idx = self.proxy_model.mapToSource(proxy_idx)
                group = self.model.group_at_index(src_idx)
                if group is None:
                    continue
                if filtering or group.changed_count > 0 or group.error_count > 0:
                    should_expand = True
                else:
                    should_expand = self._expanded_keys.get(group.key, True)
                self.tree_view.setExpanded(proxy_idx, should_expand)
        finally:
            self._block_expand_tracking = False

    def check_expressions(self) -> None:
        """Evaluate all expression variables across all levels and flag changes."""
        targets = self.available_writable_targets()
        self.engine.check_expressions(targets)
        self.reload_variables(auto_check=False)

    def refresh_all_expressions(self) -> None:
        """Re-evaluate and update all expression variables top-down."""
        targets = self.available_writable_targets()
        summary = self.engine.refresh_expressions(targets)
        self._after_refresh(summary)

    def refresh_selected_expressions(self) -> None:
        """Re-evaluate and update only the selected expression variable(s) or level(s)."""
        targets = self.available_writable_targets()
        only_keys = self._selected_refresh_keys()
        if not only_keys:
            return
        summary = self.engine.refresh_expressions(targets, only_keys=only_keys)
        self._after_refresh(summary)

    def _after_refresh(self, summary) -> None:
        self.reload_variables(auto_check=False)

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

    def _update_status_bar(self, groups: list[ScopeGroup]) -> None:
        total_expr = sum(g.expression_count for g in groups)
        total_changed = sum(g.changed_count for g in groups)
        total_errors = sum(g.error_count for g in groups)
        total_unchecked = sum(g.unchecked_count for g in groups)

        self.check_btn.setEnabled(total_expr > 0)
        self.refresh_all_btn.setEnabled(total_expr > 0)

        if total_changed > 0:
            self.refresh_all_btn.setText(f"Refresh All ({total_changed})")
            self.refresh_all_btn.setIcon(theme_icon("mIconWarning.svg", CHANGED_SVG))
            self.refresh_all_btn.setStyleSheet(
                "QPushButton { background-color: #fef3c7; color: #92400e; "
                "border: 1px solid #f59e0b; font-weight: bold; padding: 3px 8px; }"
            )
            self.status_label.setStyleSheet("color: #b45309; font-weight: bold;")
            self.status_label.setText(
                f"{total_changed} expression variable(s) need refresh"
            )
        elif total_errors > 0:
            self.refresh_all_btn.setText("Refresh All")
            self.refresh_all_btn.setIcon(theme_icon("mActionRefresh.svg", OK_SVG))
            self.refresh_all_btn.setStyleSheet("")
            self.status_label.setStyleSheet("color: #b91c1c;")
            self.status_label.setText(f"{total_errors} expression error(s)")
        elif total_expr > 0:
            self.refresh_all_btn.setText("Refresh All")
            self.refresh_all_btn.setIcon(theme_icon("mActionRefresh.svg", OK_SVG))
            self.refresh_all_btn.setStyleSheet("")
            self.status_label.setStyleSheet("color: #4b5563;")
            if total_unchecked:
                self.status_label.setText(
                    f"{total_expr} expression variable(s) ({total_unchecked} unchecked)"
                )
            else:
                self.status_label.setText(
                    f"{total_expr} expression variable(s) up to date"
                )
        else:
            self.refresh_all_btn.setText("Refresh All")
            self.refresh_all_btn.setIcon(theme_icon("mActionRefresh.svg", OK_SVG))
            self.refresh_all_btn.setStyleSheet("")
            self.status_label.setStyleSheet("color: #6b7280;")
            self.status_label.setText("No expression variables")

    # ------------------------------------------------------------------
    # Selection helpers & CRUD actions
    # ------------------------------------------------------------------

    def _selected_source_indexes(self) -> list[QModelIndex]:
        sel_model = self.tree_view.selectionModel()
        if sel_model is None:
            return []
        return [
            self.proxy_model.mapToSource(idx)
            for idx in sel_model.selectedRows(0)
        ]

    def _selected_groups(self) -> list[ScopeGroup]:
        groups: list[ScopeGroup] = []
        for idx in self._selected_source_indexes():
            g = self.model.group_at_index(idx)
            if g is not None:
                groups.append(g)
        return groups

    def _selected_variables(self) -> list[ScopedVariableEntry]:
        entries: list[ScopedVariableEntry] = []
        for idx in self._selected_source_indexes():
            e = self.model.entry_at_index(idx)
            if e is not None:
                entries.append(e)
        return entries

    def _selected_refresh_keys(self) -> set[tuple[str, str]]:
        keys: set[tuple[str, str]] = set()
        for entry in self._selected_variables():
            if entry.is_expression:
                keys.add((entry.scope_key, entry.name))
        for group in self._selected_groups():
            for entry in group.variables:
                if entry.is_expression:
                    keys.add((entry.scope_key, entry.name))
        return keys

    def _capture_selection_keys(self) -> tuple[set[str], set[tuple[str, str]]]:
        g_keys = {g.key for g in self._selected_groups()}
        v_keys = {(v.scope_key, v.name) for v in self._selected_variables()}
        return g_keys, v_keys

    def _restore_selection_keys(
        self, captured: tuple[set[str], set[tuple[str, str]]]
    ) -> None:
        g_keys, v_keys = captured
        if not g_keys and not v_keys:
            return
        sel_model = self.tree_view.selectionModel()
        if sel_model is None:
            return

        from qgis.PyQt.QtCore import QItemSelectionModel

        flags = (
            QItemSelectionModel.SelectionFlag.Select
            | QItemSelectionModel.SelectionFlag.Rows
        )
        for g_key in g_keys:
            src_idx = self.model.index_for_scope_key(g_key)
            if src_idx.isValid():
                p_idx = self.proxy_model.mapFromSource(src_idx)
                if p_idx.isValid():
                    sel_model.select(p_idx, flags)
        for s_key, name in v_keys:
            src_idx = self.model.index_for_variable(s_key, name)
            if src_idx.isValid():
                p_idx = self.proxy_model.mapFromSource(src_idx)
                if p_idx.isValid():
                    sel_model.select(p_idx, flags)

    def select_variable_row(
        self, scope_key: str, name: str, clear_existing: bool = True
    ) -> bool:
        """Select a variable row in the tree view by (scope_key, name)."""
        src_idx = self.model.index_for_variable(scope_key, name)
        if not src_idx.isValid():
            return False
        p_idx = self.proxy_model.mapFromSource(src_idx)
        if not p_idx.isValid():
            return False
        parent_p = p_idx.parent()
        if parent_p.isValid():
            self.tree_view.setExpanded(parent_p, True)
        sel_model = self.tree_view.selectionModel()
        if sel_model is None:
            return False
        from qgis.PyQt.QtCore import QItemSelectionModel

        flags = (
            QItemSelectionModel.SelectionFlag.ClearAndSelect
            if clear_existing
            else QItemSelectionModel.SelectionFlag.Select
        ) | QItemSelectionModel.SelectionFlag.Rows
        sel_model.select(p_idx, flags)
        return True

    def select_group_row(self, scope_key: str, clear_existing: bool = True) -> bool:
        """Select a level header row in the tree view by scope_key."""
        src_idx = self.model.index_for_scope_key(scope_key)
        if not src_idx.isValid():
            return False
        p_idx = self.proxy_model.mapFromSource(src_idx)
        if not p_idx.isValid():
            return False
        sel_model = self.tree_view.selectionModel()
        if sel_model is None:
            return False
        from qgis.PyQt.QtCore import QItemSelectionModel

        flags = (
            QItemSelectionModel.SelectionFlag.ClearAndSelect
            if clear_existing
            else QItemSelectionModel.SelectionFlag.Select
        ) | QItemSelectionModel.SelectionFlag.Rows
        sel_model.select(p_idx, flags)
        return True

    def _update_action_buttons(self) -> None:
        targets = self.available_writable_targets()
        self.add_btn.setEnabled(bool(targets))

        selected_vars = self._selected_variables()
        selected_groups = self._selected_groups()
        refresh_keys = self._selected_refresh_keys()

        # Refresh Selected enabled when >=1 expression variable or group with expr vars is selected
        self.refresh_selected_btn.setEnabled(bool(refresh_keys))
        if refresh_keys:
            # Count how many of the selected expr vars are currently stale
            stale_sel = sum(
                1
                for g in self.model.groups()
                for v in g.variables
                if (v.scope_key, v.name) in refresh_keys
                and v.check_status == CheckStatus.CHANGED
            )
            if stale_sel:
                self.refresh_selected_btn.setText(f"Refresh Selected ({stale_sel})")
            else:
                self.refresh_selected_btn.setText("Refresh Selected")
        else:
            self.refresh_selected_btn.setText("Refresh Selected")

        if len(selected_vars) == 1 and not selected_groups:
            entry = selected_vars[0]
            can_override = any(
                t.kind.rank > entry.scope.kind.rank for t in targets
            )
            self.override_btn.setEnabled(can_override or entry.is_read_only)
            self.edit_btn.setEnabled(not entry.is_read_only)
        else:
            self.override_btn.setEnabled(False)
            self.edit_btn.setEnabled(False)

        writable_selected = [v for v in selected_vars if not v.is_read_only]
        self.remove_btn.setEnabled(bool(writable_selected))
        if len(writable_selected) == 1 and writable_selected[0].overrides_parent:
            self.remove_btn.setText("Revert")
            self.remove_btn.setIcon(theme_icon("mActionUndo.svg"))
        else:
            self.remove_btn.setText("Remove")
            self.remove_btn.setIcon(theme_icon("symbologyRemove.svg"))

    def _on_inline_value_edited(
        self, scope_key: str, name: str, new_value: str
    ) -> None:
        target = next(
            (t for t in self.available_writable_targets() if t.key() == scope_key),
            None,
        )
        if target is None or not target.is_valid():
            return
        self.engine.set_static_variable(target, name, new_value)
        self._trigger_canvas_or_layout_refresh(target)
        self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())

    def _on_double_clicked(self, proxy_index: QModelIndex) -> None:
        if not proxy_index.isValid():
            return
        src_idx = self.proxy_model.mapToSource(proxy_index)
        entry = self.model.entry_at_index(src_idx)
        if entry is None:
            return
        if (
            src_idx.column() == VariableTreeModel.COL_VALUE
            and not entry.is_read_only
            and not entry.is_expression
        ):
            return
        if entry.is_read_only:
            self.override_selected_variable()
        else:
            self.edit_selected_variable()

    def add_variable_dialog(
        self, initial_target: Optional[ScopeTarget] = None
    ) -> None:
        targets = self.available_writable_targets()
        if not targets:
            return
        target = initial_target or self._default_target_for_add()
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
        selected = self._selected_variables()
        if not selected:
            return
        entry = selected[0]
        targets = self.available_writable_targets()
        if not targets:
            return
        target = override_target or self._default_override_target(entry)
        if not target.is_valid():
            return

        note = (
            f"Creating an override for @{entry.name} "
            f"(currently defined at {entry.scope.short_label()} = "
            f"{entry.value or '(empty)'})."
        )
        dlg = VariableEditDialog(
            available_targets=targets,
            initial_target=target,
            engine=self.engine,
            name=entry.name,
            static_value=entry.value,
            expression=entry.expression or "",
            lock_name=True,
            override_note=note,
            parent=self,
        )
        if dlg.exec() == dlg.DialogCode.Accepted:
            self._apply_dialog_result(dlg)

    def edit_selected_variable(self) -> None:
        selected = self._selected_variables()
        if not selected:
            return
        entry = selected[0]
        if entry.is_read_only:
            self.override_selected_variable()
            return

        targets = self.available_writable_targets()
        dlg = VariableEditDialog(
            available_targets=targets,
            initial_target=entry.scope,
            engine=self.engine,
            name=entry.name,
            static_value=entry.value,
            expression=entry.expression or "",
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

        self._expanded_keys[chosen_target.key()] = True
        self._trigger_canvas_or_layout_refresh(chosen_target)
        self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())
        self.select_variable_row(chosen_target.key(), name)

    def remove_selected_variables(self) -> None:
        writable = [v for v in self._selected_variables() if not v.is_read_only]
        if not writable:
            return
        for entry in writable:
            self.engine.remove_variable(entry.scope, entry.name)
            self._trigger_canvas_or_layout_refresh(entry.scope)
        self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())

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
        proxy_idx = self.tree_view.indexAt(pos)
        if not proxy_idx.isValid():
            return
        sel_model = self.tree_view.selectionModel()
        if sel_model is not None and not sel_model.isSelected(proxy_idx):
            self.tree_view.setCurrentIndex(proxy_idx)

        src_idx = self.proxy_model.mapToSource(proxy_idx)
        group = self.model.group_at_index(src_idx)
        entry = self.model.entry_at_index(src_idx)

        menu = QMenu(self)

        if group is not None:
            add_act = menu.addAction(
                theme_icon("symbologyAdd.svg"), f"Add Variable to {group.label}…"
            )
            add_act.triggered.connect(lambda: self.add_variable_dialog(group.scope))
            if group.expression_count > 0:
                ref_lvl = menu.addAction(
                    theme_icon("mActionRefresh.svg", OK_SVG),
                    f"Refresh {group.scope.short_label()} Expressions",
                )
                ref_lvl.triggered.connect(self.refresh_selected_expressions)
            menu.exec(self.tree_view.viewport().mapToGlobal(pos))
            return

        if entry is None:
            return

        writable_targets = self.available_writable_targets()
        refresh_keys = self._selected_refresh_keys()

        if not entry.is_read_only:
            edit_act = menu.addAction(
                theme_icon("symbologyEdit.svg", EXPRESSION_SVG), "Edit / Expression…"
            )
            edit_act.triggered.connect(self.edit_selected_variable)

        if refresh_keys:
            label = (
                f"Refresh Selected ({len(refresh_keys)})"
                if len(refresh_keys) > 1
                else "Refresh Value"
            )
            ref_act = menu.addAction(
                theme_icon("mActionRefresh.svg", OK_SVG), label
            )
            ref_act.triggered.connect(self.refresh_selected_expressions)

        if not entry.is_read_only:
            rem_label = "Revert Override" if entry.overrides_parent else "Delete Variable"
            rem_icon = (
                theme_icon("mActionUndo.svg")
                if entry.overrides_parent
                else theme_icon("symbologyRemove.svg")
            )
            rem_act = menu.addAction(rem_icon, rem_label)
            rem_act.triggered.connect(self.remove_selected_variables)

        override_targets = [
            t
            for t in writable_targets
            if entry.is_read_only or t.kind.rank > entry.scope.kind.rank
        ]
        if override_targets:
            sub_menu = menu.addMenu(
                theme_icon("mActionArrowDown.svg", OVERRIDE_SVG), "Override at Level"
            )
            for wt in override_targets:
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
            lambda: QApplication.clipboard().setText(entry.value)
        )

        menu.exec(self.tree_view.viewport().mapToGlobal(pos))
