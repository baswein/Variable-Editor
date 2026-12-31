# Variable Editor

A QGIS plugin (`QGIS 3.34+` / PyQt5 and `QGIS 4.x` / PyQt6) to inspect, edit, override, and expression-bind QGIS variables across **Global**, **Project**, **Layer**, **Layout**, and **Layout Item** scopes.

## Features

- **Main & Layout Designer Docks**: Adds synchronized **Variable Editor** docks in the main QGIS window (Global, Project, Layer) and Print Layout Designers (Global, Project, Layout, Layout Item), with a **Follow** toggle to track the active layer or selected layout item.
- **Search & Filter Options**: Filter variables by name, value, or expression, and toggle **Show built-in variables**, **Only changed expressions**, or **Auto-check expressions** from the options menu.
- **Edit & Override Scopes**: Inline-edit static values in the tree, **Add** new variables, **Edit** existing ones, **Override** inherited or built-in variables at narrower scopes, and **Remove / Revert** overrides (plus right-click **Copy `@name`** and **Copy Value**).
- **Expression-Bound Variables & Stale Detection**: Bind any variable to a QGIS expression (`QgsExpressionLineEdit` + Expression Builder), automatically flag variables whose evaluated values have changed, and update them with **Check**, **Refresh Selected**, or top-down **Refresh All** (**Global → Project → Layer / Layout → Layout Item**).

## Installation

- **From ZIP**: In QGIS, open **Plugins → Manage and Install Plugins... → Install from ZIP** and select `dist/variable_editor-<version>.zip`.
- **From source**: Run `python3 install.py` (or `python3 install.py --copy`) to install into your QGIS plugins directory, then enable **Variable Editor** in **Plugins → Manage and Install Plugins...**.

## Development & Testing

```bash
make lint
make test       # runs QGIS 4 and QGIS 3 test suites
make package
```

## License

GNU General Public License v2.0 or later — see [LICENSE](LICENSE).
