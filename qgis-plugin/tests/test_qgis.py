# SPDX-License-Identifier: GPL-2.0-or-later
"""Tests that need QGIS: the Processing algorithms and the plugin.

Run with the Python of a QGIS install, from the qgis-plugin folder:
    python -m unittest tests.test_qgis
Real files are read from the folder in OLEX_TESTDATA (default ../qgis-olex-testdata), when there.
"""

import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(REPO, "..", "olexfile", "tests"))

# Conda QGIS on Windows: after QgsApplication starts, pyexpat fails to load ("cannot run %1"),
# which breaks Processing's .ui files. Loading it first avoids that.
import pyexpat  # noqa: E402,F401

from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsApplication, QgsProject, QgsVectorLayer  # noqa: E402

_plugins = os.path.join(QgsApplication.pkgDataPath(), "python", "plugins")
if _plugins not in sys.path:
    sys.path.append(_plugins)
import processing  # noqa: E402
from processing.core.Processing import Processing  # noqa: E402

Processing.initialize()

from olex_tools import olexfile as ox  # noqa: E402
from olex_tools.provider import OlexProvider  # noqa: E402
from test_olexfile import DEPTH, SAMPLE  # noqa: E402

PROVIDER = OlexProvider()
QgsApplication.processingRegistry().addProvider(PROVIDER)

# BNG -> WGS84 normally uses the OSTN15 grid. A conda QGIS has no copy and cannot fetch it from
# cdn.proj.org when offline or behind a proxy, so the tests use the EPSG:1314 Helmert transform (a few metres).
HELMERT_1314 = (
    "+proj=pipeline +step +inv +proj=tmerc +lat_0=49 +lon_0=-2 +k=0.9996012717 +x_0=400000 "
    "+y_0=-100000 +ellps=airy +step +proj=push +v_3 +step +proj=cart +ellps=airy "
    "+step +proj=helmert +x=446.448 +y=-125.157 +z=542.06 +rx=0.15 +ry=0.247 +rz=0.842 "
    "+s=-20.489 +convention=position_vector +step +inv +proj=cart +ellps=WGS84 "
    "+step +proj=pop +v_3 +step +proj=unitconvert +xy_in=rad +xy_out=deg")


def use_helmert():
    from qgis.core import QgsCoordinateReferenceSystem as Crs
    ctx = QgsProject.instance().transformContext()
    ctx.addCoordinateOperation(Crs("EPSG:27700"), Crs("EPSG:4326"), HELMERT_1314)
    QgsProject.instance().setTransformContext(ctx)
TESTDATA = os.environ.get("OLEX_TESTDATA", os.path.join(REPO, "..", "qgis-olex-testdata"))
OUTPUTS = {k: "TEMPORARY_OUTPUT" for k in ("MARKS", "LINES", "AREAS", "CIRCLES", "NAMED_POSITIONS")}


def run_import(path, **kw):
    return processing.run("olex:importolex", {"INPUT": path, **OUTPUTS, **kw})


class TestImport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.path = os.path.join(cls.tmp.name, "sample.txt")
        with open(cls.path, "w", encoding=ox.ENCODING) as fh:
            fh.write(SAMPLE)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_sample(self):
        r = run_import(self.path)
        self.assertEqual(r["MARKS_COUNT"], 3)
        self.assertEqual(r["LINES_COUNT"], 1)
        self.assertEqual(r["AREAS_COUNT"], 1)
        self.assertEqual(r["CIRCLES_COUNT"], 1)
        self.assertEqual(r["NAMED_POSITIONS_COUNT"], 1)
        marks = r["MARKS"]
        self.assertEqual(marks.crs().authid(), "EPSG:4326")
        names = marks.fields().names()
        for field in ("symbol", "name", "notes", "time_utc", "issue", "object", "detail"):
            self.assertIn(field, names)
        kis = [f for f in marks.getFeatures() if f["detail"] == "CANTAT 3"]
        self.assertEqual(len(kis), 1)
        self.assertAlmostEqual(kis[0].geometry().asPoint().x(), 0.765 / 60)
        circle = next(r["CIRCLES"].getFeatures())
        self.assertAlmostEqual(circle["radius_m"], 18.8, delta=0.5)
        line = next(r["LINES"].getFeatures())
        self.assertEqual(line["colour"], "Rod")
        self.assertEqual(line["n_vertices"], 3)

    def test_export_round_trip(self):
        r = run_import(self.path)
        out = os.path.join(self.tmp.name, "round.gz")
        for key in ("MARKS", "LINES", "AREAS", "CIRCLES"):
            QgsProject.instance().addMapLayer(r[key])
        # each layer to its own file, then read back
        total = []
        for key in ("MARKS", "LINES", "AREAS", "CIRCLES"):
            path = os.path.join(self.tmp.name, f"{key}.gz")
            processing.run("olex:exportolex", {"INPUT": r[key], "NAME_FIELD": "name", "OUTPUT": path})
            back = ox.read_path(path)
            total.append((key, back.counts()))
            if key == "CIRCLES":
                self.assertEqual(back.blocks[0].rutetype, "Sirkel")
            if key == "MARKS":   # Fikspos survives the round trip
                self.assertEqual(sum(b.fikspos for b in back.blocks), 1)
            if key == "LINES":
                self.assertEqual(back.blocks[0].colour, "Rod")
                self.assertEqual(back.blocks[0].positions[0].time, 1280586205)
        self.assertEqual(dict(total), {"MARKS": {"mark": 3}, "LINES": {"line": 1}, "AREAS": {"area": 1},
                                       "CIRCLES": {"circle": 1}})
        QgsProject.instance().removeAllMapLayers()
        self.assertFalse(os.path.exists(out))

    def test_import_file_without_extension(self):
        # plotter exports are often saved with no extension (e.g. "VESSEL_20190116_plot")
        path = os.path.join(self.tmp.name, "olexplot_no_extension")
        with open(path, "w", encoding=ox.ENCODING) as fh:
            fh.write(SAMPLE)
        r = run_import(path)
        self.assertEqual(r["MARKS_COUNT"], 3)

    def test_export_self_intersecting_area(self):
        # plotter areas can cross themselves; the export must keep them, not refuse the layer
        layer = QgsVectorLayer("Polygon?crs=EPSG:4326&field=name:string", "bowtie", "memory")
        from qgis.core import QgsFeature, QgsGeometry
        f = QgsFeature(layer.fields())
        f.setAttributes(["bowtie"])
        f.setGeometry(QgsGeometry.fromWkt("POLYGON((-5.6 55.3,-5.5 55.4,-5.5 55.3,-5.6 55.4,-5.6 55.3))"))
        layer.dataProvider().addFeatures([f])
        self.assertFalse(next(layer.getFeatures()).geometry().isGeosValid())
        path = os.path.join(self.tmp.name, "bowtie.gz")
        processing.run("olex:exportolex", {"INPUT": layer, "NAME_FIELD": "name", "OUTPUT": path})
        self.assertEqual(ox.read_path(path).counts(), {"area": 1})

    def test_export_projected_layer_and_selection(self):
        layer = QgsVectorLayer("Point?crs=EPSG:27700&field=label:string&field=pen:integer", "pts", "memory")
        from qgis.core import QgsFeature, QgsGeometry, QgsPointXY
        feats = []
        for i, (x, y) in enumerate([(400000.0, 600000.0), (400030.0, 599990.0), (400130.0, 600090.0)]):
            f = QgsFeature(layer.fields())
            f.setAttributes([f"pen {i + 1}", i + 1])
            f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, y)))
            feats.append(f)
        layer.dataProvider().addFeatures(feats)
        QgsProject.instance().addMapLayer(layer)
        layer.selectByIds([1, 2])
        use_helmert()
        from qgis.core import QgsProcessingFeatureSourceDefinition
        path = os.path.join(self.tmp.name, "sel.gz")
        processing.run("olex:exportolex", {
            "INPUT": QgsProcessingFeatureSourceDefinition(layer.id(), selectedFeaturesOnly=True),
            "NAME_FIELD": "label", "NOTE_FIELDS": ["pen"], "SYMBOL": "Rødramme", "OUTPUT": path})
        back = ox.read_path(path)
        self.assertEqual(len(back.blocks), 2)
        # the order of selected features is not fixed: find pen 1 by name
        self.assertEqual(sorted(b.positions[0].name for b in back.blocks), ["pen 1", "pen 2"])
        p = next(b.positions[0] for b in back.blocks if b.positions[0].name == "pen 1")
        self.assertAlmostEqual(p.lat, 55.294114, delta=3e-4)   # BNG 400000 600000 -> WGS84
        self.assertAlmostEqual(p.lon, -2.001546, delta=3e-4)
        self.assertEqual(p.symbol, "Rødramme")
        self.assertEqual(p.name, "pen 1")
        pen1 = next(b for b in back.blocks if b.positions[0].name == "pen 1")
        self.assertEqual(pen1.notes, [["pen : 1"]])
        QgsProject.instance().removeAllMapLayers()


    def test_export_near_site(self):
        from qgis.core import QgsDistanceArea, QgsFeature, QgsGeometry, QgsPointXY, QgsProcessingFeatureSourceDefinition
        site = QgsPointXY(-5.6, 57.0)
        points = QgsVectorLayer("Point?crs=EPSG:4326&field=name:string", "points", "memory")
        lines = QgsVectorLayer("LineString?crs=EPSG:4326&field=name:string", "lines", "memory")
        shapes = {
            "point 500 m north": [(-5.6, 57.0045)],
            "point 1500 m north": [(-5.6, 57.0135)],
            "long line 300 m north": [(-5.9, 57.0027), (-5.3, 57.0027)],
            "far": [(-5.0, 58.0), (-5.01, 58.0)],
            "east": [(-5.57, 57.0)],
        }
        feats = []
        for name, pts in shapes.items():
            f = QgsFeature(points.fields())
            f.setAttributes([name])
            # one position: a point (for the points layer); more: a line
            geom = (QgsGeometry.fromPointXY(QgsPointXY(*pts[0])) if len(pts) == 1
                    else QgsGeometry.fromPolylineXY([QgsPointXY(*p) for p in pts]))
            f.setGeometry(geom)
            feats.append(f)
        points.dataProvider().addFeatures([f for f in feats if f.geometry().type() == 0])
        lines.dataProvider().addFeatures([f for f in feats if f.geometry().type() == 1])

        def export(layer, **kw):
            path = os.path.join(self.tmp.name, "near.txt")
            if os.path.exists(path):
                os.remove(path)
            processing.run("olex:exportolex", {"INPUT": layer, "NAME_FIELD": "name", "OUTPUT": path, **kw})
            return sorted(b.positions[0].name for b in ox.read_path(path).blocks)

        at_site = "-5.6,57.0 [EPSG:4326]"
        self.assertEqual(export(points, SITE_POINT=at_site, WITHIN=1000),
                         ["point 500 m north"])
        line_names = export(lines, SITE_POINT=at_site, WITHIN=1000)
        self.assertEqual(line_names, ["long line 300 m north"])
        whole = ox.read_path(os.path.join(self.tmp.name, "near.txt")).blocks[0]
        self.assertEqual(len(whole.positions), 2)                 # not cut at the circle
        self.assertAlmostEqual(whole.positions[0].lon, -5.9)
        with self.assertRaises(Exception):                       # nothing within 400 m
            export(points, SITE_POINT=at_site, WITHIN=400)
        self.assertEqual(len(export(points)), 3)                  # no site: everything

        # metres on the ellipsoid: just inside and just outside the true distance of "east"
        da = QgsDistanceArea()
        da.setEllipsoid("WGS84")
        d = da.measureLine(site, QgsPointXY(-5.57, 57.0))
        self.assertIn("east", export(points, SITE_POINT=at_site, WITHIN=d + 1))
        self.assertNotIn("east", export(points, SITE_POINT=at_site, WITHIN=d - 1))

        # a site picked from a layer in British National Grid: its selected feature only
        use_helmert()
        sites = QgsVectorLayer("Point?crs=EPSG:27700&field=site:string", "sites", "memory")
        far_site, our_site = QgsFeature(sites.fields()), QgsFeature(sites.fields())
        far_site.setAttributes(["elsewhere"])
        far_site.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(100000, 900000)))
        our_site.setAttributes(["ours"])
        bng = QgsGeometry.fromPointXY(site)
        from qgis.core import QgsCoordinateReferenceSystem as Crs, QgsCoordinateTransform
        bng.transform(QgsCoordinateTransform(Crs("EPSG:4326"), Crs("EPSG:27700"), QgsProject.instance()))
        our_site.setGeometry(bng)
        sites.dataProvider().addFeatures([far_site, our_site])
        QgsProject.instance().addMapLayer(sites)
        sites.selectByIds([2])
        self.assertEqual(export(points, SITE=QgsProcessingFeatureSourceDefinition(sites.id(), selectedFeaturesOnly=True),
                                WITHIN=1000), ["point 500 m north"])
        QgsProject.instance().removeAllMapLayers()


@unittest.skipUnless(os.path.isdir(TESTDATA), f"no test data in {TESTDATA}")
class TestRealFiles(unittest.TestCase):
    def test_kis_orca(self):
        path = os.path.join(TESTDATA, "Olex_KIS-ORCAv2026a.zip")
        if not os.path.exists(path):
            self.skipTest("KIS-ORCA file missing")
        r = run_import(path)
        self.assertEqual(r["LINES_COUNT"], 6388 + 4534)
        self.assertEqual(r["MARKS_COUNT"], 6607)
        lines = r["LINES"]
        found = [f["detail"] for f in lines.getFeatures("\"detail\" LIKE 'MULL COLL%' OR \"detail\" LIKE 'HIE S 1 17%'")]
        self.assertEqual(len(found), 4, found)

    def test_plotter_exports(self):
        expected = {
            # "<plotter file>.gz": {"mark": 0, "line": 0, "area": 0, "circle": 0},  add your own files
        }
        for name, counts in expected.items():
            path = os.path.join(TESTDATA, name)
            if not os.path.exists(path):
                continue
            r = run_import(path)
            got = {"mark": r["MARKS_COUNT"], "line": r["LINES_COUNT"], "area": r["AREAS_COUNT"],
                   "circle": r["CIRCLES_COUNT"]}
            self.assertEqual(got, counts, name)
            for key in ("LINES", "AREAS", "CIRCLES"):
                bad = [f.id() for f in r[key].getFeatures() if not f.geometry().isGeosValid()]
                # Olex areas are drawn by hand and can cross themselves; report, do not fail
                if bad:
                    print(f"\n{name} {key}: {len(bad)} invalid geometries (self-intersections)")


class TestDepth(unittest.TestCase):  # noqa: D101
    def test_depth_export(self):
        import gzip
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            path = os.path.join(tmp, "depth.gz")
            with open(path, "wb") as fh:
                fh.write(gzip.compress(DEPTH.encode(ox.ENCODING)))
            for cell, n in ((0, 4), (1000, 2)):
                out = os.path.join(tmp, f"d{cell}.gpkg")
                r = processing.run("olex:importolexdepth", {"INPUT": path, "CELL": cell, "OUTPUT": out})
                layer = QgsVectorLayer(r["OUTPUT"], "d", "ogr")
                self.assertEqual(layer.featureCount(), n)
                self.assertEqual(layer.crs().authid(), "EPSG:4326")
                del layer

    def test_depth_header(self):
        # made-up header and serial number
        import gzip
        from olex_tools.plugin import add_depth_layer
        text = ("# Eksport av ekte  Mandag 3/2-2025 07:05:09  Olex 12.1 sn4321\n"
                "# Format: lat lon dybde [ hardhet ] \n"
                "30.1000000 -5.1000000 20.00\n30.1000100 -5.1000000 21.00\n")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            path = os.path.join(tmp, "Testboat_export.gz")
            with open(path, "wb") as fh:
                fh.write(gzip.compress(text.encode(ox.ENCODING)))
            r = processing.run("olex:importolexdepth", {"INPUT": path, "CELL": 0, "OUTPUT": "TEMPORARY_OUTPUT"})
            self.assertEqual((r["SERIAL"], r["EXPORTED"], r["OLEX_VERSION"]), ("4321", "2025-02-03 07:05:09", "12.1"))
            added = add_depth_layer(r["OUTPUT"], "Testboat_export", 0, path=path)
            layer = added[0][1]
            self.assertEqual(layer.name(), "Testboat_export depths (sn4321, exported 2025-02-03 07:05)")
            md = layer.metadata()
            self.assertIn("Olex plotter serial number: 4321", md.abstract())
            self.assertIn("Exported: 2025-02-03 07:05:09", md.abstract())
            self.assertIn("sn4321", md.keywords().get("Olex", []))
            self.assertEqual(layer.customProperty("olex/serial"), "4321")
            # a binary store: no header, serial number from the file name, not repeated in the name
            store = os.path.join(tmp, "Testboat_sn4321.gz")
            with open(store, "wb") as fh:
                fh.write(gzip.compress(b"Format 3\x00" + bytes(16)))
            r = processing.run("olex:importolexdepth", {"INPUT": store, "CELL": 0, "OUTPUT": "TEMPORARY_OUTPUT"})
            self.assertEqual((r["SERIAL"], r["EXPORTED"]), ("4321", ""))
            QgsProject.instance().removeAllMapLayers()

    def test_depth_store(self):
        import gzip
        from test_olexfile import store_record
        recs = [(50.1, -2.1, 30.5), (50.100025, -2.0999, 31.2), (51.2, -3.3, 12.34)]
        data = ox.STORE_MAGIC + b"".join(store_record(la, lo, d, 0x08050000) for la, lo, d in recs)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            path = os.path.join(tmp, "store.gz")
            with open(path, "wb") as fh:
                fh.write(gzip.compress(data))
            for cell, n in ((0, 3), (1000, 2)):
                out = os.path.join(tmp, f"s{cell}.gpkg")
                r = processing.run("olex:importolexdepth", {"INPUT": path, "CELL": cell, "OUTPUT": out})
                layer = QgsVectorLayer(r["OUTPUT"], "s", "ogr")
                self.assertEqual(layer.featureCount(), n)
                if cell == 0:
                    f = sorted(layer.getFeatures(), key=lambda f: f["depth"])[0]
                    self.assertEqual(f["depth"], 12.34)
                    self.assertAlmostEqual(f.geometry().asPoint().y(), 51.2, delta=1e-7)
                del layer
            from qgis.core import QgsProcessingException
            with self.assertRaises(QgsProcessingException):
                run_import(path)

    def test_damaged_depth_file(self):
        import gzip
        from qgis.core import QgsProcessingException
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "cut.gz")
            data = gzip.compress(DEPTH.encode(ox.ENCODING) * 50)
            with open(path, "wb") as fh:
                fh.write(data[: len(data) // 2])   # gzip cut short
            with self.assertRaises(QgsProcessingException):
                processing.run("olex:importolexdepth", {"INPUT": path, "CELL": 0,
                                                        "OUTPUT": os.path.join(tmp, "o.gpkg")})

    def test_plot_tool_refuses_depth_file(self):
        import gzip
        from qgis.core import QgsProcessingException
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "depth.gz")
            with open(path, "wb") as fh:
                fh.write(gzip.compress(DEPTH.encode(ox.ENCODING)))
            with self.assertRaises(QgsProcessingException):
                run_import(path)


class TestPlugin(unittest.TestCase):
    def test_fill_colour(self):
        # QGIS reads '#rrggbbaa' as '#aarrggbb'; the area fill must be the Olex colour, see-through
        from qgis.core import QgsSymbolLayerUtils
        from olex_tools.plugin import _fill
        c = QgsSymbolLayerUtils.decodeColor(_fill("#ff0000"))
        self.assertEqual((c.red(), c.green(), c.blue(), c.alpha()), (255, 0, 0, 64))

    def test_plugin_loads_and_adds_layers(self):
        global PROVIDER
        from qgis.testing.mocked import get_iface
        import olex_tools
        from olex_tools.plugin import load_olex_file
        iface = get_iface()
        plugin = olex_tools.classFactory(iface)
        # the provider is already registered by this test module; check the GUI side only
        QgsApplication.processingRegistry().removeProvider(PROVIDER)
        plugin.initGui()
        self.assertEqual(len(plugin.actions), 2)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "sample.txt")
            with open(path, "w", encoding=ox.ENCODING) as fh:
                fh.write(SAMPLE)
            added = load_olex_file(path)
            self.assertEqual([t for t, _ in added], ["named positions", "marks", "lines", "circles", "areas"])
            group = QgsProject.instance().layerTreeRoot().findGroup("sample")
            self.assertIsNotNone(group)
            QgsProject.instance().removeAllMapLayers()
            QgsProject.instance().layerTreeRoot().removeAllChildren()
        plugin.unload()
        PROVIDER = OlexProvider()
        QgsApplication.processingRegistry().addProvider(PROVIDER)


if __name__ == "__main__":
    unittest.main()
