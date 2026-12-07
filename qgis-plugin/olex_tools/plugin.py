# SPDX-License-Identifier: GPL-2.0-or-later
"""The QGIS plugin: Processing provider, menu and toolbar actions."""

import os
import uuid

from qgis.core import (
    QgsApplication, QgsCategorizedSymbolRenderer, QgsFillSymbol, QgsLineSymbol, QgsMarkerSymbol,
    QgsProcessingAlgRunnerTask, QgsProcessingContext, QgsProcessingFeedback, QgsProcessingUtils, QgsProject, QgsRendererCategory, QgsSettings, QgsSingleSymbolRenderer, QgsVectorLayer,
)
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction, QFileDialog, QInputDialog, QMessageBox

from . import layers as ql
from . import olexfile as ox
from .algorithms import FILE_FILTER
from .provider import ICON, OlexProvider

MENU = "&Olex"
SETTINGS_DIR = "olex_tools/last_dir"


class OlexPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.provider = None
        self.actions = []
        self._tasks = []

    # -- life cycle ----------------------------------------------------------------------
    def initProcessing(self):
        self.provider = OlexProvider()
        QgsApplication.processingRegistry().addProvider(self.provider)

    def initGui(self):
        self.initProcessing()
        icon = QIcon(ICON)
        add = QAction(icon, "Add Olex File…", self.iface.mainWindow())
        add.setToolTip("Add an Olex plotter or KIS-ORCA file as layers")
        add.triggered.connect(self.add_olex_file)
        export = QAction(icon, "Export Layer to Olex File…", self.iface.mainWindow())
        export.setToolTip("Write the features (or the selection) of the current layer to an Olex file")
        export.triggered.connect(self.export_layer)
        for action in (add, export):
            self.iface.addPluginToVectorMenu(MENU, action)
            self.actions.append(action)
        self.iface.addVectorToolBarIcon(add)

    def unload(self):
        for action in self.actions:
            self.iface.removePluginVectorMenu(MENU, action)
            self.iface.removeVectorToolBarIcon(action)
        self.actions = []
        for task, _context, _feedback in list(self._tasks):   # running imports
            try:
                task.executed.disconnect()
                task.cancel()
            except (RuntimeError, TypeError):   # already finished and deleted
                pass
        self._tasks = []
        if self.provider is not None:
            QgsApplication.processingRegistry().removeProvider(self.provider)
            self.provider = None

    # -- actions -------------------------------------------------------------------------
    def add_olex_file(self):
        settings = QgsSettings()
        start = settings.value(SETTINGS_DIR, os.path.expanduser("~"))
        path, _ = QFileDialog.getOpenFileName(self.iface.mainWindow(), "Add Olex file", start, FILE_FILTER)
        if not path:
            return
        settings.setValue(SETTINGS_DIR, os.path.dirname(path))
        self.add_path(path)

    def add_path(self, path: str):
        """Check the file type, then import it in the background (Processing task)."""
        bar = self.iface.messageBar()
        try:
            kind = ox.sniff(path)
            estimate = ox.estimate_depth_points(path) if kind in ("depth_xyz", "depth_store") else 0
        except Exception as exc:
            QMessageBox.warning(self.iface.mainWindow(), "Olex", f"Could not read {path}:\n{exc}")
            return
        base = base_name(path)
        if kind in ("depth_xyz", "depth_store"):
            suggested = 0.0 if estimate <= LARGE_POINTS else 50.0
            what = ("a depth export" if kind == "depth_xyz" else
                    "a binary Olex depth store (EXPERIMENTAL reader: position and depth only;\n"
                    "check the result against the plotter)")
            cell, ok = QInputDialog.getDouble(
                self.iface.mainWindow(), "Olex depth data",
                f"{os.path.basename(path)} is {what},\nwith about {estimate:,} points.\n\n"
                "Average the points into cells of this size in metres\n"
                "(0 = keep every point; more than a million points make QGIS slow):",
                suggested, 0.0, 10000.0, 1)
            if not ok:
                return
            outputs = temp_outputs(base, ["OUTPUT"])
            self._run_task("olex:importolexdepth", {"INPUT": path, "CELL": cell, **outputs},
                           lambda results: self._added(path, add_depth_layer(results["OUTPUT"], base, cell,
                                                                             path=path)),
                           f"Olex depth {base}")
            bar.pushInfo("Olex", f"Reading {os.path.basename(path)} in the background")
            return
        if kind != "plot":
            QMessageBox.warning(self.iface.mainWindow(), "Olex",
                                f"{os.path.basename(path)} does not look like an Olex file.")
            return
        outputs = temp_outputs(base, [n.upper() for n in ql.LAYERS])
        self._run_task("olex:importolex", {"INPUT": path, "SPLIT_NOTES": True, **outputs},
                       lambda results: self._added(path, add_result_layers(results, base)),
                       f"Olex {base}")
        bar.pushInfo("Olex", f"Reading {os.path.basename(path)} in the background")

    def _added(self, path, added):
        summary = ", ".join(f"{layer.featureCount():,} {title}" for title, layer in added)
        self.iface.messageBar().pushSuccess("Olex", f"{os.path.basename(path)}: {summary or 'nothing found'}")

    def _run_task(self, alg_id, params, on_done, description):
        alg = QgsApplication.processingRegistry().createAlgorithmById(alg_id)
        if alg is None:
            QMessageBox.warning(self.iface.mainWindow(), "Olex", f"The Processing tool {alg_id} is not loaded.")
            return
        context = QgsProcessingContext()
        context.setProject(QgsProject.instance())
        feedback = QgsProcessingFeedback()
        task = QgsProcessingAlgRunnerTask(alg, params, context, feedback)
        task.setDescription(description)
        entry = (task, context, feedback)
        self._tasks.append(entry)

        def finished(ok, results):
            if entry in self._tasks:
                self._tasks.remove(entry)
            if ok and not feedback.isCanceled():
                try:
                    on_done(results)
                except Exception as exc:
                    QMessageBox.warning(self.iface.mainWindow(), "Olex", f"Could not add the layers:\n{exc}")
            elif feedback.isCanceled():
                self.iface.messageBar().pushInfo("Olex", f"{description}: cancelled")
            else:
                self.iface.messageBar().pushWarning(
                    "Olex", f"{description} failed: see the Processing log (View > Panels > Log Messages)")

        task.executed.connect(finished)
        QgsApplication.taskManager().addTask(task)

    def export_layer(self):
        import processing
        layer = self.iface.activeLayer()
        params = {}
        if isinstance(layer, QgsVectorLayer):
            params["INPUT"] = layer.id()
        processing.execAlgorithmDialog("olex:exportolex", params)


# -----------------------------------------------------------------------------------------
LARGE_POINTS = 1_000_000


def base_name(path: str) -> str:
    base = os.path.basename(path)
    for suffix in (".gz", ".zip", ".txt"):
        if base.lower().endswith(suffix):
            base = base[: -len(suffix)]
    return base


def temp_outputs(base: str, keys):
    """GeoPackage files in a new folder under the QGIS temporary folder, one per output.

    On disk rather than in memory, so big files do not fill the memory. QGIS deletes its
    temporary folder when it closes: save the layers (Export > Save Features As) to keep them."""
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in base)
    folder = os.path.join(QgsProcessingUtils.tempFolder(), "olex", f"{safe}_{uuid.uuid4().hex[:8]}")
    os.makedirs(folder, exist_ok=True)
    return {k: os.path.join(folder, f"{safe}_{k.lower()}.gpkg") for k in keys}


def load_olex_file(path: str, project: QgsProject = None, split_notes: bool = True, to_disk: bool = True):
    """Read an Olex plot file into layers (GeoPackages in the QGIS temporary folder, or memory
    layers), style them, and add them to the project in a group. Runs in this thread.

    Returns [(title, layer)] for the layers that have features."""
    import processing
    base = base_name(path)
    keys = [n.upper() for n in ql.LAYERS]
    outputs = temp_outputs(base, keys) if to_disk else {k: "TEMPORARY_OUTPUT" for k in keys}
    result = processing.run("olex:importolex", {"INPUT": path, "SPLIT_NOTES": split_notes, **outputs},
                            feedback=QgsProcessingFeedback())
    return add_result_layers(result, base, project)


def _as_layer(value, name, project: QgsProject = None):
    if isinstance(value, QgsVectorLayer):
        return value
    if isinstance(value, str) and value:
        layer = (project or QgsProject.instance()).mapLayer(value)
        if isinstance(layer, QgsVectorLayer):
            return layer
        return QgsVectorLayer(value, name, "ogr")
    return None


def add_result_layers(result, base: str, project: QgsProject = None):
    project = project or QgsProject.instance()
    group = project.layerTreeRoot().insertGroup(0, base)
    added = []
    # draw order, top first
    for name in ("named_positions", "marks", "lines", "circles", "areas"):
        layer = _as_layer(result.get(name.upper()), name, project)
        if layer is None or not layer.isValid() or layer.featureCount() == 0:
            continue
        title = ql.LAYER_TITLES[name]
        layer.setName(f"{base} {title}")
        style_layer(layer, name)
        project.addMapLayer(layer, False)
        node = group.addLayer(layer)
        if name == "named_positions":
            node.setItemVisibilityChecked(False)
        added.append((title, layer))
    if not added:
        project.layerTreeRoot().removeChildNode(group)
    return added


def add_depth_layer(value, base: str, cell: float, project: QgsProject = None, path: str = ""):
    project = project or QgsProject.instance()
    layer = _as_layer(value, "depth", project)
    if layer is None or not layer.isValid() or layer.featureCount() == 0:
        return []
    title = f"depths ({cell:g} m cells)" if cell > 0 else "depths"
    header = ox.depth_header(path) if path else {}
    layer.setName(f"{base} {title}{ql.depth_name_suffix(header)}")
    ql.apply_depth_header(layer, header, path)
    style_depth_layer(layer)
    project.addMapLayer(layer, False)
    project.layerTreeRoot().insertLayer(0, layer)
    return [(title, layer)]


def style_depth_layer(layer: QgsVectorLayer) -> None:
    """Small dots, coloured by depth in 8 equal-count classes (shallow light, deep dark blue)."""
    from qgis.core import QgsGradientColorRamp, QgsGraduatedSymbolRenderer, QgsClassificationQuantile
    from qgis.PyQt.QtGui import QColor
    sym = QgsMarkerSymbol.createSimple({"name": "circle", "size": "0.6", "outline_style": "no"})
    renderer = QgsGraduatedSymbolRenderer("depth")
    renderer.setSourceSymbol(sym)
    renderer.setSourceColorRamp(QgsGradientColorRamp(QColor("#d6f0ff"), QColor("#08306b")))
    renderer.setClassificationMethod(QgsClassificationQuantile())
    renderer.updateClasses(layer, 8)
    layer.setRenderer(renderer)


def _fill(colour: str, alpha: int = 64) -> str:
    """'#rrggbb' -> 'r,g,b,a'. QGIS reads an 8-digit hex colour as #AARRGGBB, not #RRGGBBAA."""
    c = colour.lstrip("#")
    return ",".join(str(int(c[i:i + 2], 16)) for i in (0, 2, 4)) + f",{alpha}"


def style_layer(layer: QgsVectorLayer, kind: str) -> None:
    """Colour lines and areas by their Olex colour, marks by their symbol."""
    if kind in ("lines", "areas", "circles"):
        values = sorted({v for v in layer.uniqueValues(layer.fields().indexFromName("colour")) if v})
        cats = []
        for value in values:
            colour = ox.OLEX_COLOURS.get(str(value), "#777777")
            if kind == "lines":
                sym = QgsLineSymbol.createSimple({"color": colour, "width": "0.5"})
            else:
                sym = QgsFillSymbol.createSimple({"color": _fill(colour), "outline_color": colour,
                                                  "outline_width": "0.4"})
            cats.append(QgsRendererCategory(value, sym, str(value)))
        if kind == "lines":
            default = QgsLineSymbol.createSimple({"color": "#555555", "width": "0.4"})
        else:
            default = QgsFillSymbol.createSimple({"color": _fill("#777777"), "outline_color": "#555555"})
        cats.append(QgsRendererCategory("", default, "other / no colour"))  # "" = all other values
        layer.setRenderer(QgsCategorizedSymbolRenderer("colour", cats))
    else:
        idx = layer.fields().indexFromName("symbol")
        values = sorted({str(v) for v in layer.uniqueValues(idx) if v})
        if len(values) > 40:
            layer.setRenderer(QgsSingleSymbolRenderer(QgsMarkerSymbol.createSimple(
                {"name": "circle", "color": "#e8590c", "size": "1.8"})))
        else:
            cats = []
            for value in values:
                low, colour = value.lower(), ql.symbol_colour(value)
                if "ramme" in low:     # Olex "frame": hollow square
                    props = {"name": "square", "color": "0,0,0,0", "outline_color": colour,
                             "outline_width": "0.4", "size": "1.6"}
                elif "kryss" in low:   # cross
                    props = {"name": "cross2", "color": colour, "outline_color": colour,
                             "outline_width": "0.4", "size": "1.8"}
                else:
                    props = {"name": "circle", "color": colour, "outline_color": "#333333",
                             "outline_width": "0.2", "size": "1.4"}
                sym = QgsMarkerSymbol.createSimple(props)
                cats.append(QgsRendererCategory(value, sym, value))
            other = QgsMarkerSymbol.createSimple({"name": "circle", "color": "#777777", "size": "1.4"})
            cats.append(QgsRendererCategory("", other, "other / no symbol"))  # "" = all other values
            layer.setRenderer(QgsCategorizedSymbolRenderer("symbol", cats))
    layer.triggerRepaint()
