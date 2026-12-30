"""Main QGIS plugin entry point managing Main and Layout Designer Variable Editor docks."""

from __future__ import annotations

from typing import Optional

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import QDockWidget, QMainWindow, QMenu
from qgis.gui import QgsDockWidget

from .compat import QAction, is_deleted, qt_enum
from .core.engine import VariableEngine
from .ui.icons import plugin_icon
from .ui.variable_panel import VariablePanelWidget


class VariableEditorPlugin:
    """QGIS plugin adding Variable Editor docks to Main QGIS and Layout Designers."""

    PLUGIN_NAME = "Variable Editor"

    def __init__(self, iface) -> None:
        self.iface = iface
        self.engine = VariableEngine()
        self._disposed = False
        self._action: Optional[QAction] = None
        self._main_dock: Optional[QgsDockWidget] = None
        self._main_panel: Optional[VariablePanelWidget] = None
        # Map id(designer) -> (designer, dock, panel, target_menu, toggle_act)
        self._layout_docks: dict[int, tuple] = {}

    @staticmethod
    def _allowed_dock_areas():
        return (
            qt_enum(Qt, "DockWidgetArea", "LeftDockWidgetArea")
            | qt_enum(Qt, "DockWidgetArea", "RightDockWidgetArea")
            | qt_enum(Qt, "DockWidgetArea", "BottomDockWidgetArea")
        )

    def initGui(self) -> None:
        self._disposed = False
        icon = plugin_icon()
        self._action = QAction(icon, self.PLUGIN_NAME, self.iface.mainWindow())
        self._action.setCheckable(True)
        self._action.setToolTip("Show/Hide Variable Editor panel")
        self._action.triggered.connect(self._toggle_main_dock)

        self.iface.addPluginToMenu(self.PLUGIN_NAME, self._action)
        self.iface.addToolBarIcon(self._action)

        # Defer heavy tree population until the dock is shown
        self._main_panel = VariablePanelWidget(
            mode="main",
            iface=self.iface,
            engine=self.engine,
            defer_load=True,
        )
        self._main_dock = QgsDockWidget(self.PLUGIN_NAME, self.iface.mainWindow())
        self._main_dock.setObjectName("VariableEditorMainDock")
        self._main_dock.setAllowedAreas(self._allowed_dock_areas())
        self._main_dock.setWidget(self._main_panel)
        self._main_dock.visibilityChanged.connect(self._on_main_dock_visibility)
        self.iface.addDockWidget(
            qt_enum(Qt, "DockWidgetArea", "RightDockWidgetArea"), self._main_dock
        )
        self._action.setChecked(self._main_dock.isVisible())
        if self._main_dock.isVisible():
            self._main_panel.ensure_loaded()

        # Attach to any already-open layout designers and watch future ones
        self.iface.layoutDesignerOpened.connect(self._on_layout_designer_opened)
        self.iface.layoutDesignerWillBeClosed.connect(
            self._on_layout_designer_will_be_closed
        )
        for designer in self.iface.openLayoutDesigners():
            self._attach_to_designer(designer)

    def unload(self) -> None:
        self._disposed = True
        if not is_deleted(self.iface):
            for sig_name, slot in (
                ("layoutDesignerOpened", self._on_layout_designer_opened),
                ("layoutDesignerWillBeClosed", self._on_layout_designer_will_be_closed),
            ):
                sig = getattr(self.iface, sig_name, None)
                if sig is not None:
                    try:
                        sig.disconnect(slot)
                    except (TypeError, RuntimeError):
                        pass

        for key in list(self._layout_docks.keys()):
            self._detach_by_key(key)

        if self._main_panel is not None and not is_deleted(self._main_panel):
            self._main_panel.cleanup()
        self._main_panel = None

        if self._main_dock is not None and not is_deleted(self._main_dock):
            try:
                self._main_dock.visibilityChanged.disconnect(
                    self._on_main_dock_visibility
                )
            except (TypeError, RuntimeError):
                pass
            try:
                self._main_dock.hide()
                self._main_dock.setWidget(None)
            except RuntimeError:
                pass
            if not is_deleted(self.iface):
                try:
                    self.iface.removeDockWidget(self._main_dock)
                except RuntimeError:
                    pass
            try:
                self._main_dock.deleteLater()
            except RuntimeError:
                pass
        self._main_dock = None

        if self._action is not None and not is_deleted(self._action):
            if not is_deleted(self.iface):
                try:
                    self.iface.removePluginMenu(self.PLUGIN_NAME, self._action)
                except RuntimeError:
                    pass
                try:
                    self.iface.removeToolBarIcon(self._action)
                except RuntimeError:
                    pass
        self._action = None

    def _toggle_main_dock(self, checked: bool) -> None:
        if self._disposed or self._main_dock is None or is_deleted(self._main_dock):
            return
        self._main_dock.setVisible(checked)
        if checked:
            self._main_dock.raise_()
            if self._main_panel is not None and not is_deleted(self._main_panel):
                self._main_panel.ensure_loaded()

    def _on_main_dock_visibility(self, visible: bool) -> None:
        if self._disposed:
            return
        if self._action is not None and not is_deleted(self._action):
            self._action.setChecked(visible)
        if visible and self._main_panel is not None and not is_deleted(self._main_panel):
            self._main_panel.ensure_loaded()

    def _on_layout_designer_opened(self, designer) -> None:
        if not self._disposed:
            self._attach_to_designer(designer)

    def _on_layout_designer_will_be_closed(self, designer) -> None:
        if designer is not None:
            self._detach_by_key(id(designer))

    def _attach_to_designer(self, designer) -> None:
        if self._disposed or designer is None or is_deleted(designer):
            return
        key = id(designer)
        if key in self._layout_docks:
            return

        panel = VariablePanelWidget(
            mode="layout",
            iface=self.iface,
            designer=designer,
            layout=designer.layout(),
            engine=self.engine,
            defer_load=True,
        )
        dock = QgsDockWidget(self.PLUGIN_NAME, designer.window())
        dock.setObjectName("VariableEditorLayoutDock")
        dock.setAllowedAreas(self._allowed_dock_areas())
        dock.setWidget(panel)
        designer.addDockWidget(
            qt_enum(Qt, "DockWidgetArea", "RightDockWidgetArea"), dock
        )

        win = designer.window()
        if isinstance(win, QMainWindow) and not is_deleted(win):
            item_dock = self._find_item_properties_dock(win, dock)
            if item_dock is not None:
                win.tabifyDockWidget(item_dock, dock)
            dock.show()
            dock.raise_()

        if dock.isVisible():
            panel.ensure_loaded()

        toggle_act = dock.toggleViewAction()
        toggle_act.setIcon(plugin_icon())
        target_menu = self._find_layout_panels_menu(designer)
        if target_menu is not None and not is_deleted(target_menu):
            if toggle_act not in target_menu.actions():
                target_menu.addAction(toggle_act)

        self._layout_docks[key] = (designer, dock, panel, target_menu, toggle_act)

    @staticmethod
    def _find_item_properties_dock(
        win: QMainWindow, exclude_dock: QDockWidget
    ) -> Optional[QDockWidget]:
        try:
            docks = [
                d
                for d in win.findChildren(QDockWidget)
                if d is not exclude_dock and not is_deleted(d)
            ]
        except RuntimeError:
            return None
        for d in docks:
            obj_name = d.objectName().lower()
            if obj_name in ("mitemdock", "itemdock", "itempropertiesdock"):
                return d
        for d in docks:
            title = d.windowTitle().replace("&", "").strip().lower()
            if "item properties" in title:
                return d
        for d in docks:
            obj_name = d.objectName().lower()
            title = d.windowTitle().replace("&", "").strip().lower()
            if obj_name in ("mlayoutdock", "layoutdock") or title == "layout":
                return d
        return None

    @staticmethod
    def _find_layout_panels_menu(designer) -> Optional[QMenu]:
        view_menu = None
        try:
            view_menu = designer.viewMenu()
        except RuntimeError:
            view_menu = None
        if view_menu is None or is_deleted(view_menu):
            return None

        for act in view_menu.actions():
            sub = act.menu()
            if sub is not None and not is_deleted(sub):
                obj_name = sub.objectName().lower()
                text = act.text().replace("&", "").strip().lower()
                if "panel" in obj_name or "panel" in text:
                    return sub
        return view_menu

    def _detach_by_key(self, key: int) -> None:
        entry = self._layout_docks.pop(key, None)
        if entry is None:
            return
        designer, dock, panel, view_menu, toggle_act = entry
        if panel is not None and not is_deleted(panel):
            panel.cleanup()
        if (
            view_menu is not None
            and not is_deleted(view_menu)
            and toggle_act is not None
            and not is_deleted(toggle_act)
        ):
            try:
                view_menu.removeAction(toggle_act)
            except RuntimeError:
                pass
        if dock is not None and not is_deleted(dock):
            try:
                dock.hide()
                dock.setWidget(None)
            except RuntimeError:
                pass
            if designer is not None and not is_deleted(designer):
                try:
                    designer.removeDockWidget(dock)
                except RuntimeError:
                    pass
            try:
                dock.deleteLater()
            except RuntimeError:
                pass
