"""Build the plugin zip for QGIS (Plugins > Manage and Install Plugins > Install from ZIP).

    python scripts/build_zip.py            -> dist/olex_tools.<version>.zip

The name is <plugin>.<version>.zip: the QGIS plugin installer takes the plugin id from the zip
name up to the first dot, so a repository zip named olex_tools-0.1.0.zip would be listed as
"olex_tools-0" and would not match the installed plugin.
"""

import configparser
import os
import zipfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN = "olex_tools"


def main() -> str:
    meta = configparser.ConfigParser(interpolation=None)
    meta.read(os.path.join(REPO, PLUGIN, "metadata.txt"), encoding="utf-8")
    version = meta["general"]["version"]
    os.makedirs(os.path.join(REPO, "dist"), exist_ok=True)
    out = os.path.join(REPO, "dist", f"{PLUGIN}.{version}.zip")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for folder, dirs, files in os.walk(os.path.join(REPO, PLUGIN)):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for name in sorted(files):
                if name.endswith((".pyc", ".pyo")):
                    continue
                path = os.path.join(folder, name)
                zf.write(path, os.path.relpath(path, REPO).replace(os.sep, "/"))
    print(out)
    return out


if __name__ == "__main__":
    main()
