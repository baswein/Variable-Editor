PLUGIN_NAME = variable_o_rama
VERSION := $(shell sed -n 's/^version=//p' $(PLUGIN_NAME)/metadata.txt | head -n 1)
ZIP_PATH = dist/$(PLUGIN_NAME)-$(VERSION).zip
QGIS4_PYTHON ?= "/Applications/QGIS-final-4_4_1.app/Contents/MacOS/python3.12"
QGIS4_HOME ?= "/Applications/QGIS-final-4_4_1.app/Contents/Frameworks"
QGIS4_PYTHONPATH ?= "/Applications/QGIS-final-4_4_1.app/Contents/Resources/python"
QGIS3_PYTHON ?= "/Applications/QGIS 3-44.app/Contents/MacOS/python3.12"
QGIS3_HOME ?= "/Applications/QGIS 3-44.app/Contents/Frameworks"
QGIS3_PYTHONPATH ?= "/Applications/QGIS 3-44.app/Contents/Resources/python"

.PHONY: lint format-check test test-qgis4 test-qgis3 package clean

lint:
	ruff check variable_o_rama tests install.py
	ruff format --check variable_o_rama tests install.py

test-qgis4:
	PYTHONNOUSERSITE=1 PYTHONHOME=$(QGIS4_HOME) PYTHONPATH=$(QGIS4_PYTHONPATH) \
		HOME=/tmp QT_QPA_PLATFORM=offscreen $(QGIS4_PYTHON) tests/run_tests.py

test-qgis3:
	PYTHONNOUSERSITE=1 PYTHONHOME=$(QGIS3_HOME) PYTHONPATH=$(QGIS3_PYTHONPATH) \
		HOME=/tmp QT_QPA_PLATFORM=offscreen $(QGIS3_PYTHON) tests/run_tests.py

test: test-qgis4 test-qgis3

package:
	python3 install.py --zip $(ZIP_PATH)

clean:
	find . -name "__pycache__" -type d -exec rm -rf {} +
	rm -rf dist symbology-style.db user-history.db variable_o_rama.zip variable_editor.zip
