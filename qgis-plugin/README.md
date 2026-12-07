# Olex Tools for QGIS

A QGIS plugin that reads and writes [Olex](https://olex.no) plotter files.

- **Add Olex File…** (Vector › Olex, and a toolbar button) adds an Olex file as a group of
  layers: marks, lines, areas, circles and named positions. Lines and areas are coloured by
  their Olex colour, marks by their symbol. Large depth files are read in the background.
- **Export Layer to Olex File…** writes the features of a layer, or only the selected ones, to
  an Olex `.gz` file that a plotter can import.
- **Processing Toolbox › Olex**: "Import Olex file", "Export to Olex file" and "Import Olex
  depth data (text export or binary store)", for models and batch runs.

It reads plotter exports (`olexplot.gz`), plain text, the [KIS-ORCA](https://kis-orca.org/) subsea cable files for Olex,
Olex depth exports (text) and, **experimentally**, binary Olex depth stores (`Format 3`). Depth
data can be averaged into grid cells; 50 m cells turn about 5.6 million soundings into about
half a million points.

No extra Python packages are needed. Not for navigation.

## Install

From the QGIS plugin repository: Plugins › Manage and Install Plugins › search "Olex".
The plugin is marked experimental, so first tick Settings › "Show also Experimental Plugins".

From a zip: `python scripts/build_zip.py` writes `dist/olex_tools.<version>.zip`; install it
with Plugins › Manage and Install Plugins › Install from ZIP.

## Development

The file format code is the separate library in [../olexfile](../olexfile) (MIT licence).
The plugin carries a copy as `olex_tools/olexfile.py`. After changing the library, run
`python scripts/vendor_olexfile.py`.

Tests, with the Python of a QGIS install:

```
python -m unittest tests.test_qgis -v
```

## Licence

GPL-2.0-or-later. See [LICENSE](LICENSE). The vendored `olexfile.py` is MIT licensed.
