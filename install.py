#!/usr/bin/env python3
"""Install or package the Variable-o-Rama QGIS plugin."""

import argparse
import os
import platform
import shutil
import sys
import zipfile

REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
PLUGIN_SRC = os.path.join(REPO_ROOT, "variable_o_rama")


def default_plugins_dirs() -> list[str]:
    system = platform.system()
    home = os.path.expanduser("~")
    if system == "Darwin":
        base = os.path.join(home, "Library", "Application Support", "QGIS", "QGIS3", "profiles")
        base4 = os.path.join(home, "Library", "Application Support", "QGIS", "QGIS4", "profiles")
        candidates = [
            os.path.join(base, "default", "python", "plugins"),
            os.path.join(base4, "default", "python", "plugins"),
        ]
    elif system == "Windows":
        appdata = os.environ.get("APPDATA", home)
        candidates = [
            os.path.join(appdata, "QGIS", "QGIS3", "profiles", "default", "python", "plugins"),
            os.path.join(appdata, "QGIS", "QGIS4", "profiles", "default", "python", "plugins"),
        ]
    else:
        share = os.path.join(home, ".local", "share", "QGIS")
        candidates = [
            os.path.join(share, "QGIS3", "profiles", "default", "python", "plugins"),
            os.path.join(share, "QGIS4", "profiles", "default", "python", "plugins"),
        ]
    return candidates


def install_to_dir(plugins_dir: str, copy: bool = False) -> str:
    os.makedirs(plugins_dir, exist_ok=True)
    legacy = os.path.join(plugins_dir, "variable_editor")
    if os.path.islink(legacy) or os.path.isfile(legacy):
        os.unlink(legacy)
    elif os.path.isdir(legacy):
        shutil.rmtree(legacy)
    dest = os.path.join(plugins_dir, "variable_o_rama")
    if os.path.islink(dest) or os.path.isfile(dest):
        os.unlink(dest)
    elif os.path.isdir(dest):
        shutil.rmtree(dest)

    if copy:
        shutil.copytree(
            PLUGIN_SRC,
            dest,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
    else:
        os.symlink(PLUGIN_SRC, dest)
    return dest


def build_zip(output_path: str) -> str:
    out_dir = os.path.dirname(os.path.abspath(output_path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    root_license = os.path.join(REPO_ROOT, "LICENSE")
    pkg_license = os.path.join(PLUGIN_SRC, "LICENSE")
    copied_license = False
    if os.path.isfile(root_license) and not os.path.exists(pkg_license):
        shutil.copy2(root_license, pkg_license)
        copied_license = True
    try:
        with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for root, dirs, files in os.walk(PLUGIN_SRC):
                dirs[:] = [d for d in dirs if d != "__pycache__"]
                for fname in files:
                    if fname.endswith((".pyc", ".pyo")) or fname == ".DS_Store":
                        continue
                    full = os.path.join(root, fname)
                    rel = os.path.relpath(full, REPO_ROOT)
                    zf.write(full, rel)
    finally:
        if copied_license and os.path.exists(pkg_license):
            os.remove(pkg_license)
    return output_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Install or package Variable-o-Rama QGIS plugin.")
    parser.add_argument(
        "--target",
        help="Explicit QGIS python/plugins directory to install into.",
    )
    parser.add_argument(
        "--copy",
        action="store_true",
        help="Copy files instead of creating a symlink.",
    )
    parser.add_argument(
        "--zip",
        metavar="PATH",
        help="Build a QGIS Plugin Manager zip archive at PATH instead of installing.",
    )
    args = parser.parse_args()

    if args.zip:
        out = build_zip(args.zip)
        print(f"Created plugin archive: {out}")
        return 0

    if args.target:
        dest = install_to_dir(args.target, copy=args.copy)
        print(f"Installed to: {dest}")
        return 0

    candidates = default_plugins_dirs()
    existing = [p for p in candidates if os.path.isdir(os.path.dirname(os.path.dirname(p)))]
    targets = existing or [candidates[0]]
    for t in targets:
        dest = install_to_dir(t, copy=args.copy)
        print(f"Installed to: {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
