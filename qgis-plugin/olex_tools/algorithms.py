# SPDX-License-Identifier: GPL-2.0-or-later
"""Processing algorithms: import an Olex file, export features to an Olex file."""

import math
import os
import zipfile
import zlib

from qgis.core import (
    QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsCsException, QgsFeatureSink, QgsProcessing,
    QgsProcessingAlgorithm, QgsProcessingException, QgsProcessingParameterBoolean,
    QgsProcessingParameterEnum, QgsProcessingParameterFeatureSink, QgsProcessingParameterFeatureSource,
    QgsProcessingParameterField, QgsProcessingParameterFile, QgsProcessingParameterFileDestination,
    QgsProcessingParameterPoint, QgsRectangle,
    QgsProcessingParameterNumber, QgsProcessingParameterString, QgsProcessingOutputNumber,
    QgsProcessingOutputString, QgsProcessingLayerPostProcessorInterface,
    QgsFeature, QgsField, QgsFields, QgsGeometry, QgsPointXY,
)

from . import layers as ql
from . import olexfile as ox

WGS84 = QgsCoordinateReferenceSystem("EPSG:4326")
# "All files (*)", not (*.*): plotter exports often have no extension, and Processing rejects a
# file that does not match the filter.
FILE_FILTER = "Olex files (*.gz *.zip *.txt *.olexplot);;All files (*)"

from qgis.core import Qgis

# Scoped enum names where this QGIS has them (QGIS 4 drops the old names), else the 3.34 names.
_SOURCE = getattr(Qgis, "ProcessingSourceType", None)
SOURCE_POINT = _SOURCE.VectorPoint if _SOURCE else QgsProcessing.TypeVectorPoint
SOURCE_LINE = _SOURCE.VectorLine if _SOURCE else QgsProcessing.TypeVectorLine
SOURCE_POLYGON = _SOURCE.VectorPolygon if _SOURCE else QgsProcessing.TypeVectorPolygon
_FILE = getattr(Qgis, "ProcessingFileParameterBehavior", None)
FILE_BEHAVIOUR = _FILE.File if _FILE else QgsProcessingParameterFile.File
_NUMBER = getattr(Qgis, "ProcessingNumberParameterType", None)
NUMBER_DOUBLE = _NUMBER.Double if _NUMBER else QgsProcessingParameterNumber.Double
FAST_INSERT = QgsFeatureSink.Flag.FastInsert

try:
    _NO_CHECK = Qgis.InvalidGeometryCheck.NoCheck
except AttributeError:  # QGIS before 3.36
    from qgis.core import QgsFeatureRequest
    _NO_CHECK = QgsFeatureRequest.GeometryNoCheck


class ImportOlex(QgsProcessingAlgorithm):
    INPUT = "INPUT"
    SPLIT_NOTES = "SPLIT_NOTES"
    OUTPUTS = {name: name.upper() for name in ql.LAYERS}

    def name(self):
        return "importolex"

    def displayName(self):
        return "Import Olex file"

    def shortHelpString(self):
        return ("Reads an Olex plotter file (olexplot .gz, plain text, or a KIS-ORCA Olex zip) into "
                "layers in WGS84 (EPSG:4326):\n"
                "- marks: single positions (marks, repeaters, turbines)\n"
                "- lines: lines, routes and tow lines (Rutetype Linje or Strek)\n"
                "- areas: Rutetype Areal\n"
                "- circles: Rutetype Sirkel, with radius_m\n"
                "- named positions: line or area vertices that have a name (Navn)\n\n"
                "Notes (MTekst) are kept in 'notes'. With 'Make fields from Key : value notes' on, "
                "note lines such as KIS-ORCA's 'Detail : CABLE NAME' also become fields.\n\n"
                "Times are UTC. Not for navigation.")

    def createInstance(self):
        return ImportOlex()

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterFile(
            self.INPUT, "Olex file", behavior=FILE_BEHAVIOUR, fileFilter=FILE_FILTER))
        self.addParameter(QgsProcessingParameterBoolean(
            self.SPLIT_NOTES, "Make fields from 'Key : value' notes (KIS-ORCA labels)", defaultValue=True))
        for name in ql.LAYERS:
            self.addParameter(QgsProcessingParameterFeatureSink(
                self.OUTPUTS[name], ql.LAYER_TITLES[name].capitalize(),
                type=SOURCE_POINT if ql.GEOMETRY[name] == ql.WKB_POINT
                else SOURCE_LINE if ql.GEOMETRY[name] == ql.WKB_LINE
                else SOURCE_POLYGON,
                optional=True, createByDefault=True))
            self.addOutput(QgsProcessingOutputNumber(self.OUTPUTS[name] + "_COUNT",
                                                     f"Number of {ql.LAYER_TITLES[name]}"))

    def processAlgorithm(self, parameters, context, feedback):
        path = self.parameterAsFile(parameters, self.INPUT, context)
        if not path or not os.path.isfile(path):
            raise QgsProcessingException(f"File not found: {path}")
        feedback.pushInfo(f"Reading {path}")
        kind = ox.sniff(path)
        if kind in ("depth_xyz", "depth_store"):
            raise QgsProcessingException("This is an Olex depth file, not a plot file: "
                                         "use 'Import Olex depth data'.")
        try:
            olex = ox.read_path(path)
        except Exception as exc:   # bad zip, gzip, depth store ...
            raise QgsProcessingException(f"Could not read {path} as an Olex file: {exc}")
        if olex.header:
            feedback.pushInfo("Header: " + " / ".join(olex.header))
        feedback.pushInfo(f"{len(olex.blocks)} blocks: " +
                          ", ".join(f"{k} {v}" for k, v in sorted(olex.counts().items())))
        fields, feats = ql.features(olex, self.parameterAsBool(parameters, self.SPLIT_NOTES, context))
        results = {}
        for i, name in enumerate(ql.LAYERS):
            key = self.OUTPUTS[name]
            sink, dest = self.parameterAsSink(parameters, key, context, fields[name], ql.GEOMETRY[name], WGS84)
            results[key + "_COUNT"] = len(feats[name])
            if sink is None:
                continue
            for f in feats[name]:
                if feedback.isCanceled():
                    break
                sink.addFeature(f, FAST_INSERT)
            results[key] = dest
            if feedback.isCanceled():
                break
            feedback.setProgress(100.0 * (i + 1) / len(ql.LAYERS))
            feedback.pushInfo(f"{ql.LAYER_TITLES[name]}: {len(feats[name])}")
        return results


class ExportOlex(QgsProcessingAlgorithm):
    INPUT = "INPUT"
    NAME_FIELD = "NAME_FIELD"
    NOTE_FIELDS = "NOTE_FIELDS"
    SYMBOL = "SYMBOL"
    COLOUR = "COLOUR"
    PLOTTSETT = "PLOTTSETT"
    USE_OLEX_FIELDS = "USE_OLEX_FIELDS"
    SITE = "SITE"
    SITE_POINT = "SITE_POINT"
    WITHIN = "WITHIN"
    OUTPUT = "OUTPUT"
    COLOURS = list(ox.OLEX_COLOURS)

    def name(self):
        return "exportolex"

    def displayName(self):
        return "Export to Olex file"

    def shortHelpString(self):
        return ("Writes the features of a layer to an Olex plot file that an Olex plotter can import "
                "(a .gz file; choose .txt for plain text). Tick 'Selected features only' to export "
                "only the selection.\n\n"
                "Points become marks, lines become Olex lines (Rutetype Linje), polygons become Olex "
                "areas (Rutetype Areal). Multi-part features become one Olex object per part. "
                "Features are transformed to WGS84.\n\n"
                "Name field: written as the Olex name (Navn) of the mark, or of the first vertex of "
                "a line or area. Note fields: written as an Olex note (MTekst), one line per field, "
                "as 'field : value'.\n\n"
                "With 'Use Olex fields' on, a layer made by 'Import Olex file' keeps its own symbols, "
                "colours, plot sets, times and circles.\n\n"
                "Near a site only: give a site layer (tick 'Selected features only' to use one "
                "site), or type or click a site position, and a distance in metres. Only features "
                "that come within that distance of the site are written. A feature that comes "
                "within the distance is written whole: lines and areas are not cut. The distance is "
                "measured from the nearest point of the feature to the site (or to the edge of a "
                "site area), in metres on the ellipsoid. With no site, every feature is written.")

    def createInstance(self):
        return ExportOlex()

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterFeatureSource(
            self.INPUT, "Input layer",
            [SOURCE_POINT, SOURCE_LINE, SOURCE_POLYGON]))
        self.addParameter(QgsProcessingParameterField(
            self.NAME_FIELD, "Name field (Olex Navn)", parentLayerParameterName=self.INPUT, optional=True))
        self.addParameter(QgsProcessingParameterField(
            self.NOTE_FIELDS, "Note fields (Olex MTekst)", parentLayerParameterName=self.INPUT,
            optional=True, allowMultiple=True))
        self.addParameter(QgsProcessingParameterString(
            self.SYMBOL, "Symbol (for example Brunsirkel, Rødramme, Anker, Kryss)", defaultValue="Brunsirkel"))
        self.addParameter(QgsProcessingParameterEnum(
            self.COLOUR, "Line and area colour", options=self.COLOURS, defaultValue=self.COLOURS.index("Rod")))
        self.addParameter(QgsProcessingParameterString(
            self.PLOTTSETT, "Plot set (Plottsett)", defaultValue="8"))
        self.addParameter(QgsProcessingParameterBoolean(
            self.USE_OLEX_FIELDS, "Use Olex fields (symbol, colour, plottsett, time, rutetype) where the layer has them",
            defaultValue=True))
        self.addParameter(QgsProcessingParameterFeatureSource(
            self.SITE, "Near a site only: site layer (optional; tick 'Selected features only' for one site)",
            [SOURCE_POINT, SOURCE_POLYGON], optional=True))
        self.addParameter(QgsProcessingParameterPoint(
            self.SITE_POINT, "Near a site only: site position (optional; type or click on the map)",
            optional=True))
        self.addParameter(QgsProcessingParameterNumber(
            self.WITHIN, "Within (metres) of the site", type=NUMBER_DOUBLE, defaultValue=1000.0,
            minValue=0.0))
        self.addParameter(QgsProcessingParameterFileDestination(
            self.OUTPUT, "Olex file", fileFilter="Olex plot (*.gz);;Olex plain text (*.txt)"))

    def processAlgorithm(self, parameters, context, feedback):
        # Olex areas are often self-intersecting; the plotter does not mind, so do not let
        # Processing refuse or drop them. Put the setting back afterwards: the context is shared
        # with the next steps of a model.
        before = context.invalidGeometryCheck()
        context.setInvalidGeometryCheck(_NO_CHECK)
        try:
            return self._export(parameters, context, feedback)
        finally:
            context.setInvalidGeometryCheck(before)

    def _export(self, parameters, context, feedback):
        source = self.parameterAsSource(parameters, self.INPUT, context)
        if source is None:
            raise QgsProcessingException("No input layer")
        name_field = self.parameterAsString(parameters, self.NAME_FIELD, context) or None
        as_strings = getattr(self, "parameterAsStrings", None) or self.parameterAsFields   # 3.40+
        note_fields = as_strings(parameters, self.NOTE_FIELDS, context) or []
        symbol = self.parameterAsString(parameters, self.SYMBOL, context).strip() or "Brunsirkel"
        colour = self.COLOURS[self.parameterAsEnum(parameters, self.COLOUR, context)]
        plottsett = self.parameterAsString(parameters, self.PLOTTSETT, context).strip() or "8"
        use_olex = self.parameterAsBool(parameters, self.USE_OLEX_FIELDS, context)
        out_path = self.parameterAsFileOutput(parameters, self.OUTPUT, context)
        if not out_path:
            raise QgsProcessingException("No output file")
        if not out_path.lower().endswith((".gz", ".txt")):
            out_path += ".gz"

        xform = QgsCoordinateTransform(source.sourceCrs(), WGS84, context.transformContext())
        sites = self._sites(parameters, context)
        within = self.parameterAsDouble(parameters, self.WITHIN, context)
        near = site_filter(sites, within, context) if sites else None
        if near:
            feedback.pushInfo(f"Writing only features within {within:g} m of {len(sites)} site "
                              f"{'position' if len(sites) == 1 else 'positions or areas'}")
        outside = 0
        when = ox.now_seconds()
        olex = ox.OlexFile(header=["Ferdig forenklet"])
        total = max(1, source.featureCount())   # -1 when not known
        skipped = 0
        for i, feature in enumerate(source.getFeatures()):
            if feedback.isCanceled():
                break
            geom = feature.geometry()
            if geom.isNull():
                skipped += 1
                continue
            geom = type(geom)(geom)   # copy
            try:
                if geom.transform(xform) != 0:
                    raise QgsCsException("transform failed")
            except QgsCsException as exc:
                skipped += 1
                if skipped <= 5:
                    feedback.reportError(f"Feature {feature.id()}: could not transform to WGS84 ({exc})")
                continue
            if near and not near(geom):
                outside += 1
                continue
            name = ql._text(feature[name_field]) if name_field else None
            notes = []
            for nf in note_fields:
                value = ql._text(feature[nf])
                if value is not None:
                    notes.append(f"{nf} : {value}".replace("\n", " "))
            blocks = ql.feature_blocks(feature, geom, name=name, notes=notes, symbol=symbol, colour=colour,
                                       plottsett=plottsett, when=when, use_olex_fields=use_olex)
            if not blocks:
                skipped += 1
            olex.blocks.extend(blocks)
            feedback.setProgress(min(100.0, 100.0 * i / total))
        if feedback.isCanceled():
            raise QgsProcessingException("Cancelled: no file written")
        if near and not olex.blocks:
            raise QgsProcessingException(f"No features within {within:g} m of the site: no file written")
        if outside:
            feedback.pushInfo(f"Left out {outside} features more than {within:g} m from the site")
        ox.write_path(olex, out_path)
        feedback.pushInfo(f"Wrote {len(olex.blocks)} Olex objects to {out_path}" +
                          (f"; skipped {skipped} features with no usable geometry" if skipped else ""))
        return {self.OUTPUT: out_path}

    def _sites(self, parameters, context):
        """The site geometries in WGS84: the features of the site layer (its selection when
        'Selected features only' is ticked) and the typed or clicked site position."""
        sites = []
        if parameters.get(self.SITE) not in (None, ""):
            layer = self.parameterAsSource(parameters, self.SITE, context)
            if layer is not None:
                to_wgs84 = QgsCoordinateTransform(layer.sourceCrs(), WGS84, context.transformContext())
                for feature in layer.getFeatures():
                    geom = feature.geometry()
                    if geom.isNull() or geom.isEmpty():
                        continue
                    geom = QgsGeometry(geom)
                    geom.transform(to_wgs84)
                    sites.append(geom)
                if not sites:
                    raise QgsProcessingException("The site layer has no features (or none selected)")
        if parameters.get(self.SITE_POINT) not in (None, ""):
            point = self.parameterAsPoint(parameters, self.SITE_POINT, context, WGS84)
            sites.append(QgsGeometry.fromPointXY(point))
        return sites


def site_filter(sites, within_m, context):
    """A test keep(geometry) -> bool: True when a WGS84 geometry comes within within_m metres of any
    of the WGS84 site geometries. Each site gets an azimuthal equidistant projection centred on it,
    so distances near the site are in metres on the WGS84 ellipsoid to well under 1 % for the
    distances used here (a few km); a quick test on a box in degrees skips far features."""
    tests = []
    for site in sites:
        centre = site.centroid().asPoint()
        local_crs = QgsCoordinateReferenceSystem.fromProj(
            f"+proj=aeqd +lat_0={centre.y()} +lon_0={centre.x()} +datum=WGS84 +units=m +no_defs")
        to_local = QgsCoordinateTransform(WGS84, local_crs, context.transformContext())
        local_site = QgsGeometry(site)
        local_site.transform(to_local)
        box = site.boundingBox()
        dlat = within_m * 1.1 / 111000.0 + 1e-6
        top = min(89.9, max(abs(box.yMinimum()), abs(box.yMaximum())) + dlat)
        dlon = dlat / max(0.001, math.cos(math.radians(top)))
        box = QgsRectangle(box.xMinimum() - dlon, box.yMinimum() - dlat,
                           box.xMaximum() + dlon, box.yMaximum() + dlat)
        tests.append((box, to_local, local_site))

    def keep(geom):
        bounds = geom.boundingBox()
        for box, to_local, local_site in tests:
            if not bounds.intersects(box):
                continue
            local = QgsGeometry(geom)
            try:
                local.transform(to_local)
            except QgsCsException:
                continue
            if local.distance(local_site) <= within_m:
                return True
        return False

    return keep


class _DepthHeaderPostProcessor(QgsProcessingLayerPostProcessorInterface):
    """Puts the plotter serial number and export time in the metadata of the layer that
    Processing loads at the end of 'Import Olex depth data'."""
    instances = []   # Processing does not keep a reference: keep one until the layer is loaded

    def __init__(self, header, path):
        super().__init__()
        self.header, self.path = header, path

    def postProcessLayer(self, layer, context, feedback):
        ql.apply_depth_header(layer, self.header, self.path)

    @classmethod
    def create(cls, header, path):
        cls.instances = cls.instances[-20:] + [cls(header, path)]
        return cls.instances[-1]


class ImportOlexDepth(QgsProcessingAlgorithm):
    INPUT = "INPUT"
    CELL = "CELL"
    OUTPUT = "OUTPUT"
    SERIAL = "SERIAL"
    EXPORTED = "EXPORTED"
    OLEX_VERSION = "OLEX_VERSION"
    BATCH = 10000

    def name(self):
        return "importolexdepth"

    def displayName(self):
        return "Import Olex depth data (text export or binary store)"

    def shortHelpString(self):
        return ("Reads an Olex depth export: a text file (usually .gz) that starts with "
                "'# Format: lat lon dybde [ hardhet ]', one sounding a line. These files can hold "
                "millions of points.\n\n"
                "Cell size: 0 keeps every point. A cell size in metres averages the points in each "
                "cell into one point with the mean depth, the minimum and maximum depth and the "
                "number of points (for example 50 m turns 5.6 million points into about 0.5 million). "
                "Hardness is kept only when the cell size is 0.\n\n"
                "Depths are as the plotter recorded them (metres below the transducer or as set on "
                "the plotter), not Chart Datum. Write the output to a GeoPackage for large files. "
                "Binary depth stores (the plotter's own depth file, which starts with 'Format 3') are "
                "read too. That reader is EXPERIMENTAL: Olex does not publish the layout, and it was "
                "worked out from plotter files and checked against text exports of the same "
                "plotters. It gives position and depth only. Not for navigation.\n\n"
                "The plotter serial number, the export time (plotter clock) and the Olex version "
                "are read from the first line of a text export ('... 15/4-2021 21:32:05  Olex 11.6 "
                "sn1234') and go in the layer name and in Layer Properties › Metadata. A binary "
                "store has no header: the serial number is taken from the file name when it holds "
                "'sn<digits>'.")

    def createInstance(self):
        return ImportOlexDepth()

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterFile(
            self.INPUT, "Olex depth file (text export or binary store)", behavior=FILE_BEHAVIOUR,
            fileFilter=FILE_FILTER))
        self.addParameter(QgsProcessingParameterNumber(
            self.CELL, "Cell size in metres (0 = keep every point)", type=NUMBER_DOUBLE,
            defaultValue=0.0, minValue=0.0))
        self.addParameter(QgsProcessingParameterFeatureSink(
            self.OUTPUT, "Depth points", type=SOURCE_POINT))
        self.addOutput(QgsProcessingOutputString(self.SERIAL, "Plotter serial number"))
        self.addOutput(QgsProcessingOutputString(self.EXPORTED, "Export time (plotter clock)"))
        self.addOutput(QgsProcessingOutputString(self.OLEX_VERSION, "Olex version"))

    def processAlgorithm(self, parameters, context, feedback):
        path = self.parameterAsFile(parameters, self.INPUT, context)
        if not path or not os.path.isfile(path):
            raise QgsProcessingException(f"File not found: {path}")
        try:
            return self._import(path, parameters, context, feedback)
        except QgsProcessingException:
            raise
        except (OSError, EOFError, ValueError, zipfile.BadZipFile, zlib.error) as exc:   # damaged file
            raise QgsProcessingException(f"Could not read {os.path.basename(path)}: {exc}")

    def _import(self, path, parameters, context, feedback):
        kind = ox.sniff(path)
        if kind == "depth_store":
            feedback.pushWarning("Binary Olex depth store ('Format 3'): the reader is experimental "
                                 "(position and depth only). Check the result against the plotter.")
        if kind == "plot":
            raise QgsProcessingException("This is an Olex plot file; use 'Import Olex file'.")
        if kind not in ("depth_xyz", "depth_store"):
            raise QgsProcessingException("This does not look like Olex depth data: neither a text export "
                                         "('lat lon depth' lines) nor a binary store ('Format 3').")
        cell = self.parameterAsDouble(parameters, self.CELL, context)
        fields = QgsFields()
        for name in ("depth", "hardness", "depth_min", "depth_max"):
            fields.append(QgsField(name, ql._DOUBLE))
        fields.append(QgsField("n_points", ql._INT))
        sink, dest = self.parameterAsSink(parameters, self.OUTPUT, context, fields, ql.WKB_POINT, WGS84)
        if sink is None:
            raise QgsProcessingException("Could not create the output layer")
        estimate = ox.estimate_depth_points(path)
        feedback.pushInfo(f"About {estimate:,} points in {os.path.basename(path)}")
        header = ox.depth_header(path)
        if header:
            feedback.pushInfo(f"Olex {ql.depth_label(header) or 'depth data'}"
                              + (f", Olex {header['olex_version']}" if header.get("olex_version") else "")
                              + (" (serial number from the file name)" if header.get("source") == "file name" else ""))
        if context.willLoadLayerOnCompletion(dest):
            details = context.layerToLoadOnCompletionDetails(dest)
            if ql.depth_label(header):   # "Depth points" does not hold the file name: always add it
                details.name = f"{details.name} ({ql.depth_label(header)})"
            details.setPostProcessor(_DepthHeaderPostProcessor.create(header, path))
        written, read = 0, 0
        batch = []

        def flush():
            nonlocal batch
            if batch:
                sink.addFeatures(batch, FAST_INSERT)
                batch = []

        def counted(points):
            nonlocal read
            for p in points:
                read += 1
                if read % 100000 == 0:
                    if feedback.isCanceled():
                        return
                    feedback.setProgress(min(99.0, (50.0 if cell > 0 else 100.0) * read / max(1, estimate)))
                yield p

        if cell > 0:
            feedback.pushInfo(f"Averaging into {cell:g} m cells")
            rows = ((la, lo, d, None, dmin, dmax, n)
                    for la, lo, d, dmin, dmax, n in ox.bin_depth(counted(ox.iter_depth(path)), cell))
        else:
            rows = ((la, lo, d, h, d, d, 1) for la, lo, d, h in counted(ox.iter_depth(path)))
        squares = {}   # 1-degree squares -> points, to report stray positions at the end
        for la, lo, d, h, dmin, dmax, n in rows:
            if feedback.isCanceled():
                break
            sq = (int(la // 1), int(lo // 1))
            squares[sq] = squares.get(sq, 0) + n
            f = QgsFeature(fields)
            f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(lo, la)))
            f.setAttributes([round(d, 2), h, round(dmin, 2), round(dmax, 2), n])
            batch.append(f)
            written += 1
            if len(batch) >= self.BATCH:
                flush()
                if cell > 0 and written % 100000 == 0:
                    feedback.setProgress(min(99.0, 50.0 + 50.0 * written / max(1, read)))
        flush()
        feedback.pushInfo(f"Read {read:,} points, wrote {written:,}")
        stray = ox.stray_squares(squares)
        if stray:
            feedback.pushWarning(
                f"{sum(stray.values()):,} points lie far from the rest of the data, for example at "
                + ", ".join(f"{abs(la)}°{'N' if la >= 0 else 'S'} {abs(lo)}°{'E' if lo >= 0 else 'W'}" for la, lo in list(stray)[:5])
                + ". Some Olex depth stores hold a few such records; select and delete them if they are not real.")
        return {self.OUTPUT: dest, self.SERIAL: header.get("serial", ""),
                self.EXPORTED: header.get("exported", ""), self.OLEX_VERSION: header.get("olex_version", "")}
