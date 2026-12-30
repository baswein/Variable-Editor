"""Offscreen UI tests for expandable tree model, dialog, panel, and plugin lifecycle."""

import unittest

from qgis.core import (
    QgsFeature,
    QgsGeometry,
    QgsLayout,
    QgsLayoutItemLabel,
    QgsPointXY,
    QgsPrintLayout,
    QgsProject,
    QgsVectorLayer,
)
from qgis.gui import (
    QgsDockWidget,
    QgsExpressionLineEdit,
    QgsFilterLineEdit,
    QgsLayoutItemComboBox,
    QgsMapLayerComboBox,
)
from qgis.PyQt.QtCore import QObject, Qt, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QApplication,
    QDockWidget,
    QHeaderView,
    QMainWindow,
    QMenu,
)

from variable_editor import classFactory
from variable_editor.compat import is_deleted, is_null_variant, qt_enum
from variable_editor.core.engine import VariableEngine
from variable_editor.core.scopes import ScopeTarget
from variable_editor.ui.variable_dialog import VariableEditDialog
from variable_editor.ui.variable_model import VariableTreeModel
from variable_editor.ui.variable_panel import VariablePanelWidget


class TestVariableUI(unittest.TestCase):
    def setUp(self) -> None:
        self.project = QgsProject.instance()
        self.project.clear()
        self.engine = VariableEngine()

        self.layer = QgsVectorLayer("Point?crs=EPSG:4326", "pts", "memory")
        f = QgsFeature(self.layer.fields())
        f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(0, 0)))
        self.layer.dataProvider().addFeatures([f])
        self.project.addMapLayer(self.layer)

        self.layout = QgsPrintLayout(self.project)
        self.layout.setName("TestLayout")
        self.layout.initializeDefaults()
        self.label = QgsLayoutItemLabel(self.layout)
        self.label.setId("Label1")
        self.layout.addLayoutItem(self.label)
        self.project.layoutManager().addLayout(self.layout)

    def tearDown(self) -> None:
        self.project.clear()

    def test_main_panel_tree_inline_edit_and_selective_or_full_refresh(self) -> None:
        panel = VariablePanelWidget(
            mode="main",
            project=self.project,
            engine=self.engine,
        )
        try:
            self.assertIsInstance(panel.layer_combo, QgsMapLayerComboBox)
            self.assertIsInstance(panel.search_edit, QgsFilterLineEdit)
            panel.auto_check_checkbox.setChecked(False)
            p_tgt = ScopeTarget.project_scope(self.project)
            lyr_tgt = ScopeTarget.layer_scope(self.layer)

            self.engine.set_static_variable(p_tgt, "author", "Alice")
            self.engine.set_expression_variable(
                p_tgt, "pts_count_a", "layer_property('pts', 'feature_count')"
            )
            self.engine.set_expression_variable(
                lyr_tgt, "pts_count_b", "layer_property('pts', 'feature_count') * 10"
            )
            panel.reload_variables(auto_check=False)

            # All columns should be interactive so the 2nd column (Value) resizes normally
            header = panel.tree_view.header()
            for col in range(VariableTreeModel.COL_STATUS + 1):
                self.assertEqual(header.sectionResizeMode(col), QHeaderView.ResizeMode.Interactive)
            header.resizeSection(VariableTreeModel.COL_VALUE, 210)
            self.assertEqual(panel.tree_view.columnWidth(VariableTreeModel.COL_VALUE), 210)

            # Top-level groups: Layer, Project, Global
            self.assertEqual(panel.proxy_model.rowCount(), 3)

            # Search filter keeps matching group + variable
            panel.search_edit.setText("author")
            self.assertEqual(panel.proxy_model.rowCount(), 1)
            panel.search_edit.clear()

            # Toggle built-in variables visible
            panel.show_builtin_checkbox.setChecked(True)
            p_idx = panel.proxy_model.mapFromSource(panel.model.index_for_scope_key(p_tgt.key()))
            self.assertGreater(panel.proxy_model.rowCount(p_idx), 5)
            panel.show_builtin_checkbox.setChecked(False)

            # Inline edit static value inside Project group
            author_src_idx = panel.model.index_for_variable(p_tgt.key(), "author")
            val_idx = author_src_idx.siblingAtColumn(VariableTreeModel.COL_VALUE)
            self.assertTrue(bool(panel.model.flags(val_idx) & Qt.ItemFlag.ItemIsEditable))
            self.assertTrue(panel.model.setData(val_idx, "Bob"))
            self.assertEqual(p_tgt.read_custom_variables()["author"], "Bob")

            # Mutate layer -> Check detects 2 stale variables across 2 levels
            f2 = QgsFeature(self.layer.fields())
            f2.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(1, 1)))
            self.layer.dataProvider().addFeatures([f2])

            panel.check_expressions()
            self.assertEqual(panel.refresh_all_btn.text(), "Refresh All (2)")

            # Group status column shows per-level notice
            p_status_idx = panel.model.index_for_scope_key(p_tgt.key()).siblingAtColumn(
                VariableTreeModel.COL_STATUS
            )
            self.assertEqual(panel.model.data(p_status_idx), "1 need refresh")

            # Select ONLY pts_count_a and Refresh Selected -> updates ONLY pts_count_a
            self.assertTrue(panel.select_variable_row(p_tgt.key(), "pts_count_a"))
            self.assertEqual(panel.refresh_selected_btn.text(), "Refresh Selected (1)")
            panel.refresh_selected_expressions()
            self.assertEqual(p_tgt.read_custom_variables()["pts_count_a"], "2")
            self.assertEqual(lyr_tgt.read_custom_variables()["pts_count_b"], "10")
            self.assertEqual(panel.refresh_all_btn.text(), "Refresh All (1)")

            # Refresh All updates remaining stale variable (pts_count_b)
            panel.refresh_all_expressions()
            self.assertEqual(lyr_tgt.read_custom_variables()["pts_count_b"], "20")
            self.assertEqual(panel.refresh_all_btn.text(), "Refresh All")
        finally:
            panel.cleanup()

    def test_layout_panel_group_refresh_override_and_revert(self) -> None:
        p_tgt = ScopeTarget.project_scope(self.project)
        self.engine.set_static_variable(p_tgt, "map_note", "ProjectNote")

        panel = VariablePanelWidget(
            mode="layout",
            layout=self.layout,
            project=self.project,
            engine=self.engine,
        )
        try:
            self.assertIsInstance(panel.item_combo, QgsLayoutItemComboBox)
            self.assertIsInstance(panel.search_edit, QgsFilterLineEdit)
            panel.auto_check_checkbox.setChecked(False)
            itm_tgt = ScopeTarget.layout_item_scope(self.label)

            # Override map_note at Item level
            self.engine.set_static_variable(itm_tgt, "map_note", "ItemNote")
            panel.reload_variables(auto_check=False)

            groups = {g.key: g for g in panel.model.groups()}
            itm_vars = {v.name: v for v in groups[itm_tgt.key()].variables}
            proj_vars = {v.name: v for v in groups[p_tgt.key()].variables}
            self.assertEqual(itm_vars["map_note"].value, "ItemNote")
            self.assertTrue(itm_vars["map_note"].overrides_parent)
            self.assertTrue(proj_vars["map_note"].is_overridden)

            # Select Item copy of map_note -> Remove button says "Revert"
            self.assertTrue(panel.select_variable_row(itm_tgt.key(), "map_note"))
            panel._update_action_buttons()
            self.assertEqual(panel.remove_btn.text(), "Revert")
            panel.remove_selected_variables()

            groups_after = {g.key: g for g in panel.model.groups()}
            self.assertNotIn("map_note", [v.name for v in groups_after[itm_tgt.key()].variables])
            proj_after = {v.name: v for v in groups_after[p_tgt.key()].variables}
            self.assertFalse(proj_after["map_note"].is_overridden)

            # Select a whole level group header and refresh just that level
            self.engine.set_expression_variable(
                p_tgt, "p_cnt", "layer_property('pts', 'feature_count')"
            )
            f2 = QgsFeature(self.layer.fields())
            f2.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(2, 2)))
            self.layer.dataProvider().addFeatures([f2])
            panel.check_expressions()
            self.assertTrue(panel.select_group_row(p_tgt.key()))
            panel._update_action_buttons()
            self.assertEqual(panel.refresh_selected_btn.text(), "Refresh Selected (1)")
            panel.refresh_selected_expressions()
            self.assertEqual(p_tgt.read_custom_variables()["p_cnt"], "2")

            # Verify narrow dock width even with a very long layout item name
            long_lbl = QgsLayoutItemLabel(self.layout)
            long_lbl.setId("A Very Long Layout Item Label Name That Must Not Stretch Dock")
            self.layout.addLayoutItem(long_lbl)
            panel.select_layout_item(long_lbl.uuid())
            self.assertLess(panel.minimumSizeHint().width(), 260)
        finally:
            panel.cleanup()

    def test_deferred_load_scroll_preservation_and_compat_helpers(self) -> None:
        self.assertEqual(
            qt_enum(Qt, "DockWidgetArea", "RightDockWidgetArea"),
            Qt.DockWidgetArea.RightDockWidgetArea,
        )
        self.assertTrue(is_null_variant(None))
        self.assertTrue(is_deleted(None))

        p_tgt = ScopeTarget.project_scope(self.project)
        for i in range(30):
            self.engine.set_static_variable(p_tgt, f"var_{i:02d}", str(i))

        panel = VariablePanelWidget(
            mode="main",
            project=self.project,
            engine=self.engine,
            defer_load=True,
        )
        try:
            self.assertEqual(panel.model.rowCount(), 0)
            panel.ensure_loaded()
            self.assertEqual(panel.model.rowCount(), 3)

            panel.resize(320, 220)
            panel.show()
            QApplication.processEvents()
            sb = panel.tree_view.verticalScrollBar()
            if sb.maximum() > 0:
                sb.setValue(min(40, sb.maximum()))
                saved = sb.value()
                panel.reload_variables(auto_check=False)
                QApplication.processEvents()
                self.assertEqual(sb.value(), saved)
            panel.close()
        finally:
            panel.cleanup()

    def test_variable_edit_dialog_static_and_expression(self) -> None:
        p_tgt = ScopeTarget.project_scope(self.project)
        lay_tgt = ScopeTarget.layout_scope(self.layout)
        dlg = VariableEditDialog(
            available_targets=[p_tgt, lay_tgt],
            initial_target=lay_tgt,
            engine=self.engine,
            name="map_note",
            static_value="Old",
            expression="2 + 3",
            lock_name=True,
            override_note="Overriding from Project",
        )
        self.assertIsInstance(dlg.expr_edit, QgsExpressionLineEdit)
        self.assertTrue(dlg.is_expression_mode())
        self.assertEqual(dlg.current_target().key(), lay_tgt.key())
        self.assertEqual(dlg.preview_label.text(), "5")
        dlg.close()

    def test_plugin_lifecycle_main_and_layout_docks(self) -> None:
        class FakeDesigner(QObject):
            def __init__(self, layout_obj):
                super().__init__()
                self._win = QMainWindow()
                self._layout = layout_obj
                self._view_menu = QMenu("View", self._win)
                self._panels_menu = self._view_menu.addMenu("Panels")
                self._item_dock = QDockWidget("Item Properties", self._win)
                self._item_dock.setObjectName("ItemDock")
                self._win.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self._item_dock)

            def window(self):
                return self._win

            def layout(self):
                return self._layout

            def viewMenu(self):
                return self._view_menu

            def addDockWidget(self, area, dock):
                self._win.addDockWidget(area, dock)

            def removeDockWidget(self, dock):
                self._win.removeDockWidget(dock)

        class FakeIface(QObject):
            currentLayerChanged = pyqtSignal(object)
            layoutDesignerOpened = pyqtSignal(object)
            layoutDesignerWillBeClosed = pyqtSignal(object)

            def __init__(self, initial_designers):
                super().__init__()
                self._win = QMainWindow()
                self._designers = list(initial_designers)
                self._toolbar_icons = []
                self._plugin_menus = []

            def mainWindow(self):
                return self._win

            def activeLayer(self):
                return None

            def mapCanvas(self):
                return None

            def addPluginToMenu(self, name, action):
                self._plugin_menus.append((name, action))

            def removePluginMenu(self, name, action):
                self._plugin_menus = [x for x in self._plugin_menus if x[1] is not action]

            def addToolBarIcon(self, action):
                self._toolbar_icons.append(action)

            def removeToolBarIcon(self, action):
                self._toolbar_icons = [x for x in self._toolbar_icons if x is not action]

            def addDockWidget(self, area, dock):
                self._win.addDockWidget(area, dock)

            def removeDockWidget(self, dock):
                self._win.removeDockWidget(dock)

            def openLayoutDesigners(self):
                return list(self._designers)

        base_layout = QgsLayout(self.project)
        designer1 = FakeDesigner(base_layout)
        iface = FakeIface([designer1])
        iface._win.show()
        designer1._win.show()
        QApplication.processEvents()

        plugin = classFactory(iface)
        plugin.initGui()
        QApplication.processEvents()

        self.assertIsInstance(plugin._main_dock, QgsDockWidget)
        self.assertTrue(plugin._main_dock.isVisible())
        self.assertEqual(len(plugin._layout_docks), 1)
        self.assertEqual(len(iface._toolbar_icons), 1)
        self.assertEqual(len(iface._plugin_menus), 1)

        _designer, layout_dock, _panel, _menu, toggle_act = plugin._layout_docks[id(designer1)]
        self.assertIsInstance(layout_dock, QgsDockWidget)
        self.assertTrue(layout_dock.isVisible())
        self.assertIn(layout_dock, designer1._win.tabifiedDockWidgets(designer1._item_dock))
        self.assertIn(toggle_act, designer1._panels_menu.actions())

        layout2 = QgsPrintLayout(self.project)
        layout2.setName("SecondLayout")
        designer2 = FakeDesigner(layout2)
        designer2._win.show()
        iface.layoutDesignerOpened.emit(designer2)
        QApplication.processEvents()
        self.assertEqual(len(plugin._layout_docks), 2)

        iface.layoutDesignerWillBeClosed.emit(designer1)
        self.assertEqual(len(plugin._layout_docks), 1)

        plugin.unload()
        self.assertTrue(plugin._disposed)
        self.assertIsNone(plugin._main_dock)
        self.assertEqual(len(plugin._layout_docks), 0)
        self.assertEqual(len(iface._toolbar_icons), 0)
        self.assertEqual(len(iface._plugin_menus), 0)

        QApplication.processEvents()
        designer1._win.deleteLater()
        designer2._win.deleteLater()
        iface._win.deleteLater()
        QApplication.processEvents()

    def test_builtin_override_gating_search_and_tooltip_escape(self) -> None:
        panel = VariablePanelWidget(
            mode="main",
            project=self.project,
            engine=self.engine,
        )
        try:
            panel.auto_check_checkbox.setChecked(False)
            p_tgt = ScopeTarget.project_scope(self.project)
            lyr_tgt = ScopeTarget.layer_scope(self.layer)

            # Empty group headers must hide when searching by level name
            panel.search_edit.setText("layer")
            self.assertEqual(panel.proxy_model.rowCount(), 0)
            panel.search_edit.clear()

            # Read-only Layer built-in cannot be overridden (no narrower scope exists)
            panel.show_builtin_checkbox.setChecked(True)
            self.assertTrue(panel.select_variable_row(lyr_tgt.key(), "layer_name"))
            panel._update_action_buttons()
            self.assertFalse(panel.override_action.isEnabled())

            # Read-only Project built-in CAN be overridden at Layer level
            self.assertTrue(panel.select_variable_row(p_tgt.key(), "project_title"))
            panel._update_action_buttons()
            self.assertTrue(panel.override_action.isEnabled())

            # Tooltip HTML is escaped
            self.engine.set_static_variable(p_tgt, "html_var", "<b>raw</b>")
            panel.reload_variables(auto_check=False)
            src_idx = panel.model.index_for_variable(p_tgt.key(), "html_var")
            tooltip = panel.model.data(src_idx, Qt.ItemDataRole.ToolTipRole)
            self.assertIn("&lt;b&gt;raw&lt;/b&gt;", tooltip)
        finally:
            panel.cleanup()
            panel.deleteLater()
            QApplication.processEvents()
