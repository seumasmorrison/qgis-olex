"""Tests for olex_tools/olexfile.py. Standard library only: python -m unittest discover tests"""

import gzip
import io
import math
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import olexfile as ox  # noqa: E402


def store_record(lat, lon, depth, flags):
    """One 16-byte record of a binary Olex depth store (see olexfile.py)."""
    return ox.STORE_RECORD.pack(round(lat / ox.STORE_UNIT), round(lon / ox.STORE_UNIT), depth, flags)


SAMPLE = """Ferdig forenklet

Rute uten navn
Plottsett 8
3010.5000000 -310.2500000 1280486157 Grønnramme
Navn harbour

Rute uten navn
Rutetype Linje
Linjefarge Rod
Plottsett 8
3020.1000000 -305.2000000 1280586205 Brunsirkel
Navn buoy
3020.0900000 -305.2600000 1562004665 Brunsirkel
3019.5000000 -306.9000000 1280586156 Brunsirkel
MTekst 0:pen grid
MTekst 1:second line

Rute uten navn
Rutetype Areal
Plottsett 8
3015.0000000 -308.0000000 1604078593 Garnstopp
3014.9400000 -308.0700000 1604078584 Garnstopp
3015.1400000 -308.6500000 1603964933 Garnstopp
3015.2000000 -308.5700000 1603977550 Garnstopp

Rute uten navn
Rutetype Sirkel
Plottsett 8
3000.0000000 -300.0000000 1533721638 Brunsirkel
3000.0100000 -300.0000000 1533721374 Brunsirkel
3000.0000000 -299.9840 1533721374 Brunsirkel
2999.9900000 -300.0000000 1533721374 Brunsirkel
3000.0000000 -300.0160 1533721374 Brunsirkel

Rute uten navn
Fikspos
3763.89100 .76500 1786406400 Gulramme
Navn Repeater
MTekst 0:Issue  : "20260811_KIS-ORCAv2026a_11-Aug-2026"
MTekst 1:Object : Repeater
MTekst 2:Detail : CANTAT 3
MTekst 0:Issue  : "second label"
MTekst 1:Object : Repeater

Rute uten navn
Rutetype Linje
3317.76200 -.62600 1786406400 Brunsirkel
3317.76200 -.62600 1786406400 Brunsirkel
"""


class TestParse(unittest.TestCase):
    def setUp(self):
        self.olex = ox.parse(SAMPLE)

    def test_counts(self):
        self.assertEqual(self.olex.header, ["Ferdig forenklet"])
        self.assertEqual(self.olex.counts(), {"mark": 3, "line": 1, "area": 1, "circle": 1})

    def test_kinds_in_order(self):
        self.assertEqual([b.kind for b in self.olex.blocks], ["mark", "line", "area", "circle", "mark", "mark"])

    def test_coordinates_are_minutes(self):
        mark = self.olex.blocks[0].positions[0]
        self.assertAlmostEqual(mark.lat, 3010.5 / 60)
        self.assertAlmostEqual(mark.lon, -310.25 / 60)
        self.assertEqual(mark.symbol, "Grønnramme")
        self.assertEqual(mark.name, "harbour")

    def test_numbers_without_leading_zero(self):
        kis = self.olex.blocks[4]
        self.assertAlmostEqual(kis.positions[0].lon, 0.765 / 60)
        self.assertAlmostEqual(self.olex.blocks[5].positions[0].lon, -0.626 / 60)
        self.assertEqual(kis.extra, [])

    def test_names_follow_their_vertex(self):
        line = self.olex.blocks[1]
        self.assertEqual([p.name for p in line.positions], ["buoy", None, None])
        self.assertEqual(line.colour, "Rod")

    def test_notes_split_at_zero(self):
        kis = self.olex.blocks[4]
        self.assertEqual(len(kis.notes), 2)
        self.assertEqual(kis.first_note_fields(),
                         {"Issue": "20260811_KIS-ORCAv2026a_11-Aug-2026", "Object": "Repeater", "Detail": "CANTAT 3"})
        self.assertTrue(kis.fikspos)
        self.assertEqual(self.olex.blocks[1].notes, [["pen grid", "second line"]])

    def test_circle(self):
        centre, ring, radius = ox.circle_parts(self.olex.blocks[3])
        self.assertEqual(len(ring), 4)
        self.assertAlmostEqual(radius, 18.8, delta=0.5)

    def test_rutetype_is_not_a_block(self):
        self.assertEqual(len(self.olex.blocks), 6)


class TestReadWrite(unittest.TestCase):
    def test_gzip_and_zip(self):
        raw = SAMPLE.encode(ox.ENCODING)
        gz = gzip.compress(raw)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("KIS-ORCA.gz", gz)
        for data in (raw, gz, buf.getvalue()):
            self.assertEqual(ox.parse(ox.read_bytes(data)).counts(), ox.parse(SAMPLE).counts())

    def test_depth_store_refused(self):
        with self.assertRaises(ValueError):
            ox.read_bytes(b"Format 3\x00" + b"\x00" * 32)

    def test_round_trip(self):
        olex = ox.parse(SAMPLE)
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("out.gz", "out.txt"):
                path = os.path.join(tmp, name)
                ox.write_path(olex, path)
                again = ox.read_path(path)
                self.assertEqual(again.header, olex.header)
                for a, b in zip(olex.blocks, again.blocks):
                    self.assertEqual((a.route, a.rutetype, a.colour, a.plottsett, a.fikspos, a.notes, a.names()),
                                     (b.route, b.rutetype, b.colour, b.plottsett, b.fikspos, b.notes, b.names()))
                    for p, q in zip(a.positions, b.positions):
                        self.assertAlmostEqual(p.lat, q.lat, places=9)
                        self.assertAlmostEqual(p.lon, q.lon, places=9)
                        self.assertEqual((p.time, p.symbol), (q.time, q.symbol))

    def test_latin1_text(self):
        olex = ox.parse(SAMPLE)
        text = ox.to_text(olex)
        self.assertIn("Grønnramme", text)
        self.assertEqual(text.encode(ox.ENCODING).decode(ox.ENCODING), text)

    def test_gzip_output_is_reproducible(self):
        olex = ox.parse(SAMPLE)
        with tempfile.TemporaryDirectory() as tmp:
            a, b = os.path.join(tmp, "a.gz"), os.path.join(tmp, "b.gz")
            ox.write_path(olex, a)
            ox.write_path(olex, b)
            with open(a, "rb") as fa, open(b, "rb") as fb:
                self.assertEqual(fa.read(), fb.read())


DEPTH = """# Eksport av ekte  Torsdag 15/4-2021 21:32:05  Olex 11.6 sn0000
# Format: lat lon dybde [ hardhet ] 
50.1000000 -2.1000000 30.50
50.1000000 -2.0999000 31.20 2.5
50.1000500 -2.0995000 29.80
56.0000000 -6.0000000 10.00
"""


class TestFileTypes(unittest.TestCase):
    def write(self, tmp, name, data):
        path = os.path.join(tmp, name)
        with open(path, "wb") as fh:
            fh.write(data)
        return path

    def test_sniff(self):
        with tempfile.TemporaryDirectory() as tmp:
            plot = self.write(tmp, "p.gz", gzip.compress(SAMPLE.encode(ox.ENCODING)))
            depth = self.write(tmp, "d.gz", gzip.compress(DEPTH.encode(ox.ENCODING)))
            store = self.write(tmp, "s.gz", gzip.compress(b"Format 3\x00" + bytes(64)))
            other = self.write(tmp, "o.txt", b"hello world" + bytes([10]) + b"second line" + bytes([10]))
            self.assertEqual([ox.sniff(p) for p in (plot, depth, store, other)],
                             ["plot", "depth_xyz", "depth_store", "unknown"])
            with self.assertRaises(ValueError):
                ox.read_path(depth)
            with self.assertRaises(ValueError):
                ox.read_path(store)

    def test_depth_header(self):
        # made-up header, serial number and boat name
        text = ("# Eksport av ekte  Mandag 3/2-2025 07:05:09  Olex 12.1 sn4321\n"
                "# Format: lat lon dybde [ hardhet ] \n"
                "30.1000000 -5.1000000 20.00\n")
        store_bytes = b"Format 3\x00" + bytes(32)
        with tempfile.TemporaryDirectory() as tmp:
            export = self.write(tmp, "export.gz", gzip.compress(text.encode(ox.ENCODING)))
            self.assertEqual(ox.depth_header(export), {
                "header": "Eksport av ekte  Mandag 3/2-2025 07:05:09  Olex 12.1 sn4321",
                "exported": "2025-02-03 07:05:09", "olex_version": "12.1", "serial": "4321",
                "source": "header"})
            store = self.write(tmp, "Testboat_sn4321_2025-02-03.gz", gzip.compress(store_bytes))
            self.assertEqual(ox.depth_header(store), {"serial": "4321", "source": "file name"})
            bare = self.write(tmp, "depths.gz", gzip.compress(store_bytes))
            self.assertEqual(ox.depth_header(bare), {})
            no_serial = self.write(tmp, "snapshot.txt", b"# Format: lat lon dybde\n30.1 -5.1 20.0\n")
            self.assertEqual(ox.depth_header(no_serial), {})        # 'snapshot' is not a serial number
            damaged = self.write(tmp, "cut_sn4321.gz", gzip.compress(text.encode(ox.ENCODING))[:20])
            self.assertEqual(ox.depth_header(damaged).get("serial"), "4321")   # from the name; no error

    def test_depth_points_and_cells(self):
        with tempfile.TemporaryDirectory() as tmp:
            depth = self.write(tmp, "d.gz", gzip.compress(DEPTH.encode(ox.ENCODING)))
            pts = list(ox.iter_depth(depth))
            self.assertEqual(len(pts), 4)
            self.assertEqual(pts[1], (50.1, -2.0999, 31.2, 2.5))
            cells = sorted(ox.bin_depth(pts, 1000.0), key=lambda c: c[0])
            self.assertEqual([c[5] for c in cells], [3, 1])
            self.assertAlmostEqual(cells[0][2], (30.5 + 31.2 + 29.8) / 3)
            self.assertEqual((cells[0][3], cells[0][4]), (29.8, 31.2))

    def test_depth_store(self):
        # synthetic binary store: 3 good records, one NaN depth, then a broken 7-byte tail
        recs = [(50.1, -2.1, 30.5, 0x08050000), (50.100025, -2.0999, 31.2, 0x08050000),
                (51.2, -3.3, 12.34, 0x08050011)]
        body = b"".join(store_record(*r) for r in recs) + store_record(55.0, -5.0, float("nan"), 0)
        data = ox.STORE_MAGIC + body + b"\x01" * 7
        with tempfile.TemporaryDirectory() as tmp:
            for name, blob in (("s.gz", gzip.compress(data)), ("s.bin", data)):
                path = self.write(tmp, name, blob)
                self.assertEqual(ox.sniff(path), "depth_store")
                self.assertEqual(ox.estimate_depth_points(path), 4)   # records, before skipping NaN
                pts = list(ox.iter_depth(path))
                self.assertEqual(len(pts), 3)
                for (lat, lon, depth, _), got in zip(recs, pts):
                    self.assertAlmostEqual(got[0], lat, delta=1e-7)    # 360/2**32 deg = 8e-8 deg
                    self.assertAlmostEqual(got[1], lon, delta=1e-7)
                    self.assertAlmostEqual(got[2], depth, places=4)
                    self.assertIsNone(got[3])
            zpath = os.path.join(tmp, "s.zip")
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr("depths.gz", gzip.compress(data))
            self.assertEqual(ox.sniff(zpath), "depth_store")
            self.assertEqual(len(list(ox.iter_depth(zpath))), 3)

    def test_depth_store_large_chunks(self):
        # more records than one read chunk, so records cross chunk boundaries
        n = 65536 + 1234
        body = b"".join(store_record(55.0 + i * 1e-6, -5.0, float(i % 100), 0) for i in range(n))
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write(tmp, "big.gz", gzip.compress(ox.STORE_MAGIC + body))
            pts = list(ox.iter_depth_store(path))
            self.assertEqual(len(pts), n)
            self.assertAlmostEqual(pts[-1][0], 55.0 + (n - 1) * 1e-6, delta=1e-7)
            self.assertEqual(pts[-1][2], float((n - 1) % 100))

    def test_bad_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, blob in (("bad.zip", b"PK\x03\x04" + b"junk" * 10), ("bad.gz", b"\x1f\x8b"),
                               ("empty.txt", b"")):
                path = self.write(tmp, name, blob)
                self.assertEqual(ox.sniff(path), "unknown", name)
                self.assertIsNone(ox.gzip_size(path))
            nan = self.write(tmp, "n.txt", b"# Format: lat lon dybde\n55.0 -5.0 nan\n95.0 -5.0 3.0\n55.0 -5.0 4.0\n")
            self.assertEqual(list(ox.iter_depth(nan)), [(55.0, -5.0, 4.0, None)])
        with self.assertRaises(ValueError):
            list(ox.bin_depth([(55.0, -5.0, 1.0, None)], 0))
        self.assertIsNone(ox.utc_text(10 ** 15))
        self.assertAlmostEqual(ox.distance_m((0.0, 0.0), (180.0, 0.0)), math.pi * ox.EARTH_RADIUS_M, delta=1)

    def test_written_values_stay_on_one_line(self):
        olex = ox.parse(SAMPLE)
        b = olex.blocks[1]
        b.route = "a\nb"
        b.positions[0].symbol = "Brun\rsirkel"
        b.notes = [["one\nMTekst 9:injected"]]
        b.extra = ["Ukjent 1", "Navn stray"]
        text = ox.to_text(olex)
        again = ox.parse(text)
        self.assertEqual(len(again.blocks), len(olex.blocks))
        self.assertEqual(again.blocks[1].notes, [["one MTekst 9:injected"]])
        self.assertIn("Ukjent 1", again.blocks[1].extra)
        self.assertNotIn("Navn stray", text)

    def test_stray_squares(self):
        squares = {(56, -6): 500000, (55, -6): 300000, (-89, 58): 3, (34, 135): 4,
                   (51, 4): 1200, (51, 5): 900, (52, 7): 40, (53, 7): 30}   # passages: not strays
        self.assertEqual(ox.stray_squares(squares), {(-89, 58): 3, (34, 135): 4})
        self.assertEqual(ox.stray_squares({(56, -6): 10, (40, 10): 10}), {})   # too large a share
        self.assertEqual(ox.stray_squares({}), {})

    def test_cells_follow_latitude(self):
        # a stray first point near the pole must not make the cells wide elsewhere
        pts = [(-88.2, 58.0, 30.0, None)] + [(56.0, -6.0 + i * 0.0009, 10.0, None) for i in range(10)]
        cells = list(ox.bin_depth(pts, 50.0))
        self.assertEqual(len(cells), 11)   # 0.0009 deg of longitude at 56 N is about 56 m

    def test_streaming_matches_string_parse(self):
        with tempfile.TemporaryDirectory() as tmp:
            plot = self.write(tmp, "p.gz", gzip.compress(SAMPLE.encode(ox.ENCODING)))
            self.assertEqual(ox.read_path(plot).counts(), ox.parse(SAMPLE).counts())


if __name__ == "__main__":
    unittest.main()
