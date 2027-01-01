"""Dockable Variable Editor panel widget using native QGIS controls."""

from __future__ import annotations

from qgis.core import (
    QgsLayout,
    QgsLayoutItem,
    QgsMapLayer,
    QgsProject,
    QgsSettings,
    QgsVectorLayer,
)
from qgis.gui import (
    QgsFilterLineEdit,
    QgsLayoutItemComboBox,
    QgsMapLayerComboBox,
)
from qgis.PyQt.QtCore import QItemSelectionModel, QModelIndex, QPoint, Qt, QTimer
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QMessageBox,
    QSizePolicy,
    QToolBar,
    QToolButton,
    QTreeView,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from ..compat import QAction, exec_modal, is_deleted, qt_enum
from ..core.engine import (
    CheckStatus,
    ScopedVariableEntry,
    ScopeGroup,
    VariableEngine,
)
from ..core.scopes import ScopeKind, ScopeTarget
from .icons import (
    CHANGED_SVG,
    DOCK_ICON_SIZE,
    EXPRESSION_SVG,
    OK_SVG,
    OVERRIDE_SVG,
    status_colors,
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
        layout: QgsLayout | None = None,
        project: QgsProject | None = None,
        engine: VariableEngine | None = None,
        parent: QWidget | None = None,
        defer_load: bool = False,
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
        self._connected_layer: QgsMapLayer | None = None
        self._block_expand_tracking = False
        self._expanded_keys: dict[str, bool] = {}
        self._is_cleaned_up = False
        self._loaded = False
        self._suppress_reloads = False

        self._check_timer = QTimer(self)
        self._check_timer.setSingleShot(True)
        self._check_timer.setInterval(250)
        self._check_timer.timeout.connect(self.check_expressions)

        self._build_ui()
        self._connect_signals()
        if not defer_load:
            self.ensure_loaded()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._loaded and not self._is_cleaned_up:
            QTimer.singleShot(0, self.ensure_loaded)

    def ensure_loaded(self) -> None:
        """Populate target selectors and tree variables once, when needed."""
        if self._loaded or self._is_cleaned_up or is_deleted(self):
            return
        self._loaded = True
        self._initialize_target_selection()
        self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())

    # ------------------------------------------------------------------
    # UI setup
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(4)

        root.addLayout(self._build_target_row())
        root.addLayout(self._build_filter_row())
        root.addWidget(self._build_tree_view(), 1)
        root.addWidget(self._build_action_toolbar())
        root.addLayout(self._build_status_row())
        root.addWidget(self._build_refresh_toolbar())

    def _configure_narrow_combo(self, combo: QComboBox) -> None:
        combo.setSizeAdjustPolicy(
            qt_enum(QComboBox, "SizeAdjustPolicy", "AdjustToMinimumContentsLengthWithIcon")
        )
        combo.setMinimumContentsLength(6)
        combo.setSizePolicy(
            qt_enum(QSizePolicy, "Policy", "Ignored"),
            qt_enum(QSizePolicy, "Policy", "Fixed"),
        )

    def _build_target_row(self) -> QHBoxLayout:
        sub_row = QHBoxLayout()
        sub_row.setSpacing(6)
        sub_row.addWidget(QLabel("Layer:" if self.mode == "main" else "Item:"))

        self.layer_combo: QgsMapLayerComboBox | None = None
        self.item_combo: QgsLayoutItemComboBox | None = None

        if self.mode == "main":
            self.layer_combo = QgsMapLayerComboBox(self)
            self.layer_combo.setProject(self._project)
            self.layer_combo.setAllowEmptyLayer(False)
            self._configure_narrow_combo(self.layer_combo)
            self.layer_combo.layerChanged.connect(self._on_layer_combo_changed)
            sub_row.addWidget(self.layer_combo, 1)
        else:
            self.item_combo = QgsLayoutItemComboBox(self, self._layout)
            self.item_combo.setAllowEmptyItem(False)
            self._configure_narrow_combo(self.item_combo)
            self.item_combo.itemChanged.connect(self._on_item_combo_changed)
            sub_row.addWidget(self.item_combo, 1)

        self.follow_checkbox = QCheckBox("Follow")
        self.follow_checkbox.setToolTip(
            "Follow active layer" if self.mode == "main" else "Follow selected layout item"
        )
        self.follow_checkbox.setChecked(True)
        self.follow_checkbox.toggled.connect(self._on_follow_toggled)
        sub_row.addWidget(self.follow_checkbox)
        return sub_row

    def _build_filter_row(self) -> QHBoxLayout:
        filter_row = QHBoxLayout()
        filter_row.setSpacing(4)

        self.search_edit = QgsFilterLineEdit(self)
        self.search_edit.setPlaceholderText("Filter variables…")
        self.search_edit.setShowSearchIcon(True)
        self.search_edit.setShowClearButton(True)
        self.search_edit.valueChanged.connect(self._on_filter_changed)
        filter_row.addWidget(self.search_edit, 1)

        settings = QgsSettings()
        show_builtin_default = bool(settings.value(_SHOW_BUILTIN_SETTINGS_KEY, False, type=bool))
        auto_check_default = bool(settings.value(_AUTO_CHECK_SETTINGS_KEY, True, type=bool))

        # Tuck secondary toggles into a compact InstantPopup options menu
        self.options_btn = QToolButton(self)
        self.options_btn.setIcon(theme_icon("mActionOptions.svg"))
        self.options_btn.setIconSize(DOCK_ICON_SIZE)
        self.options_btn.setAutoRaise(True)
        self.options_btn.setPopupMode(qt_enum(QToolButton, "ToolButtonPopupMode", "InstantPopup"))
        self.options_btn.setToolTip("Filter and expression check options")

        options_menu = QMenu(self.options_btn)
        self.show_builtin_checkbox = QCheckBox("Show built-in variables", options_menu)
        self.show_builtin_checkbox.setToolTip(
            "Show read-only built-in QGIS variables so you can inspect or override them"
        )
        self.show_builtin_checkbox.setChecked(show_builtin_default)
        self.show_builtin_checkbox.toggled.connect(self._on_show_builtin_toggled)

        self.only_changed_checkbox = QCheckBox("Only changed expressions", options_menu)
        self.only_changed_checkbox.setToolTip(
            "Show only expression variables whose value has changed"
        )
        self.only_changed_checkbox.toggled.connect(self._on_only_changed_toggled)

        self.auto_check_checkbox = QCheckBox("Auto-check expressions", options_menu)
        self.auto_check_checkbox.setToolTip(
            "Automatically check expression variables when project, layers, or layout change"
        )
        self.auto_check_checkbox.setChecked(auto_check_default)
        self.auto_check_checkbox.toggled.connect(self._on_auto_check_toggled)

        for cb in (
            self.show_builtin_checkbox,
            self.only_changed_checkbox,
            self.auto_check_checkbox,
        ):
            cb.setContentsMargins(6, 3, 6, 3)
            act = QWidgetAction(options_menu)
            act.setDefaultWidget(cb)
            options_menu.addAction(act)

        self.options_btn.setMenu(options_menu)
        filter_row.addWidget(self.options_btn)
        return filter_row

    def _build_tree_view(self) -> QTreeView:
        self.model = VariableTreeModel(self)
        self.model.valueEdited.connect(self._on_inline_value_edited)
        self.proxy_model = VariableTreeFilterProxyModel(self)
        self.proxy_model.setSourceModel(self.model)
        self.proxy_model.set_show_builtin(self.show_builtin_checkbox.isChecked())

        self.tree_view = QTreeView(self)
        self.tree_view.setModel(self.proxy_model)
        self.tree_view.setAlternatingRowColors(True)
        self.tree_view.setUniformRowHeights(True)
        self.tree_view.setAnimated(True)
        self.tree_view.setSelectionBehavior(
            qt_enum(QAbstractItemView, "SelectionBehavior", "SelectRows")
        )
        self.tree_view.setSelectionMode(
            qt_enum(QAbstractItemView, "SelectionMode", "ExtendedSelection")
        )
        self.tree_view.setContextMenuPolicy(qt_enum(Qt, "ContextMenuPolicy", "CustomContextMenu"))
        self.tree_view.customContextMenuRequested.connect(self._on_context_menu)
        self.tree_view.doubleClicked.connect(self._on_double_clicked)
        self.tree_view.expanded.connect(self._on_group_expanded)
        self.tree_view.collapsed.connect(self._on_group_collapsed)
        self.tree_view.selectionModel().selectionChanged.connect(self._update_action_buttons)

        header = self.tree_view.header()
        header.setSectionResizeMode(qt_enum(QHeaderView, "ResizeMode", "Interactive"))
        header.setStretchLastSection(True)
        self.tree_view.setColumnWidth(VariableTreeModel.COL_NAME, 140)
        self.tree_view.setColumnWidth(VariableTreeModel.COL_VALUE, 120)
        self.tree_view.setColumnWidth(VariableTreeModel.COL_EXPRESSION, 100)
        self.tree_view.setColumnWidth(VariableTreeModel.COL_STATUS, 100)
        return self.tree_view

    @staticmethod
    def _create_dock_toolbar(parent: QWidget) -> QToolBar:
        tb = QToolBar(parent)
        tb.setMovable(False)
        tb.setFloatable(False)
        tb.setIconSize(DOCK_ICON_SIZE)
        tb.setToolButtonStyle(qt_enum(Qt, "ToolButtonStyle", "ToolButtonTextBesideIcon"))
        tb.setSizePolicy(
            qt_enum(QSizePolicy, "Policy", "Expanding"),
            qt_enum(QSizePolicy, "Policy", "Fixed"),
        )
        return tb

    def _build_action_toolbar(self) -> QToolBar:
        self.action_toolbar = self._create_dock_toolbar(self)

        self.add_action = QAction(theme_icon("symbologyAdd.svg"), "Add", self)
        self.add_action.setToolTip("Add a new static or expression variable")
        self.add_action.triggered.connect(lambda: self.add_variable_dialog())

        self.override_action = QAction(
            theme_icon("mActionArrowDown.svg", OVERRIDE_SVG), "Override", self
        )
        self.override_action.setToolTip("Override the selected variable at a narrower scope level")
        self.override_action.triggered.connect(lambda: self.override_selected_variable())

        self.edit_action = QAction(theme_icon("symbologyEdit.svg", EXPRESSION_SVG), "Edit", self)
        self.edit_action.setToolTip("Edit the selected variable or its expression")
        self.edit_action.triggered.connect(self.edit_selected_variable)

        self.remove_action = QAction(theme_icon("symbologyRemove.svg"), "Remove", self)
        self.remove_action.setToolTip("Remove selected variable(s) or revert override")
        self.remove_action.triggered.connect(self.remove_selected_variables)

        for act in (
            self.add_action,
            self.override_action,
            self.edit_action,
            self.remove_action,
        ):
            self.action_toolbar.addAction(act)

        self.remove_btn = self.action_toolbar.widgetForAction(self.remove_action)
        return self.action_toolbar

    def _build_status_row(self) -> QHBoxLayout:
        status_row = QHBoxLayout()
        status_row.setSpacing(6)
        self.status_label = QLabel("No expression variables")
        self.status_label.setWordWrap(True)
        status_row.addWidget(self.status_label, 1)
        return status_row

    def _build_refresh_toolbar(self) -> QToolBar:
        self.refresh_toolbar = self._create_dock_toolbar(self)

        self.check_action = QAction(
            theme_icon("mIconExpression.svg", EXPRESSION_SVG), "Check", self
        )
        self.check_action.setToolTip(
            "Evaluate expression variables across all levels and flag changes"
        )
        self.check_action.triggered.connect(self.check_expressions)

        self.refresh_selected_action = QAction(
            theme_icon("mActionRefresh.svg", OK_SVG), "Refresh Selected", self
        )
        self.refresh_selected_action.setToolTip(
            "Re-evaluate and update only the selected expression variable(s) or level"
        )
        self.refresh_selected_action.triggered.connect(self.refresh_selected_expressions)

        self.refresh_all_action = QAction(
            theme_icon("mActionRefresh.svg", OK_SVG), "Refresh All", self
        )
        self.refresh_all_action.setToolTip(
            "Re-evaluate and update all expression variables across all levels"
        )
        self.refresh_all_action.triggered.connect(self.refresh_all_expressions)

        for act in (
            self.check_action,
            self.refresh_selected_action,
            self.refresh_all_action,
        ):
            self.refresh_toolbar.addAction(act)

        self.refresh_selected_btn = self.refresh_toolbar.widgetForAction(
            self.refresh_selected_action
        )
        self.refresh_all_btn = self.refresh_toolbar.widgetForAction(self.refresh_all_action)
        return self.refresh_toolbar

    # ------------------------------------------------------------------
    # Signal wiring
    # ------------------------------------------------------------------

    def _connect_signals(self) -> None:
        if self._project is not None and not is_deleted(self._project):
            self._project.customVariablesChanged.connect(self._on_project_vars_changed)

        if self.mode == "main" and self.iface is not None:
            try:
                self.iface.currentLayerChanged.connect(self._on_active_layer_changed)
            except (TypeError, RuntimeError, AttributeError):
                pass

        if self.mode == "layout" and self._layout is not None and not is_deleted(self._layout):
            self._layout.variablesChanged.connect(self._on_layout_vars_changed)
            self._layout.selectionChanged.connect(self._on_layout_selection_changed)
            self._layout.changed.connect(self._schedule_auto_check)
            items_model = getattr(self._layout, "itemsModel", None)
            if callable(items_model):
                model = items_model()
                if model is not None and not is_deleted(model):
                    for sig in (model.rowsInserted, model.rowsRemoved, model.dataChanged):
                        try:
                            sig.connect(self._on_layout_vars_changed)
                        except (TypeError, RuntimeError):
                            pass

    def cleanup(self) -> None:
        """Disconnect signals cleanly before unloading or closing."""
        if self._is_cleaned_up:
            return
        self._is_cleaned_up = True
        self._check_timer.stop()
        self._disconnect_layer_signals()

        if self.layer_combo is not None and not is_deleted(self.layer_combo):
            try:
                self.layer_combo.layerChanged.disconnect(self._on_layer_combo_changed)
            except (TypeError, RuntimeError):
                pass

        if self.item_combo is not None and not is_deleted(self.item_combo):
            try:
                self.item_combo.itemChanged.disconnect(self._on_item_combo_changed)
            except (TypeError, RuntimeError):
                pass

        if self._project is not None and not is_deleted(self._project):
            try:
                self._project.customVariablesChanged.disconnect(self._on_project_vars_changed)
            except (TypeError, RuntimeError):
                pass

        if self.mode == "main" and not is_deleted(self.iface):
            try:
                self.iface.currentLayerChanged.disconnect(self._on_active_layer_changed)
            except (TypeError, RuntimeError, AttributeError):
                pass

        if self.mode == "layout" and self._layout is not None and not is_deleted(self._layout):
            for sig, slot in (
                (self._layout.variablesChanged, self._on_layout_vars_changed),
                (self._layout.selectionChanged, self._on_layout_selection_changed),
                (self._layout.changed, self._schedule_auto_check),
            ):
                try:
                    sig.disconnect(slot)
                except (TypeError, RuntimeError):
                    pass
            items_model = getattr(self._layout, "itemsModel", None)
            if callable(items_model):
                try:
                    model = items_model()
                except RuntimeError:
                    model = None
                if model is not None and not is_deleted(model):
                    for sig in (model.rowsInserted, model.rowsRemoved, model.dataChanged):
                        try:
                            sig.disconnect(self._on_layout_vars_changed)
                        except (TypeError, RuntimeError):
                            pass

    def _connect_layer_signals(self, layer: QgsMapLayer | None) -> None:
        if layer is self._connected_layer:
            return
        self._disconnect_layer_signals()
        if layer is None or is_deleted(layer):
            return
        self._connected_layer = layer
        try:
            layer.customPropertyChanged.connect(self._on_layer_data_changed)
        except (TypeError, RuntimeError, AttributeError):
            pass
        if isinstance(layer, QgsVectorLayer):
            for sig_name in ("featureAdded", "featureDeleted", "attributeValueChanged"):
                sig = getattr(layer, sig_name, None)
                if sig is not None:
                    try:
                        sig.connect(self._schedule_auto_check)
                    except (TypeError, RuntimeError):
                        pass

    def _disconnect_layer_signals(self) -> None:
        layer = self._connected_layer
        self._connected_layer = None
        if layer is None or is_deleted(layer):
            return
        try:
            layer.customPropertyChanged.disconnect(self._on_layer_data_changed)
        except (TypeError, RuntimeError, AttributeError):
            pass
        if isinstance(layer, QgsVectorLayer):
            for sig_name in ("featureAdded", "featureDeleted", "attributeValueChanged"):
                sig = getattr(layer, sig_name, None)
                if sig is not None:
                    try:
                        sig.disconnect(self._schedule_auto_check)
                    except (TypeError, RuntimeError):
                        pass

    # ------------------------------------------------------------------
    # Scope target & sub-target helpers
    # ------------------------------------------------------------------

    def _initialize_target_selection(self) -> None:
        if self.mode == "main" and self.layer_combo is not None:
            active = self.iface.activeLayer() if self.iface is not None else None
            if active is not None and not is_deleted(active):
                self.layer_combo.setLayer(active)
            self._connect_layer_signals(self.layer_combo.currentLayer())
        elif self.mode == "layout" and self.item_combo is not None:
            if self._layout is not None and not is_deleted(self._layout):
                selected = self._layout.selectedLayoutItems()
                if selected:
                    self.item_combo.setItem(selected[0])

    def available_writable_targets(self) -> list[ScopeTarget]:
        """Return visible writable ScopeTargets ordered broadest -> narrowest."""
        targets = [
            ScopeTarget.global_scope(),
            ScopeTarget.project_scope(self._project),
        ]
        if self.mode == "main":
            lyr = self.layer_combo.currentLayer() if self.layer_combo else None
            if lyr is not None and not is_deleted(lyr):
                targets.append(ScopeTarget.layer_scope(lyr))
        else:
            if self._layout is not None and not is_deleted(self._layout):
                targets.append(ScopeTarget.layout_scope(self._layout))
            item = self.item_combo.currentItem() if self.item_combo else None
            if item is not None and not is_deleted(item):
                targets.append(ScopeTarget.layout_item_scope(item))
        return [t for t in targets if t.is_valid()]

    def select_layout_item(self, item_uuid: str) -> None:
        """Programmatically select a Layout Item sub-target by UUID."""
        if self.item_combo is None or self._layout is None:
            return
        item = self._layout.itemByUuid(item_uuid)
        if item is not None:
            self.item_combo.setItem(item)

    def _default_target_for_add(self) -> ScopeTarget:
        selected_groups = self._selected_groups()
        if selected_groups:
            return selected_groups[0].scope
        selected_vars = self._selected_variables()
        if selected_vars:
            return selected_vars[0].scope
        targets = self.available_writable_targets()
        return targets[-1] if targets else ScopeTarget.project_scope(self._project)

    def _narrower_override_targets(self, entry: ScopedVariableEntry) -> list[ScopeTarget]:
        targets = self.available_writable_targets()
        return [t for t in targets if t.kind.rank > entry.scope.kind.rank]

    def _default_override_target(self, entry: ScopedVariableEntry) -> ScopeTarget | None:
        narrower = self._narrower_override_targets(entry)
        return narrower[-1] if narrower else None

    # ------------------------------------------------------------------
    # Event handlers
    # ------------------------------------------------------------------

    def _on_layer_combo_changed(self, layer: QgsMapLayer | None) -> None:
        if self._is_cleaned_up or is_deleted(self):
            return
        self._connect_layer_signals(layer)
        self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())

    def _on_item_combo_changed(self, _item: QgsLayoutItem | None) -> None:
        if self._is_cleaned_up or is_deleted(self):
            return
        self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())

    def _on_follow_toggled(self, checked: bool) -> None:
        if self._is_cleaned_up or not checked:
            return
        if self.mode == "main" and not is_deleted(self.iface):
            self._on_active_layer_changed(self.iface.activeLayer())
        elif self.mode == "layout":
            self._on_layout_selection_changed()

    def _on_active_layer_changed(self, layer: QgsMapLayer | None) -> None:
        if self._is_cleaned_up or is_deleted(self) or not self.follow_checkbox.isChecked():
            return
        if self.layer_combo is not None and layer is not None and not is_deleted(layer):
            self.layer_combo.setLayer(layer)

    def _on_layout_selection_changed(self) -> None:
        if (
            self._is_cleaned_up
            or is_deleted(self)
            or self._layout is None
            or is_deleted(self._layout)
            or self.item_combo is None
            or not self.follow_checkbox.isChecked()
        ):
            return
        selected = self._layout.selectedLayoutItems()
        if selected:
            self.item_combo.setItem(selected[0])

    def _on_project_vars_changed(self) -> None:
        if (
            not self._is_cleaned_up
            and not is_deleted(self)
            and self._loaded
            and not self._suppress_reloads
        ):
            self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())

    def _on_layout_vars_changed(self, *_args) -> None:
        if (
            not self._is_cleaned_up
            and not is_deleted(self)
            and self._loaded
            and not self._suppress_reloads
        ):
            self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())

    def _on_layer_data_changed(self, key: str = "") -> None:
        if (
            not self._is_cleaned_up
            and not is_deleted(self)
            and self._loaded
            and not self._suppress_reloads
            and key in ("variableNames", "variableValues", "variable_editor/expressions", "")
        ):
            self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())

    def _on_filter_changed(self, text: str) -> None:
        if self._is_cleaned_up:
            return
        self.proxy_model.set_search_text(text)
        self._apply_expansion_state()

    def _on_show_builtin_toggled(self, checked: bool) -> None:
        if self._is_cleaned_up:
            return
        QgsSettings().setValue(_SHOW_BUILTIN_SETTINGS_KEY, bool(checked))
        self.proxy_model.set_show_builtin(checked)
        self._apply_expansion_state()

    def _on_only_changed_toggled(self, checked: bool) -> None:
        if self._is_cleaned_up:
            return
        self.proxy_model.set_only_changed(checked)
        self._apply_expansion_state()

    def _on_auto_check_toggled(self, checked: bool) -> None:
        if self._is_cleaned_up:
            return
        QgsSettings().setValue(_AUTO_CHECK_SETTINGS_KEY, bool(checked))
        if checked and self._loaded:
            self.check_expressions()

    def _schedule_auto_check(self, *_args) -> None:
        if (
            not self._is_cleaned_up
            and not is_deleted(self)
            and self._loaded
            and not self._suppress_reloads
            and self.auto_check_checkbox.isChecked()
        ):
            self._check_timer.start()

    def _on_group_expanded(self, proxy_index: QModelIndex) -> None:
        if self._is_cleaned_up or self._block_expand_tracking:
            return
        src_idx = self.proxy_model.mapToSource(proxy_index)
        group = self.model.group_at_index(src_idx)
        if group is not None:
            self._expanded_keys[group.key] = True

    def _on_group_collapsed(self, proxy_index: QModelIndex) -> None:
        if self._is_cleaned_up or self._block_expand_tracking:
            return
        src_idx = self.proxy_model.mapToSource(proxy_index)
        group = self.model.group_at_index(src_idx)
        if group is not None:
            self._expanded_keys[group.key] = False

    # ------------------------------------------------------------------
    # Data loading, expansion, checking & refreshing
    # ------------------------------------------------------------------

    def _restore_scroll_position(self, value: int) -> None:
        if self._is_cleaned_up or is_deleted(self) or is_deleted(self.tree_view):
            return
        sb = self.tree_view.verticalScrollBar()
        if sb is not None and not is_deleted(sb):
            sb.setValue(value)

    def reload_variables(self, auto_check: bool = False) -> None:
        if self._is_cleaned_up or is_deleted(self):
            return
        targets = self.available_writable_targets()
        if not targets:
            self.model.set_groups([])
            self._update_status_bar([])
            self._update_action_buttons()
            return

        sb = self.tree_view.verticalScrollBar()
        scroll_val = sb.value() if sb is not None else 0
        prev_selection = self._capture_selection_keys()
        groups = self.engine.list_scope_groups(targets, check_now=auto_check, narrowest_first=True)
        self.model.set_groups(groups)
        self._apply_expansion_state()
        self._restore_selection_keys(prev_selection)
        self._restore_scroll_position(scroll_val)
        QTimer.singleShot(0, lambda v=scroll_val: self._restore_scroll_position(v))
        self._update_status_bar(groups)
        self._update_action_buttons()

    def _apply_expansion_state(self) -> None:
        if self._is_cleaned_up:
            return
        self._block_expand_tracking = True
        try:
            filtering = bool(
                self.search_edit.value().strip() or self.only_changed_checkbox.isChecked()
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
        if self._is_cleaned_up or is_deleted(self):
            return
        targets = self.available_writable_targets()
        self.engine.check_expressions(targets)
        self.reload_variables(auto_check=False)

    def refresh_all_expressions(self) -> None:
        """Re-evaluate and update all expression variables top-down."""
        if self._is_cleaned_up or is_deleted(self):
            return
        targets = self.available_writable_targets()
        self._suppress_reloads = True
        try:
            summary = self.engine.refresh_expressions(targets)
        finally:
            self._suppress_reloads = False
        self._after_refresh(summary)

    def refresh_selected_expressions(self) -> None:
        """Re-evaluate and update only the selected expression variable(s) or level(s)."""
        if self._is_cleaned_up or is_deleted(self):
            return
        targets = self.available_writable_targets()
        only_keys = self._selected_refresh_keys()
        if not only_keys:
            return
        self._suppress_reloads = True
        try:
            summary = self.engine.refresh_expressions(targets, only_keys=only_keys)
        finally:
            self._suppress_reloads = False
        self._after_refresh(summary)

    def _after_refresh(self, summary) -> None:
        if self._is_cleaned_up or is_deleted(self):
            return
        self.reload_variables(auto_check=False)

        if summary.updated_count > 0:
            self._suppress_reloads = True
            try:
                if self._layout is not None and not is_deleted(self._layout):
                    self._layout.refresh()
                if not is_deleted(self.iface):
                    canvas = self.iface.mapCanvas()
                    if canvas is not None and not is_deleted(canvas):
                        canvas.refreshAllLayers()
            finally:
                self._suppress_reloads = False
            self._check_timer.stop()

        if summary.error_count > 0:
            first_scope, first_name, first_err = summary.errors[0]
            fg, _ = status_colors("error")
            self.status_label.setStyleSheet(f"color: {fg.name()};" if fg else "")
            self.status_label.setText(
                f"Updated {summary.updated_count}; {summary.error_count} error(s) "
                f"({first_scope} @{first_name}: {first_err})"
            )
        elif summary.updated_count > 0:
            names = ", ".join(f"@{name}" for _, name, _, _ in summary.updated[:3])
            if summary.updated_count > 3:
                names += f" +{summary.updated_count - 3} more"
            fg, _ = status_colors("success")
            self.status_label.setStyleSheet(f"color: {fg.name()};" if fg else "")
            self.status_label.setText(f"Refreshed {summary.updated_count} variable(s): {names}")

    def _update_status_bar(self, groups: list[ScopeGroup]) -> None:
        total_expr = sum(g.expression_count for g in groups)
        total_changed = sum(g.changed_count for g in groups)
        total_errors = sum(g.error_count for g in groups)
        total_unchecked = sum(g.unchecked_count for g in groups)

        self.check_action.setEnabled(total_expr > 0)
        self.refresh_all_action.setEnabled(total_expr > 0)

        if total_changed > 0:
            self.refresh_all_action.setText(f"Refresh All ({total_changed})")
            self.refresh_all_action.setIcon(theme_icon("mIconWarning.svg", CHANGED_SVG))
            fg, bg = status_colors("changed_group")
            fg_css = fg.name() if fg else "palette(text)"
            bg_css = (
                f"rgba({bg.red()}, {bg.green()}, {bg.blue()}, {bg.alpha() / 255:.2f})"
                if bg
                else "rgba(245, 158, 11, 0.25)"
            )
            self.refresh_all_btn.setStyleSheet(
                f"QToolButton {{ background-color: {bg_css}; color: {fg_css}; "
                f"border: 1px solid {fg_css}; border-radius: 3px; font-weight: bold; }}"
            )
            self.status_label.setStyleSheet(f"color: {fg_css}; font-weight: bold;")
            self.status_label.setText(f"{total_changed} expression variable(s) need refresh")
        elif total_errors > 0:
            self.refresh_all_action.setText("Refresh All")
            self.refresh_all_action.setIcon(theme_icon("mActionRefresh.svg", OK_SVG))
            self.refresh_all_btn.setStyleSheet("")
            fg, _ = status_colors("error")
            self.status_label.setStyleSheet(f"color: {fg.name()};" if fg else "")
            self.status_label.setText(f"{total_errors} expression error(s)")
        elif total_expr > 0:
            self.refresh_all_action.setText("Refresh All")
            self.refresh_all_action.setIcon(theme_icon("mActionRefresh.svg", OK_SVG))
            self.refresh_all_btn.setStyleSheet("")
            self.status_label.setStyleSheet("")
            if total_unchecked:
                self.status_label.setText(
                    f"{total_expr} expression variable(s) ({total_unchecked} unchecked)"
                )
            else:
                self.status_label.setText(f"{total_expr} expression variable(s) up to date")
        else:
            self.refresh_all_action.setText("Refresh All")
            self.refresh_all_action.setIcon(theme_icon("mActionRefresh.svg", OK_SVG))
            self.refresh_all_btn.setStyleSheet("")
            self.status_label.setStyleSheet("")
            self.status_label.setText("No expression variables")

    # ------------------------------------------------------------------
    # Selection helpers & CRUD actions
    # ------------------------------------------------------------------

    def _selected_source_indexes(self) -> list[QModelIndex]:
        sel_model = self.tree_view.selectionModel()
        if sel_model is None:
            return []
        return [self.proxy_model.mapToSource(idx) for idx in sel_model.selectedRows(0)]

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

    def _restore_selection_keys(self, captured: tuple[set[str], set[tuple[str, str]]]) -> None:
        g_keys, v_keys = captured
        if not g_keys and not v_keys:
            return
        sel_model = self.tree_view.selectionModel()
        if sel_model is None:
            return

        flags = qt_enum(QItemSelectionModel, "SelectionFlag", "Select") | qt_enum(
            QItemSelectionModel, "SelectionFlag", "Rows"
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

    def select_variable_row(self, scope_key: str, name: str, clear_existing: bool = True) -> bool:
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
        sel_flag = (
            qt_enum(QItemSelectionModel, "SelectionFlag", "ClearAndSelect")
            if clear_existing
            else qt_enum(QItemSelectionModel, "SelectionFlag", "Select")
        )
        flags = sel_flag | qt_enum(QItemSelectionModel, "SelectionFlag", "Rows")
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
        sel_flag = (
            qt_enum(QItemSelectionModel, "SelectionFlag", "ClearAndSelect")
            if clear_existing
            else qt_enum(QItemSelectionModel, "SelectionFlag", "Select")
        )
        flags = sel_flag | qt_enum(QItemSelectionModel, "SelectionFlag", "Rows")
        sel_model.select(p_idx, flags)
        return True

    def _update_action_buttons(self) -> None:
        if self._is_cleaned_up:
            return
        targets = self.available_writable_targets()
        self.add_action.setEnabled(bool(targets))

        selected_vars = self._selected_variables()
        selected_groups = self._selected_groups()
        refresh_keys = self._selected_refresh_keys()

        self.refresh_selected_action.setEnabled(bool(refresh_keys))
        if refresh_keys:
            stale_sel = sum(
                1
                for g in self.model.groups()
                for v in g.variables
                if (v.scope_key, v.name) in refresh_keys and v.check_status == CheckStatus.CHANGED
            )
            if stale_sel:
                self.refresh_selected_action.setText(f"Refresh Selected ({stale_sel})")
            else:
                self.refresh_selected_action.setText("Refresh Selected")
        else:
            self.refresh_selected_action.setText("Refresh Selected")

        if len(selected_vars) == 1 and not selected_groups:
            entry = selected_vars[0]
            self.override_action.setEnabled(bool(self._narrower_override_targets(entry)))
            self.edit_action.setEnabled(not entry.is_read_only)
        else:
            self.override_action.setEnabled(False)
            self.edit_action.setEnabled(False)

        writable_selected = [v for v in selected_vars if not v.is_read_only]
        self.remove_action.setEnabled(bool(writable_selected))
        if len(writable_selected) == 1 and writable_selected[0].overrides_parent:
            self.remove_action.setText("Revert")
            self.remove_action.setIcon(theme_icon("mActionUndo.svg"))
        else:
            self.remove_action.setText("Remove")
            self.remove_action.setIcon(theme_icon("symbologyRemove.svg"))

    def _on_inline_value_edited(self, scope_key: str, name: str, new_value: str) -> None:
        if self._is_cleaned_up or is_deleted(self):
            return
        target = next(
            (t for t in self.available_writable_targets() if t.key() == scope_key),
            None,
        )
        if target is None or not target.is_valid():
            return
        self._suppress_reloads = True
        try:
            self.engine.set_static_variable(target, name, new_value)
        finally:
            self._suppress_reloads = False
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

    def add_variable_dialog(self, initial_target: ScopeTarget | None = None) -> None:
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
        if exec_modal(dlg) == qt_enum(QDialog, "DialogCode", "Accepted"):
            self._apply_dialog_result(dlg)

    def override_selected_variable(self, override_target: ScopeTarget | None = None) -> None:
        selected = self._selected_variables()
        if not selected:
            return
        entry = selected[0]
        narrower = self._narrower_override_targets(entry)
        if not narrower:
            return
        target = override_target if override_target in narrower else narrower[-1]
        if not target.is_valid():
            return

        note = (
            f"Creating an override for @{entry.name} "
            f"(currently defined at {entry.scope.short_label()} = "
            f"{entry.value or '(empty)'})."
        )
        dlg = VariableEditDialog(
            available_targets=narrower,
            initial_target=target,
            engine=self.engine,
            name=entry.name,
            static_value=entry.value,
            expression=entry.expression or "",
            lock_name=True,
            override_note=note,
            parent=self,
        )
        if exec_modal(dlg) == qt_enum(QDialog, "DialogCode", "Accepted"):
            self._apply_dialog_result(dlg)

    def edit_selected_variable(self) -> None:
        selected = self._selected_variables()
        if not selected:
            return
        entry = selected[0]
        if entry.is_read_only:
            self.override_selected_variable()
            return

        dlg = VariableEditDialog(
            available_targets=[entry.scope],
            initial_target=entry.scope,
            engine=self.engine,
            name=entry.name,
            static_value=entry.value,
            expression=entry.expression or "",
            lock_name=True,
            parent=self,
        )
        if exec_modal(dlg) == qt_enum(QDialog, "DialogCode", "Accepted"):
            self._apply_dialog_result(dlg)

    def _apply_dialog_result(self, dlg: VariableEditDialog) -> None:
        if self._is_cleaned_up or is_deleted(self):
            return
        chosen_target = dlg.current_target()
        if not chosen_target.is_valid():
            return
        name = dlg.variable_name()
        self._suppress_reloads = True
        try:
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
        finally:
            self._suppress_reloads = False

        self._expanded_keys[chosen_target.key()] = True
        self._trigger_canvas_or_layout_refresh(chosen_target)
        self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())
        self.select_variable_row(chosen_target.key(), name)

    def remove_selected_variables(self) -> None:
        writable = [v for v in self._selected_variables() if not v.is_read_only]
        if not writable:
            return
        self._suppress_reloads = True
        try:
            for entry in writable:
                self.engine.remove_variable(entry.scope, entry.name)
                self._trigger_canvas_or_layout_refresh(entry.scope)
        finally:
            self._suppress_reloads = False
        self.reload_variables(auto_check=self.auto_check_checkbox.isChecked())

    def _trigger_canvas_or_layout_refresh(self, target: ScopeTarget) -> None:
        if self._is_cleaned_up:
            return
        if target.kind in (ScopeKind.LAYOUT, ScopeKind.LAYOUT_ITEM):
            if self._layout is not None and not is_deleted(self._layout):
                self._layout.refresh()
        elif not is_deleted(self.iface):
            canvas = self.iface.mapCanvas()
            if canvas is not None and not is_deleted(canvas):
                canvas.refreshAllLayers()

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
            exec_modal(menu, self.tree_view.viewport().mapToGlobal(pos))
            return

        if entry is None:
            return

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
            ref_act = menu.addAction(theme_icon("mActionRefresh.svg", OK_SVG), label)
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

        override_targets = self._narrower_override_targets(entry)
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
        copy_name = menu.addAction(theme_icon("mActionEditCopy.svg"), f"Copy @{entry.name}")
        copy_name.triggered.connect(lambda: QApplication.clipboard().setText(f"@{entry.name}"))
        copy_val = menu.addAction(theme_icon("mActionEditCopy.svg"), "Copy Value")
        copy_val.triggered.connect(lambda: QApplication.clipboard().setText(entry.value))

        exec_modal(menu, self.tree_view.viewport().mapToGlobal(pos))
