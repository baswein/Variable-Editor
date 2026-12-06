"""Offscreen UI tests for VariableTableModel, VariableEditDialog, and VariablePanelWidget."""

import unittest

from qgis.PyQt.QtCore import QObject, Qt, pyqtSignal
from qgis.PyQt.QtWidgets import QApplication, QDockWidget, QMainWindow, QMenu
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

from variable_editor import classFactory
from variable_editor.core.engine import VariableEngine
from variable_editor.core.scopes import ScopeKind, ScopeTarget
from variable_editor.ui.variable_dialog import VariableEditDialog
from variable_editor.ui.variable_model import VariableTableModel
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

    def test_main_panel_filter_inline_edit_check_and_refresh(self) -> None:
        panel = VariablePanelWidget(
            mode="main",
            project=self.project,
            engine=self.engine,
        )
        try:
            panel.auto_check_checkbox.setChecked(False)
            p_tgt = ScopeTarget.project_scope(self.project)
            self.engine.set_static_variable(p_tgt, "author", "Alice")
            self.engine.set_expression_variable(
                p_tgt, "pts_count", "layer_property('pts', 'feature_count')"
            )
            panel.reload_variables(auto_check=False)

            # Built-in hidden by default -> only our 2 custom variables
            self.assertEqual(panel.proxy_model.rowCount(), 2)

            # Search filter
            panel.search_edit.setText("author")
            self.assertEqual(panel.proxy_model.rowCount(), 1)
            panel.search_edit.clear()

            # Toggle built-in variables visible
            panel.show_builtin_checkbox.setChecked(True)
            self.assertGreater(panel.proxy_model.rowCount(), 5)
            panel.show_builtin_checkbox.setChecked(False)

            # Inline edit static value
            for row in range(panel.model.rowCount()):
                entry = panel.model.entry_at(row)
                if entry and entry.name == "author":
                    idx = panel.model.index(row, VariableTableModel.COL_VALUE)
                    self.assertTrue(
                        bool(panel.model.flags(idx) & Qt.ItemFlag.ItemIsEditable)
                    )
                    self.assertTrue(panel.model.setData(idx, "Bob"))
                    break
            self.assertEqual(p_tgt.read_custom_variables()["author"], "Bob")

            # Mutate layer -> Check detects change -> Refresh button highlights & updates
            f2 = QgsFeature(self.layer.fields())
            f2.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(1, 1)))
            self.layer.dataProvider().addFeatures([f2])

            panel.check_expressions()
            self.assertEqual(panel.refresh_btn.text(), "Refresh (1)")

            panel.refresh_expressions()
            self.assertEqual(panel.refresh_btn.text(), "Refresh")
            self.assertEqual(p_tgt.read_custom_variables()["pts_count"], "2")
        finally:
            panel.cleanup()

    def test_layout_panel_override_at_item_and_revert(self) -> None:
        p_tgt = ScopeTarget.project_scope(self.project)
        self.engine.set_static_variable(p_tgt, "map_note", "ProjectNote")

        panel = VariablePanelWidget(
            mode="layout",
            layout=self.layout,
            project=self.project,
            engine=self.engine,
        )
        try:
            panel.set_scope_kind(ScopeKind.LAYOUT_ITEM)
            itm_tgt = panel.current_target()
            self.assertEqual(itm_tgt.kind, ScopeKind.LAYOUT_ITEM)

            # Override inherited variable without typing name manually
            self.engine.set_static_variable(itm_tgt, "map_note", "ItemNote")
            panel.reload_variables(auto_check=False)

            entries = {e.name: e for e in panel.model.entries()}
            self.assertEqual(entries["map_note"].effective_value, "ItemNote")
            self.assertTrue(entries["map_note"].overrides_parent)

            # Select map_note row -> Remove button says "Revert"
            panel._reselect_by_name("map_note")
            panel._update_action_buttons()
            self.assertEqual(panel.remove_btn.text(), "Revert")
            panel.remove_selected_variable()

            entries_after = {e.name: e for e in panel.model.entries()}
            self.assertEqual(entries_after["map_note"].effective_value, "ProjectNote")
            self.assertFalse(entries_after["map_note"].overrides_parent)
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
                self._win.addDockWidget(
                    Qt.DockWidgetArea.RightDockWidgetArea, self._item_dock
                )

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

        # Use base QgsLayout (without .name()) just like QGIS C++ designer.layout()
        base_layout = QgsLayout(self.project)
        designer1 = FakeDesigner(base_layout)
        iface = FakeIface([designer1])
        plugin = classFactory(iface)
        plugin.initGui()

        self.assertIsNotNone(plugin._main_dock)
        self.assertEqual(len(plugin._layout_docks), 1)
        self.assertEqual(len(iface._toolbar_icons), 1)
        self.assertEqual(len(iface._plugin_menus), 1)

        # Verify layout dock is tabbed next to Item Properties and listed under View -> Panels
        _designer, layout_dock, _panel, _menu, toggle_act = plugin._layout_docks[id(designer1)]
        self.assertIn(layout_dock, designer1._win.tabifiedDockWidgets(designer1._item_dock))
        self.assertIn(toggle_act, designer1._panels_menu.actions())

        # Open a second designer dynamically, then close the first
        layout2 = QgsPrintLayout(self.project)
        layout2.setName("SecondLayout")
        designer2 = FakeDesigner(layout2)
        iface.layoutDesignerOpened.emit(designer2)
        self.assertEqual(len(plugin._layout_docks), 2)

        iface.layoutDesignerWillBeClosed.emit(designer1)
        self.assertEqual(len(plugin._layout_docks), 1)

        plugin.unload()
        self.assertIsNone(plugin._main_dock)
        self.assertEqual(len(plugin._layout_docks), 0)
        self.assertEqual(len(iface._toolbar_icons), 0)
        self.assertEqual(len(iface._plugin_menus), 0)

        QApplication.processEvents()
        designer1._win.deleteLater()
        designer2._win.deleteLater()
        iface._win.deleteLater()
        QApplication.processEvents()
