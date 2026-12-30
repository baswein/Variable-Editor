# Variable Editor

A QGIS plugin (`QGIS 3.34+` / Qt5 and `QGIS 4.x` / Qt6) to inspect, edit, override, and expression-bind QGIS variables across **Global**, **Project**, **Layer**, **Layout**, and **Layout Item** scopes.

## Features

- Dockable **Variable Editor** panels in both the main QGIS window and Print Layout Designers.
- Inspect inherited and built-in variables, override variables at narrower scopes, or bind variables to QGIS expressions (`QgsExpressionLineEdit`).
- Detect when expression-bound variables become stale and refresh them selectively or top-down (**Global → Project → Layer / Layout → Layout Item**).

## Development & Testing

```bash
make lint
make test
make package
```

## License

GNU General Public License v2.0 or later — see [LICENSE](LICENSE).
