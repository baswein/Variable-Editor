"""Test runner for Variable Editor against real PyQGIS (QGIS 3.44+ and 4.x)."""

import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from qgis.core import QgsApplication  # noqa: E402


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="qgis_var_editor_test_") as profile_dir:
        app = QgsApplication([], True, profile_dir)
        app.initQgis()
        try:
            suite = unittest.defaultTestLoader.discover(
                start_dir=os.path.dirname(os.path.abspath(__file__)),
                pattern="test_*.py",
            )
            runner = unittest.TextTestRunner(verbosity=2)
            result = runner.run(suite)
            return 0 if result.wasSuccessful() else 1
        finally:
            app.processEvents()
            app.exitQgis()


if __name__ == "__main__":
    sys.exit(main())
