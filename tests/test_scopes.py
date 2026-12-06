"""Tests for ScopeTarget read/write/remove and persistence."""

import os
import tempfile
import unittest

from qgis.PyQt.QtCore import QDate
from qgis.core import (
    QgsExpressionContextUtils,
    QgsLayout,
    QgsLayoutItemLabel,
    QgsPrintLayout,
    QgsProject,
    QgsVectorLayer,
)

from variable_editor.core.scopes import ScopeKind, ScopeTarget, normalize_value


class TestScopes(unittest.TestCase):
    def setUp(self) -> None:
        self.project = QgsProject.instance()
        self.project.clear()
        self._created_global_vars: list[str] = []

    def tearDown(self) -> None:
        g = ScopeTarget.global_scope()
        for name in self._created_global_vars:
            g.remove_variable(name)
        self.project.clear()

    def test_normalize_value(self) -> None:
        self.assertEqual(normalize_value(None), "")
        self.assertEqual(normalize_value(True), "true")
        self.assertEqual(normalize_value(False), "false")
        self.assertEqual(normalize_value(42), "42")
        self.assertEqual(normalize_value(QDate(2026, 5, 6)), "2026-05-06")

    def test_global_scope_crud(self) -> None:
        g = ScopeTarget.global_scope()
        self._created_global_vars.append("ve_test_global")
        g.set_variable("ve_test_global", "hello")
        g.set_expression("ve_test_global", "'hello'")

        self.assertEqual(g.read_custom_variables().get("ve_test_global"), "hello")
        self.assertEqual(g.read_expressions().get("ve_test_global"), "'hello'")

        self.assertTrue(g.remove_variable("ve_test_global"))
        self.assertNotIn("ve_test_global", g.read_custom_variables())
        self.assertNotIn("ve_test_global", g.read_expressions())

    def test_project_layer_layout_item_crud_and_qgz_roundtrip(self) -> None:
        layer = QgsVectorLayer("Point?crs=EPSG:4326", "pts", "memory")
        self.project.addMapLayer(layer)

        layout = QgsPrintLayout(self.project)
        layout.setName("MainLayout")
        layout.initializeDefaults()
        label = QgsLayoutItemLabel(layout)
        label.setId("TitleLabel")
        layout.addLayoutItem(label)
        self.project.layoutManager().addLayout(layout)

        p_tgt = ScopeTarget.project_scope(self.project)
        lyr_tgt = ScopeTarget.layer_scope(layer)
        lay_tgt = ScopeTarget.layout_scope(layout)
        itm_tgt = ScopeTarget.layout_item_scope(label)

        p_tgt.set_variable("p_var", "proj_val")
        p_tgt.set_expression("p_var", "'proj_' || 'val'")
        lyr_tgt.set_variable("lyr_var", 10)
        lyr_tgt.set_expression("lyr_var", "5 + 5")
        lay_tgt.set_variable("lay_var", "abc")
        lay_tgt.set_expression("lay_var", "'a' || 'bc'")
        itm_tgt.set_variable("itm_var", "xyz")
        itm_tgt.set_expression("itm_var", "'xyz'")

        with tempfile.TemporaryDirectory() as td:
            qgz_path = os.path.join(td, "roundtrip.qgz")
            self.assertTrue(self.project.write(qgz_path))
            self.project.clear()
            self.assertTrue(self.project.read(qgz_path))

            p2 = ScopeTarget.project_scope(self.project)
            self.assertEqual(p2.read_custom_variables()["p_var"], "proj_val")
            self.assertEqual(p2.read_expressions()["p_var"], "'proj_' || 'val'")

            layers = self.project.mapLayersByName("pts")
            self.assertEqual(len(layers), 1)
            lyr2 = ScopeTarget.layer_scope(layers[0])
            self.assertEqual(lyr2.read_custom_variables()["lyr_var"], "10")
            self.assertEqual(lyr2.read_expressions()["lyr_var"], "5 + 5")

            lay2_obj = self.project.layoutManager().layoutByName("MainLayout")
            self.assertIsNotNone(lay2_obj)
            lay2 = ScopeTarget.layout_scope(lay2_obj)
            self.assertEqual(lay2.read_custom_variables()["lay_var"], "abc")
            self.assertEqual(lay2.read_expressions()["lay_var"], "'a' || 'bc'")

            itm2_obj = lay2_obj.itemById("TitleLabel")
            self.assertIsNotNone(itm2_obj)
            itm2 = ScopeTarget.layout_item_scope(itm2_obj)
            self.assertEqual(itm2.read_custom_variables()["itm_var"], "xyz")
            self.assertEqual(itm2.read_expressions()["itm_var"], "'xyz'")

            # Remove from item and confirm clean removal
            self.assertTrue(itm2.remove_variable("itm_var"))
            self.assertNotIn("itm_var", itm2.read_custom_variables())
            self.assertNotIn("itm_var", itm2.read_expressions())
            self.assertEqual(
                QgsExpressionContextUtils.layoutItemScope(itm2_obj).hasVariable("itm_var"),
                False,
            )

    def test_scope_kind_ranks(self) -> None:
        self.assertLess(ScopeKind.GLOBAL.rank, ScopeKind.PROJECT.rank)
        self.assertLess(ScopeKind.PROJECT.rank, ScopeKind.LAYOUT.rank)
        self.assertLess(ScopeKind.LAYOUT.rank, ScopeKind.LAYOUT_ITEM.rank)

    def test_base_qgslayout_without_name_attribute(self) -> None:
        base_layout = QgsLayout(self.project)
        self.assertFalse(hasattr(base_layout, "name"))
        tgt = ScopeTarget.layout_scope(base_layout)
        self.assertTrue(tgt.key().startswith("layout:"))
        self.assertEqual(tgt.label(), "Layout")
        self.assertEqual(tgt.short_label(), "Layout (Untitled)")
        tgt.set_variable("base_var", "ok")
        self.assertEqual(tgt.read_custom_variables().get("base_var"), "ok")
