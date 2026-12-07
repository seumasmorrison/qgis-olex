"""Copy the olexfile library into the plugin as olex_tools/olexfile.py (run after changing the library).

    python scripts/vendor_olexfile.py

QGIS plugins cannot install packages, so the plugin carries its own copy, with the library's MIT
licence beside it as olex_tools/LICENSE-olexfile. The plugin as a whole is GPL-2.0-or-later.
"""

import os
import shutil

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(HERE, "..", "olexfile")
DST = os.path.join(HERE, "olex_tools")
HEADER = ("# Vendored copy of the olexfile library (MIT licence, see LICENSE-olexfile in this folder).\n"
          "# Do not edit here: edit ../olexfile and run scripts/vendor_olexfile.py.\n")

if __name__ == "__main__":
    with open(os.path.join(LIB, "src", "olexfile", "__init__.py"), encoding="utf-8") as fh:
        text = fh.read()
    with open(os.path.join(DST, "olexfile.py"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(HEADER + text)
    shutil.copyfile(os.path.join(LIB, "LICENSE"), os.path.join(DST, "LICENSE-olexfile"))
    print(DST)
