"""Tests for VariableEngine: inheritance, overrides, expression checking, and top-down refresh."""

import unittest

from qgis.core import (
    QgsExpressionContextUtils,
    QgsFeature,
    QgsGeometry,
    QgsLayoutItemLabel,
    QgsPointXY,
    QgsPrintLayout,
    QgsProject,
    QgsVectorLayer,
)

from variable_editor.core.engine import CheckStatus, VariableEngine
from variable_editor.core.scopes import ScopeTarget, build_scope_chain


class TestVariableEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.project = QgsProject.instance()
        self.project.clear()
        self.engine = VariableEngine()

        self.layer = QgsVectorLayer("Point?crs=EPSG:4326&field=name:string", "cities", "memory")
        feat = QgsFeature(self.layer.fields())
        feat.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(0, 0)))
        feat.setAttributes(["Alpha"])
        self.layer.dataProvider().addFeatures([feat])
        self.project.addMapLayer(self.layer)

        self.layout = QgsPrintLayout(self.project)
        self.layout.setName("AtlasLayout")
        self.layout.initializeDefaults()
        self.label = QgsLayoutItemLabel(self.layout)
        self.label.setId("HeaderLabel")
        self.layout.addLayoutItem(self.label)
        self.project.layoutManager().addLayout(self.layout)

    def tearDown(self) -> None:
        g = ScopeTarget.global_scope()
        g.remove_variable("ve_shared")
        self.project.clear()

    def test_inheritance_override_and_revert(self) -> None:
        g = ScopeTarget.global_scope()
        p = ScopeTarget.project_scope(self.project)
        lay = ScopeTarget.layout_scope(self.layout)
        itm = ScopeTarget.layout_item_scope(self.label)

        self.engine.set_static_variable(g, "ve_shared", "from_global")
        self.engine.set_static_variable(p, "ve_shared", "from_project")
        self.engine.set_static_variable(lay, "ve_layout_only", "lay_val")

        # Viewing at Layout Item level sees both inherited and overridden variables
        entries = {e.name: e for e in self.engine.list_variables(itm, project=self.project)}
        self.assertEqual(entries["ve_shared"].effective_value, "from_project")
        self.assertFalse(entries["ve_shared"].defined_in_target)
        self.assertTrue(entries["ve_shared"].is_inherited)

        # Override ve_shared at Layout Item level
        self.engine.set_static_variable(itm, "ve_shared", "from_item")
        entries = {e.name: e for e in self.engine.list_variables(itm, project=self.project)}
        self.assertEqual(entries["ve_shared"].effective_value, "from_item")
        self.assertTrue(entries["ve_shared"].defined_in_target)
        self.assertTrue(entries["ve_shared"].overrides_parent)
        self.assertEqual(entries["ve_shared"].parent_value, "from_project")

        # Revert override at Layout Item -> restores Project value
        self.engine.remove_variable(itm, "ve_shared")
        entries = {e.name: e for e in self.engine.list_variables(itm, project=self.project)}
        self.assertEqual(entries["ve_shared"].effective_value, "from_project")
        self.assertFalse(entries["ve_shared"].defined_in_target)

    def test_override_builtin_variable(self) -> None:
        itm = ScopeTarget.layout_item_scope(self.label)
        entries = {e.name: e for e in self.engine.list_variables(itm, project=self.project)}
        self.assertIn("layout_name", entries)
        self.assertTrue(entries["layout_name"].is_read_only)

        self.engine.set_static_variable(itm, "layout_name", "CustomTitleOverride")
        entries = {e.name: e for e in self.engine.list_variables(itm, project=self.project)}
        self.assertEqual(entries["layout_name"].effective_value, "CustomTitleOverride")
        self.assertTrue(entries["layout_name"].defined_in_target)
        self.assertTrue(entries["layout_name"].overrides_parent)
        self.assertFalse(entries["layout_name"].is_read_only)

        # Verify actual QGIS expression context sees the override
        ctx = self.label.createExpressionContext()
        self.assertEqual(ctx.variable("layout_name"), "CustomTitleOverride")

    def test_expression_check_and_top_down_refresh(self) -> None:
        p = ScopeTarget.project_scope(self.project)
        lay = ScopeTarget.layout_scope(self.layout)

        # Project expression depends on feature count of 'cities'
        ok, val, err = self.engine.set_expression_variable(
            p, "city_count", "layer_property('cities', 'feature_count')"
        )
        self.assertTrue(ok, err)
        self.assertEqual(val, "1")

        # Layout expression depends on @city_count from Project
        ok2, val2, err2 = self.engine.set_expression_variable(
            lay, "city_label", "'Cities: ' || @city_count"
        )
        self.assertTrue(ok2, err2)
        self.assertEqual(val2, "Cities: 1")

        # Add a second feature to cities -> project variable becomes stale
        feat2 = QgsFeature(self.layer.fields())
        feat2.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(1, 1)))
        feat2.setAttributes(["Beta"])
        self.layer.dataProvider().addFeatures([feat2])

        chain = build_scope_chain(lay, project=self.project)
        checks = self.engine.check_expressions(chain)
        self.assertEqual(checks[(p.key(), "city_count")].status, CheckStatus.CHANGED)
        self.assertEqual(checks[(p.key(), "city_count")].evaluated_value, "2")
        # Stored value hasn't been mutated by check_expressions
        self.assertEqual(
            QgsExpressionContextUtils.projectScope(self.project).variable("city_count"),
            "1",
        )

        # Refresh updates Project first, then Layout picks up @city_count = 2
        summary = self.engine.refresh_expressions(chain)
        self.assertEqual(summary.updated_count, 2)
        self.assertEqual(summary.error_count, 0)
        self.assertEqual(
            QgsExpressionContextUtils.projectScope(self.project).variable("city_count"),
            "2",
        )
        self.assertEqual(
            QgsExpressionContextUtils.layoutScope(self.layout).variable("city_label"),
            "Cities: 2",
        )

        # Re-checking now reports UP_TO_DATE
        checks_after = self.engine.check_expressions(chain)
        self.assertEqual(
            checks_after[(p.key(), "city_count")].status, CheckStatus.UP_TO_DATE
        )
        self.assertEqual(
            checks_after[(lay.key(), "city_label")].status, CheckStatus.UP_TO_DATE
        )

    def test_invalid_expression_reports_error_without_losing_variable(self) -> None:
        p = ScopeTarget.project_scope(self.project)
        ok, _val, err = self.engine.set_expression_variable(p, "bad_var", "1 + )")
        self.assertFalse(ok)
        self.assertTrue(bool(err))
        entries = {e.name: e for e in self.engine.list_variables(p, project=self.project)}
        self.assertIn("bad_var", entries)
        self.assertEqual(entries["bad_var"].check_status, CheckStatus.ERROR)

    def test_list_scope_groups_notices_and_shadowing(self) -> None:
        p = ScopeTarget.project_scope(self.project)
        lay = ScopeTarget.layout_scope(self.layout)
        itm = ScopeTarget.layout_item_scope(self.label)

        self.engine.set_static_variable(p, "shared_title", "ProjectTitle")
        self.engine.set_static_variable(itm, "shared_title", "ItemTitle")
        self.engine.set_expression_variable(
            p, "proj_count", "layer_property('cities', 'feature_count')"
        )
        self.engine.set_expression_variable(
            lay, "lay_expr", "'Count=' || @proj_count"
        )

        # Mutate layer so proj_count becomes stale
        feat2 = QgsFeature(self.layer.fields())
        feat2.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(2, 2)))
        feat2.setAttributes(["Gamma"])
        self.layer.dataProvider().addFeatures([feat2])

        groups = self.engine.list_scope_groups(
            [ScopeTarget.global_scope(), p, lay, itm],
            check_now=True,
            narrowest_first=True,
        )
        by_key = {g.key: g for g in groups}

        # Narrowest-first ordering
        self.assertEqual(groups[0].key, itm.key())
        self.assertEqual(groups[-1].key, ScopeTarget.global_scope().key())

        # Project group has 1 changed expression variable notice
        self.assertEqual(by_key[p.key()].changed_count, 1)
        self.assertEqual(by_key[lay.key()].changed_count, 0)

        # Shadowing metadata on Project copy of shared_title
        proj_vars = {v.name: v for v in by_key[p.key()].variables}
        self.assertTrue(proj_vars["shared_title"].is_overridden)
        self.assertEqual(
            proj_vars["shared_title"].overridden_by_scope_label, itm.short_label()
        )
        itm_vars = {v.name: v for v in by_key[itm.key()].variables}
        self.assertTrue(itm_vars["shared_title"].overrides_parent)
        self.assertEqual(itm_vars["shared_title"].parent_value, "ProjectTitle")
