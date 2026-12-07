# SPDX-License-Identifier: GPL-2.0-or-later
"""Convert between parsed Olex blocks and QGIS features."""

import re
from typing import Dict, Iterable, List, Optional, Tuple

from qgis.core import (
    Qgis, QgsFeature, QgsField, QgsFields, QgsGeometry, QgsPointXY, QgsWkbTypes,
)
from qgis.core import QgsLayerMetadata

from . import olexfile as ox

try:   # QGIS 3.38 and later, and QGIS 4: QMetaType field types
    from qgis.PyQt.QtCore import QMetaType
    _STRING, _INT, _LONG, _DOUBLE = (QMetaType.Type.QString, QMetaType.Type.Int,
                                     QMetaType.Type.LongLong, QMetaType.Type.Double)
    QgsField("x", _STRING)
except Exception:   # QGIS 3.34 to 3.36
    from qgis.PyQt.QtCore import QVariant
    _STRING, _INT, _LONG, _DOUBLE = QVariant.String, QVariant.Int, QVariant.LongLong, QVariant.Double


LAYERS = ("marks", "lines", "areas", "circles", "named_positions")
LAYER_TITLES = {
    "marks": "marks", "lines": "lines", "areas": "areas", "circles": "circles",
    "named_positions": "named positions",
}
# Scoped enums (QGIS 3.30 and later): QGIS 4 drops the old QgsWkbTypes.Point style names.
WKB_POINT, WKB_LINE, WKB_POLYGON = Qgis.WkbType.Point, Qgis.WkbType.LineString, Qgis.WkbType.Polygon
GEOM_POINT, GEOM_LINE, GEOM_POLYGON = Qgis.GeometryType.Point, Qgis.GeometryType.Line, Qgis.GeometryType.Polygon
GEOMETRY = {
    "marks": WKB_POINT, "lines": WKB_LINE, "areas": WKB_POLYGON,
    "circles": WKB_POLYGON, "named_positions": WKB_POINT,
}
_COMMON = [("block", _INT), ("route", _STRING), ("rutetype", _STRING), ("colour", _STRING),
           ("plottsett", _STRING), ("symbol", _STRING), ("name", _STRING), ("notes", _STRING),
           ("time", _LONG), ("time_utc", _STRING)]
_EXTRA = {
    "marks": [("fikspos", _INT), ("from_line", _INT)],
    "lines": [("n_vertices", _INT), ("length_m", _DOUBLE), ("time_last_utc", _STRING)],
    "areas": [("n_vertices", _INT), ("area_m2", _DOUBLE)],
    "circles": [("radius_m", _DOUBLE), ("centre_lon", _DOUBLE), ("centre_lat", _DOUBLE)],
    "named_positions": [("vertex", _INT)],
}


def field_name(key: str) -> str:
    """A note key such as 'Detail' or 'Tel' as a field name: 'detail', 'tel'."""
    name = re.sub(r"[^0-9a-zA-Z]+", "_", key.strip().lower()).strip("_")
    return name or "key"


def note_keys(olex: ox.OlexFile, min_share: float = 0.2) -> List[Tuple[str, str]]:
    """[(key, field name)] of 'Key : value' note lines common enough to become fields.

    A key becomes a field when it appears in the first note of at least min_share of the
    blocks that have notes (KIS-ORCA: Issue, Object, Detail, Contact, Status, Tel)."""
    with_notes = [b for b in olex.blocks if b.notes]
    if not with_notes:
        return []
    count: Dict[str, int] = {}
    order: List[str] = []
    for b in with_notes:
        for k in b.first_note_fields():
            if k not in count:
                order.append(k)
            count[k] = count.get(k, 0) + 1
    reserved = {n for n, _ in _COMMON} | {n for v in _EXTRA.values() for n, _ in v}
    out, used = [], set()
    for k in order:
        if count[k] >= min_share * len(with_notes):
            name = field_name(k)
            if name in reserved:
                name = "note_" + name
            while name in used:
                name += "_"
            used.add(name)
            out.append((k, name))
    return out[:30]


def fields_for(layer: str, keys: List[Tuple[str, str]]) -> QgsFields:
    fields = QgsFields()
    for name, kind in _COMMON + _EXTRA[layer]:
        fields.append(QgsField(name, kind))
    if layer != "named_positions":
        for _, name in keys:
            fields.append(QgsField(name, _STRING))
    return fields


def _pt(p) -> QgsPointXY:
    return QgsPointXY(p.lon, p.lat)


def _length_m(points) -> float:
    return sum(ox.distance_m((a.lon, a.lat), (b.lon, b.lat)) for a, b in zip(points, points[1:]))


def _area_m2(points) -> float:
    """Approximate area of a small lon/lat ring in square metres (local equirectangular)."""
    import math
    lat0 = math.radians(sum(p.lat for p in points) / len(points))
    k = ox.EARTH_RADIUS_M * math.pi / 180.0
    xy = [(p.lon * k * math.cos(lat0), p.lat * k) for p in points]
    s = sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(xy, xy[1:] + xy[:1]))
    return abs(s) / 2.0


def features(olex: ox.OlexFile, split_notes: bool = True) -> Tuple[Dict[str, QgsFields], Dict[str, List[QgsFeature]]]:
    """QGIS fields and features (EPSG:4326) for each output layer."""
    keys = note_keys(olex) if split_notes else []
    fields = {name: fields_for(name, keys) for name in LAYERS}
    out: Dict[str, List[QgsFeature]] = {name: [] for name in LAYERS}

    def make(layer: str, block: ox.Block, geom: QgsGeometry, first: ox.Position, extra: dict) -> None:
        f = QgsFeature(fields[layer])
        f.setGeometry(geom)
        values = {
            "block": block.line_number, "route": block.route, "rutetype": block.rutetype,
            "colour": block.colour, "plottsett": block.plottsett, "symbol": first.symbol,
            "name": block.names() or None, "notes": block.note_text() or None,
            "time": first.time, "time_utc": ox.utc_text(first.time),
        }
        values.update(extra)
        if keys:
            nf = block.first_note_fields()
            for k, name in keys:
                values[name] = nf.get(k)
        for name, value in values.items():
            i = fields[layer].indexFromName(name)
            if i >= 0:
                f.setAttribute(i, value)
        out[layer].append(f)

    for b in olex.blocks:
        kind = b.kind
        if kind == "empty":
            continue
        unique = b.unique_positions()
        first = b.positions[0]
        if kind == "mark":
            make("marks", b, QgsGeometry.fromPointXY(_pt(first)), first,
                 {"fikspos": int(b.fikspos), "from_line": int(len(b.positions) > 1)})
        elif kind == "line":
            make("lines", b, QgsGeometry.fromPolylineXY([_pt(p) for p in unique]), first,
                 {"n_vertices": len(unique), "length_m": round(_length_m(unique), 1),
                  "time_last_utc": ox.utc_text(b.positions[-1].time)})
        elif kind == "area":
            ring = [_pt(p) for p in unique]
            if ring[0] != ring[-1]:
                ring.append(ring[0])
            make("areas", b, QgsGeometry.fromPolygonXY([ring]), first,
                 {"n_vertices": len(unique), "area_m2": round(_area_m2(unique), 1)})
        elif kind == "circle":
            centre, ring, radius = ox.circle_parts(b)
            pts = [QgsPointXY(x, y) for x, y in ring]
            if pts[0] != pts[-1]:
                pts.append(pts[0])
            make("circles", b, QgsGeometry.fromPolygonXY([pts]), first,
                 {"radius_m": round(radius, 2), "centre_lon": centre[0], "centre_lat": centre[1]})
        if kind != "mark":
            for i, p in enumerate(b.positions):
                if p.name:
                    f = QgsFeature(fields["named_positions"])
                    f.setGeometry(QgsGeometry.fromPointXY(_pt(p)))
                    for name, value in {
                        "block": b.line_number, "route": b.route, "rutetype": b.rutetype,
                        "colour": b.colour, "plottsett": b.plottsett, "symbol": p.symbol,
                        "name": p.name, "time": p.time, "time_utc": ox.utc_text(p.time),
                        "vertex": i,
                    }.items():
                        f.setAttribute(fields["named_positions"].indexFromName(name), value)
                    out["named_positions"].append(f)
    return fields, out


# ---------------------------------------------------------------------------------------
# QGIS features -> Olex blocks
# ---------------------------------------------------------------------------------------
def _text(value) -> Optional[str]:
    if value is None:
        return None
    try:   # QVariant NULL
        if hasattr(value, "isNull") and value.isNull():
            return None
    except TypeError:
        pass
    text = str(value).strip()
    return text if text and text.upper() != "NULL" else None


def _float(value) -> Optional[float]:
    text = _text(value)
    try:
        number = float(text) if text is not None else None
    except ValueError:
        return None
    return number if number is not None and number == number and abs(number) != float("inf") else None


def _int(value) -> Optional[int]:
    number = _float(value)
    return int(number) if number is not None else None


def feature_blocks(feature: QgsFeature, geom: QgsGeometry, *, name: Optional[str], notes: List[str],
                   symbol: str, colour: Optional[str], plottsett: str, when: int,
                   use_olex_fields: bool) -> List[ox.Block]:
    """Olex blocks for one feature. geom must already be in EPSG:4326."""
    attrs = {}
    if use_olex_fields:
        names = feature.fields().names()
        for key in ("symbol", "colour", "plottsett", "time", "rutetype", "route", "fikspos",
                    "centre_lon", "centre_lat"):
            if key in names:
                attrs[key] = feature[key]
    symbol = _text(attrs.get("symbol")) or symbol
    colour = _text(attrs.get("colour")) or colour
    plottsett = _text(attrs.get("plottsett")) or plottsett
    time_in = _int(attrs.get("time"))
    when = time_in if time_in is not None else when
    fikspos = bool(_int(attrs.get("fikspos")))
    route = _text(attrs.get("route")) or "uten navn"
    rutetype_in = _text(attrs.get("rutetype"))
    note_block = [notes] if notes else []

    if geom.isNull() or geom.isEmpty():
        return []
    if QgsWkbTypes.isCurvedType(geom.wkbType()):
        geom = QgsGeometry(geom.constGet().segmentize())
    gtype = QgsWkbTypes.geometryType(geom.wkbType())
    multi = QgsWkbTypes.isMultiType(geom.wkbType())

    def pos(pt: QgsPointXY, label: Optional[str] = None) -> ox.Position:
        return ox.Position(lat=pt.y(), lon=pt.x(), time=when, symbol=symbol, name=label)

    blocks: List[ox.Block] = []
    if gtype == GEOM_POINT:
        pts = geom.asMultiPoint() if multi else [geom.asPoint()]
        for pt in pts:
            blocks.append(ox.Block(route=route, plottsett=plottsett, fikspos=fikspos,
                                   positions=[pos(pt, name)], notes=[list(n) for n in note_block]))
    elif gtype == GEOM_LINE:
        parts = geom.asMultiPolyline() if multi else [geom.asPolyline()]
        rutetype = rutetype_in if rutetype_in in ox.LINE_TYPES else "Linje"
        for part in parts:
            if len(part) < 2:
                continue
            positions = [pos(p) for p in part]
            positions[0].name = name
            blocks.append(ox.Block(route=route, rutetype=rutetype, colour=colour, plottsett=plottsett,
                                   positions=positions, notes=[list(n) for n in note_block]))
    elif gtype == GEOM_POLYGON:
        polys = geom.asMultiPolygon() if multi else [geom.asPolygon()]
        centre_lon, centre_lat = _float(attrs.get("centre_lon")), _float(attrs.get("centre_lat"))
        for poly in polys:
            if not poly:
                continue
            ring = list(poly[0])
            if len(ring) > 1 and ring[0] == ring[-1]:
                ring = ring[:-1]
            if len(ring) < 3:
                continue
            if rutetype_in == "Sirkel" and centre_lon is not None and centre_lat is not None:
                c = ox.Position(lat=centre_lat, lon=centre_lon, time=when, symbol=symbol)
                positions = [c] + [pos(p) for p in ring + ring[:1]]
                positions[0].name = name
                blocks.append(ox.Block(route=route, rutetype="Sirkel", colour=colour, plottsett=plottsett,
                                       positions=positions, notes=[list(n) for n in note_block]))
            else:
                positions = [pos(p) for p in ring]
                positions[0].name = name
                blocks.append(ox.Block(route=route, rutetype="Areal", colour=colour, plottsett=plottsett,
                                       positions=positions, notes=[list(n) for n in note_block]))
    return blocks


def symbol_colour(symbol: Optional[str]) -> str:
    """A display colour for an Olex mark symbol name."""
    s = (symbol or "").lower()
    for key, colour in (("rød", "#e03131"), ("rod", "#e03131"), ("blå", "#1c4fd8"), ("blaa", "#1c4fd8"),
                        ("grønn", "#228b22"), ("gronn", "#228b22"), ("gul", "#e0b000"),
                        ("brun", "#8b4513"), ("svart", "#222222"), ("anker", "#555555"),
                        ("garn", "#ff4500")):
        if key in s:
            return colour
    return "#777777"


# -- depth file origin (plotter serial number, export time) ---------------------------------
def depth_label(header: Dict[str, str]) -> str:
    """'sn1234, exported 2021-04-15 21:32' from ox.depth_header(), or '' when it has neither."""
    parts = []
    if header.get("serial"):
        parts.append(f"sn{header['serial']}")
    if header.get("exported"):
        parts.append(f"exported {header['exported'][:16]}")
    return ", ".join(parts)


def depth_name_suffix(header: Dict[str, str]) -> str:
    """' (sn1234, exported ...)' for a layer name, or ''. A serial number that only comes from the
    file name is already in the layer name, so it is not repeated."""
    if not header or (header.get("source") == "file name" and not header.get("exported")):
        return ""
    label = depth_label(header)
    return f" ({label})" if label else ""


def apply_depth_header(layer, header: Dict[str, str], path: str = "") -> None:
    """Put the plotter serial number, export time and Olex version of a depth file in the layer
    metadata (Layer Properties › Metadata) and in layer custom properties 'olex/...'."""
    if layer is None or not header:
        return
    md = layer.metadata() if hasattr(layer, "metadata") else QgsLayerMetadata()
    lines = []
    if header.get("serial"):
        lines.append(f"Olex plotter serial number: {header['serial']}"
                     + (" (from the file name)" if header.get("source") == "file name" else ""))
    if header.get("exported"):
        lines.append(f"Exported: {header['exported']} (plotter clock; the file gives no time zone)")
    if header.get("olex_version"):
        lines.append(f"Olex version: {header['olex_version']}")
    if header.get("header"):
        lines.append(f"File header: {header['header']}")
    if path:
        lines.append(f"File: {path}")
    md.setTitle(f"Olex depth data ({depth_label(header)})" if depth_label(header) else "Olex depth data")
    md.setAbstract("\n".join(lines))
    keywords = ["Olex", "depth"] + ([f"sn{header['serial']}"] if header.get("serial") else [])
    md.addKeywords("Olex", keywords)
    layer.setMetadata(md)
    for key in ("serial", "exported", "olex_version"):
        if header.get(key):
            layer.setCustomProperty(f"olex/{key}", header[key])
