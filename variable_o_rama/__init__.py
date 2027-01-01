"""Variable-o-Rama plugin for QGIS 3.34+ and QGIS 4.x."""


def classFactory(iface):
    """QGIS plugin entry point."""
    from .plugin import VariableORamaPlugin

    return VariableORamaPlugin(iface)
