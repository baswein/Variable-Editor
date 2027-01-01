"""Test runner for Variable-o-Rama against real PyQGIS (QGIS 3.44+ and 4.x)."""

import atexit
import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from qgis.core import QgsApplication


def main() -> int:
    profile_dir = tempfile.mkdtemp(prefix="qgis_var_editor_test_")
    app = QgsApplication([], False, profile_dir)
    app.initQgis()

    def _cleanup() -> None:
        app.processEvents()
        app.exitQgis()

    atexit.register(_cleanup)

    suite = unittest.defaultTestLoader.discover(
        start_dir=os.path.dirname(os.path.abspath(__file__)),
        pattern="test_*.py",
    )
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
