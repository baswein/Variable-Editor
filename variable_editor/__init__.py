"""Variable Editor plugin for QGIS 3.44+ and QGIS 4.x."""


def classFactory(iface):
    """QGIS plugin entry point."""
    from .plugin import VariableEditorPlugin

    return VariableEditorPlugin(iface)
