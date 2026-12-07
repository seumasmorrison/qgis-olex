# Vendored copy of the olexfile library (MIT licence, see LICENSE-olexfile in this folder).
# Do not edit here: edit ../olexfile and run scripts/vendor_olexfile.py.
"""Read and write Olex plotter text files ("olexplot") with the Python standard library only.

SPDX-License-Identifier: MIT. No dependencies beyond the standard library and no QGIS imports.

The format (as written by Olex plotters and by KIS-ORCA):

- The text is ISO-8859-1 / ISO-8859-15 (Norwegian keywords and symbol names, for example
  "Rødramme"). Files are usually gzip-compressed; KIS-ORCA puts the gzip file in a zip.
- Lines before the first block are a header (for example "Ferdig forenklet").
- Each object is a block that starts with a line "Rute <name>" ("Rute uten navn" = no name).
  Blocks are usually separated by blank lines.
- Lines inside a block:
    Rutetype <type>      Linje (line), Areal (area), Sirkel (circle), Strek (tow line);
                         missing for marks and routes
    Linjefarge <colour>  line colour: Brun, Gronn, Gul, Lilla, Rod, Svart, ...
    Plottsett <n>        plot set number
    Fikspos              fixed position flag
    Levetid <s>          lifetime in seconds
    <lat> <lon> <time> <symbol>
                         a position: latitude and longitude in minutes of arc (divide by 60
                         for WGS84 degrees), Unix time in seconds (UTC), symbol name
    Navn <text>          name of the position just before it
    MTekst <n>:<text>    a note line; n counts from 0 in each note, so a block can hold
                         several notes. KIS-ORCA notes are "Key : value" lines.
- Circles (Rutetype Sirkel): the first position is the centre, the others are the circle.

Olex depth data comes in two forms:

- A text export: optional "# ..." header lines ("# Format: lat lon dybde [ hardhet ]"), then
  one sounding a line: latitude and longitude in degrees, depth in metres, optional hardness.
- A binary depth store, the plotter's own file (often gzip-compressed). Olex does not publish
  this layout; it was worked out in December 2026 from plotter files and checked against
  text exports of the same plotters (see docs/olex-depth-store.md):
      9 bytes   b"Format 3\\0"
      then 16-byte records, little-endian:
        int32    latitude,  in units of 360 / 2**32 degrees
        int32    longitude, in units of 360 / 2**32 degrees
        float32  depth, metres
        uint32   not decoded. The high 16 bits are the same in every record of a file
                 (0x0805, 0xbfa1 or 0x4019 in the files seen); the low 16 bits are mostly 0.
  The reader returns position and depth only. Treat it as experimental.
"""

import gzip
import io
import math
import os
import re
import struct
import time
import zipfile
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

ENCODING = "iso-8859-1"
# Numbers may lack the leading zero: KIS-ORCA writes longitudes near Greenwich as ".765" or "-.626".
_NUM = r"-?(?:\d+(?:\.\d*)?|\.\d+)"
POSITION = re.compile(rf"^\s*({_NUM})\s+({_NUM})\s+(-?\d+)\s+(\S.*?)\s*$")
MTEKST = re.compile(r"^MTekst\s+(\d+):(.*)$")
KEY_VALUE = re.compile(r"^\s*([^:]{1,40}?)\s*:\s?(.*)$")

#: Olex line colours seen in plotter exports and KIS-ORCA files, with a display colour.
OLEX_COLOURS = {
    "Brun": "#8b4513", "Gronn": "#228b22", "Gul": "#e0b000", "Lilla": "#9c36b5",
    "Rod": "#e03131", "Svart": "#222222", "Blaa": "#1c4fd8", "Hvit": "#bbbbbb",
}
#: Common Olex mark symbols (the plotter knows more).
OLEX_SYMBOLS = [
    "Brunsirkel", "Rødramme", "Blåramme", "Grønnramme", "Gulramme", "Svartramme",
    "Anker", "Kryss", "Blåkryss", "Gulkryss", "Grønnkryss", "Garnstart", "Garnstopp",
    "Gulfare", "Gulpyramide", "Spørsmål",
]

LINE_TYPES = ("Linje", "Strek")
EARTH_RADIUS_M = 6371008.8


@dataclass
class Position:
    lat: float              # degrees
    lon: float              # degrees
    time: int               # Unix seconds, UTC
    symbol: str
    name: Optional[str] = None   # the "Navn" line that follows the position, if any


@dataclass
class Block:
    route: str = ""                      # text after "Rute"
    rutetype: Optional[str] = None
    colour: Optional[str] = None
    plottsett: Optional[str] = None
    fikspos: bool = False
    levetid: Optional[str] = None
    positions: List[Position] = field(default_factory=list)
    notes: List[List[str]] = field(default_factory=list)   # each note is a list of lines
    extra: List[str] = field(default_factory=list)          # lines this reader does not know
    line_number: int = 0                                    # 1-based line of "Rute"

    # -- derived values ---------------------------------------------------------------
    @property
    def kind(self) -> str:
        """'mark', 'line', 'area', 'circle' or 'empty'."""
        unique = self.unique_positions()
        if not unique:
            return "empty"
        if self.rutetype == "Sirkel" and len(self.positions) >= 4:
            return "circle"
        if self.rutetype == "Areal" and len(unique) >= 3:
            return "area"
        if len(unique) >= 2:
            return "line"
        return "mark"

    def unique_positions(self) -> List[Position]:
        """Positions with consecutive repeats (same lat and lon) removed."""
        out: List[Position] = []
        for p in self.positions:
            if not out or (p.lat, p.lon) != (out[-1].lat, out[-1].lon):
                out.append(p)
        return out

    def note_text(self, separator: str = " | ") -> str:
        return separator.join("; ".join(l.strip() for l in note if l.strip()) for note in self.notes)

    def first_note_fields(self) -> Dict[str, str]:
        """'Key : value' lines of the first note as {key: value} (KIS-ORCA style labels)."""
        out: Dict[str, str] = {}
        if self.notes:
            for line in self.notes[0]:
                m = KEY_VALUE.match(line)
                if m:
                    key = m.group(1).strip()
                    if key and key not in out:
                        out[key] = m.group(2).strip().strip('"')
        return out

    def names(self, separator: str = "; ") -> str:
        return separator.join(p.name for p in self.positions if p.name)


@dataclass
class OlexFile:
    header: List[str] = field(default_factory=list)
    blocks: List[Block] = field(default_factory=list)

    def counts(self) -> Dict[str, int]:
        out: Dict[str, int] = {}
        for b in self.blocks:
            out[b.kind] = out.get(b.kind, 0) + 1
        return out


# ---------------------------------------------------------------------------------------
# reading
# ---------------------------------------------------------------------------------------
def read_bytes(data: bytes) -> str:
    """Decode the bytes of an Olex file: plain text, gzip, or a zip that holds one of those."""
    if data[:4] == b"PK\x03\x04":
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            members = [n for n in zf.namelist() if not n.endswith("/")]
            if not members:
                raise ValueError("the zip file is empty")
            # the largest member is the plot file
            name = max(members, key=lambda n: zf.getinfo(n).file_size)
            data = zf.read(name)
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    if data[:8] == b"Format 3":
        raise ValueError("this is an Olex depth store (binary 'Format 3'), not a plot file")
    return data.decode(ENCODING)


def read_path(path: str) -> OlexFile:
    """Read an Olex plot file (plain, gzip or zip) line by line."""
    kind = sniff(path)
    if kind == "depth_store":
        raise ValueError("this is an Olex depth store (binary 'Format 3'), not a plot file")
    if kind == "depth_xyz":
        raise ValueError("this is an Olex depth export (lat lon depth); "
                         "use 'Import Olex depth data' instead")
    with open_text(path) as fh:
        return parse(fh)


# ---------------------------------------------------------------------------------------
# streaming and file types
# ---------------------------------------------------------------------------------------
class _Text:
    """A context manager that yields the decoded text lines of a plain, gzip or zip file."""

    def __init__(self, path: str):
        self.path = path
        self._closers = []

    def __enter__(self):
        try:
            return self._open()
        except BaseException:
            self.__exit__()   # close what was opened before the error
            raise

    def _open(self):
        raw = open(self.path, "rb")
        self._closers.append(raw)
        head = raw.read(4)
        raw.seek(0)
        stream = raw
        if head == b"PK\x03\x04":
            zf = zipfile.ZipFile(raw)
            self._closers.append(zf)
            members = [n for n in zf.namelist() if not n.endswith("/")]
            if not members:
                raise ValueError("the zip file is empty")
            stream = zf.open(max(members, key=lambda n: zf.getinfo(n).file_size))
            self._closers.append(stream)
            head = stream.peek(2)[:2] if hasattr(stream, "peek") else b""
            if head != b"\x1f\x8b":   # zip members cannot seek back cheaply: reopen
                stream.close()
                stream = zf.open(max(members, key=lambda n: zf.getinfo(n).file_size))
                self._closers.append(stream)
        if head[:2] == b"\x1f\x8b":
            stream = gzip.GzipFile(fileobj=stream)
            self._closers.append(stream)
        text = io.TextIOWrapper(stream, encoding=ENCODING, newline=None)
        self._closers.append(text)
        return text

    def __exit__(self, *exc):
        for c in reversed(self._closers):
            try:
                c.close()
            except Exception:
                pass
        return False


def open_text(path: str) -> _Text:
    return _Text(path)


def _head_bytes(path: str, n: int = 4096) -> bytes:
    """The first n bytes of the decompressed content; b"" when the file cannot be read."""
    try:
        return _head_bytes_raw(path, n)
    except (OSError, EOFError, ValueError, zipfile.BadZipFile, zlib.error):
        return b""


def _head_bytes_raw(path: str, n: int) -> bytes:
    with open(path, "rb") as raw:
        head = raw.read(4)
        raw.seek(0)
        stream = raw
        if head == b"PK\x03\x04":
            zf = zipfile.ZipFile(raw)
            members = [m for m in zf.namelist() if not m.endswith("/")]
            if not members:
                return b""
            stream = zf.open(max(members, key=lambda m: zf.getinfo(m).file_size))
            head = stream.read(2)
            stream.close()
            stream = zf.open(max(members, key=lambda m: zf.getinfo(m).file_size))
        if head[:2] == b"\x1f\x8b":
            stream = gzip.GzipFile(fileobj=stream)
        try:
            return stream.read(n)
        except (OSError, EOFError):
            return b""


def sniff(path: str) -> str:
    """'plot', 'depth_xyz' (text export: lat lon depth [hardness]), 'depth_store' (binary
    'Format 3') or 'unknown'."""
    head = _head_bytes(path)
    if head.startswith(b"Format 3"):
        return "depth_store"
    text = head.decode(ENCODING, errors="replace")
    lines = [l for l in text.splitlines() if l.strip()]
    if any(l.startswith("# Format: lat lon") for l in lines[:5]):
        return "depth_xyz"
    if any(_is_block_start(l) for l in lines):
        return "plot"
    data = [l for l in lines if not l.startswith("#")][:20]
    if data and all(DEPTH_LINE.match(l) for l in data[:-1] or data):
        return "depth_xyz"
    return "unknown"


# First line of an Olex text depth export, for example
#   "# Eksport av ekte  Torsdag 15/4-2021 21:32:05  Olex 11.6 sn1234"
_HEADER_TIME = re.compile(r"(\d{1,2})/(\d{1,2})-(\d{4})\s+(\d{1,2}):(\d{2}):(\d{2})")
_HEADER_VERSION = re.compile(r"\bOlex\s+(\d+(?:\.\d+)*)")
_SERIAL = re.compile(r"(?:^|[^A-Za-z0-9])sn[ _-]?(\d{3,7})(?![0-9])", re.IGNORECASE)


def depth_header(path: str) -> Dict[str, str]:
    """What an Olex depth file says about where it came from:

    - 'serial': the plotter serial number ('1234' from 'sn1234');
    - 'exported': the export time, 'YYYY-MM-DD HH:MM:SS', in the plotter's clock (no time
      zone is given);
    - 'olex_version': the Olex software version ('11.6');
    - 'header': the first header line, without the '#';
    - 'source': 'header' or 'file name'.

    Text exports have these in their first line. Binary depth stores ('Format 3') have no
    header; for them, and for a text export whose header has no serial, the serial is taken
    from the file name when the name holds 'sn<digits>' ('Boat_sn1234_2025-02-03.gz').
    Keys that are not found are left out; an unreadable file gives {}."""
    out: Dict[str, str] = {}
    try:
        kind = sniff(path)
        if kind == "depth_xyz":
            with open_text(path) as fh:
                for _, line in zip(range(5), fh):
                    line = line.strip()
                    if not line.startswith("#"):
                        break
                    text = line.lstrip("#").strip()
                    if text.lower().startswith("format:"):
                        continue
                    out.setdefault("header", text)
                    m = _HEADER_TIME.search(text)
                    if m and "exported" not in out:
                        day, month, year, hh, mm, ss = (int(g) for g in m.groups())
                        try:
                            out["exported"] = datetime(year, month, day, hh, mm, ss).strftime("%Y-%m-%d %H:%M:%S")
                        except ValueError:
                            pass
                    m = _HEADER_VERSION.search(text)
                    if m:
                        out.setdefault("olex_version", m.group(1))
                    m = _SERIAL.search(text)
                    if m:
                        out.setdefault("serial", m.group(1))
    except (OSError, EOFError, ValueError, zipfile.BadZipFile, zlib.error):
        return {}
    if out:
        out["source"] = "header"
    if "serial" not in out:
        m = _SERIAL.search(os.path.basename(path))
        if m:
            out["serial"] = m.group(1)
            out["source"] = "header and file name" if out.get("source") == "header" else "file name"
    return out


DEPTH_LINE = re.compile(r"^\s*(-?\d+\.\d+)\s+(-?\d+\.\d+)\s+(-?\d+(?:\.\d+)?)(?:\s+(-?\d+(?:\.\d+)?))?\s*$")


def gzip_size(path: str) -> Optional[int]:
    """Uncompressed size of a plain gzip file (from its trailer, modulo 4 GiB), else None."""
    if os.path.getsize(path) < 18:   # smallest possible gzip file
        return None
    with open(path, "rb") as fh:
        if fh.read(2) != b"\x1f\x8b":
            return None
        fh.seek(-4, 2)
        return int.from_bytes(fh.read(4), "little")


STORE_MAGIC = b"Format 3\x00"
STORE_RECORD = struct.Struct("<iifI")
STORE_UNIT = 360.0 / 2 ** 32      # degrees per int32 step
_STORE_CHUNK = STORE_RECORD.size * 65536


class _Binary:
    """A context manager that yields the decompressed byte stream of a plain, gzip or zip file."""

    def __init__(self, path: str):
        self.path = path
        self._closers = []

    def __enter__(self):
        try:
            return self._open()
        except BaseException:
            self.__exit__()   # close what was opened before the error
            raise

    def _open(self):
        raw = open(self.path, "rb")
        self._closers.append(raw)
        head = raw.read(4)
        raw.seek(0)
        stream = raw
        if head == b"PK\x03\x04":
            zf = zipfile.ZipFile(raw)
            self._closers.append(zf)
            members = [n for n in zf.namelist() if not n.endswith("/")]
            if not members:
                raise ValueError("the zip file is empty")
            name = max(members, key=lambda n: zf.getinfo(n).file_size)
            with zf.open(name) as probe:
                head = probe.read(2)
            stream = zf.open(name)
            self._closers.append(stream)
        if head[:2] == b"\x1f\x8b":
            stream = gzip.GzipFile(fileobj=stream)
            self._closers.append(stream)
        return stream

    def __exit__(self, *exc):
        for c in reversed(self._closers):
            try:
                c.close()
            except Exception:
                pass
        return False


def store_point_count(path: str) -> Optional[int]:
    """Number of records in a binary depth store, from the gzip trailer or the file size.
    None for a zip (the size is not known without reading it)."""
    size = gzip_size(path)
    if size is None:
        with open(path, "rb") as fh:
            if fh.read(4) == b"PK\x03\x04":
                return None
        size = os.path.getsize(path)
    return max(0, (size - len(STORE_MAGIC)) // STORE_RECORD.size)


def iter_depth_store(path: str):
    """Yield (lat, lon, depth, None) from a binary Olex depth store ("Format 3").

    Records with a depth that is not a finite number, or a position outside -90..90 / -180..180,
    are skipped. Experimental: see the module docstring."""
    unit = STORE_UNIT
    with _Binary(path) as fh:
        if fh.read(len(STORE_MAGIC)) != STORE_MAGIC:
            raise ValueError("not a binary Olex depth store ('Format 3')")
        rest = b""
        while True:
            chunk = fh.read(_STORE_CHUNK)
            if not chunk:
                break
            data = rest + chunk
            usable = len(data) - len(data) % STORE_RECORD.size
            rest = data[usable:]
            for ilat, ilon, depth, _flags in STORE_RECORD.iter_unpack(data[:usable]):
                if depth != depth or depth in (math.inf, -math.inf):
                    continue
                lat, lon = ilat * unit, ilon * unit
                if -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0:
                    yield (lat, lon, float(depth), None)


def stray_squares(squares: dict, few: int = 100, share: float = 0.001) -> dict:
    """Pick out 1-degree squares that hold a few points with no data around them.

    ``squares`` maps (floor(lat), floor(lon)) to a point count. A square is stray when none of
    its 8 neighbours holds points and it holds at most ``few`` points and less than ``share`` of
    all points. A real passage leaves a chain of squares, so it is not flagged.
    Returns {square: count}, or {} if there are none.
    Some binary stores start with a few records at impossible places (near the South Pole, or
    off Japan) and depths of up to 11143 m; this finds them without assuming a region.
    """
    if not squares:
        return {}
    total = sum(squares.values())

    def alone(sq):
        return not any((sq[0] + i, sq[1] + j) in squares
                       for i in (-1, 0, 1) for j in (-1, 0, 1) if i or j)

    return {sq: n for sq, n in squares.items() if n <= few and n < share * total and alone(sq)}


def estimate_depth_points(path: str) -> int:
    """Number of points in a depth file, for progress: the number of records for a gzip or plain
    binary store, otherwise rough (about 27 bytes a text line)."""
    store = sniff(path) == "depth_store"
    if store:
        n = store_point_count(path)
        if n is not None:
            return n
    # rough: for a zip this is the compressed size, so it can be low
    size = gzip_size(path) or os.path.getsize(path)
    return max(1, size // (STORE_RECORD.size if store else 27))


def iter_depth(path: str):
    """Yield (lat, lon, depth, hardness or None) from an Olex depth export or binary depth
    store. Degrees, metres."""
    if sniff(path) == "depth_store":
        yield from iter_depth_store(path)
        return
    with open_text(path) as fh:
        for line in fh:
            if not line or line[0] == "#":
                continue
            parts = line.split()
            if len(parts) < 3:
                continue
            try:
                lat, lon, depth = float(parts[0]), float(parts[1]), float(parts[2])
                hardness = float(parts[3]) if len(parts) > 3 else None
            except ValueError:
                continue
            # skip NaN, inf and impossible positions, as for a binary store
            if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0 and math.isfinite(depth)):
                continue
            yield lat, lon, depth, hardness


def bin_depth(points, cell_m: float):
    """Average depth points into cells of about cell_m metres.

    Yields (lat, lon, mean depth, min depth, max depth, count) per cell; lat and lon are the
    mean position of the points in the cell."""
    if not cell_m > 0:
        raise ValueError("cell size must be more than 0 m")
    cells = {}
    dlat = cell_m / 111320.0
    # the east-west size of a cell follows the latitude of its row, so cells stay about cell_m
    # square everywhere (an earlier version took it from the first point, and a stray first
    # point near a pole made every cell very wide)
    row_cos = {}
    for lat, lon, depth, _ in points:
        row = int(math.floor(lat / dlat))
        coslat = row_cos.get(row)
        if coslat is None:
            coslat = row_cos[row] = max(0.01, math.cos(math.radians((row + 0.5) * dlat)))
        key = (row, int(math.floor(lon * coslat / dlat)))
        c = cells.get(key)
        if c is None:
            cells[key] = [lat, lon, depth, depth, depth, 1]
        else:
            c[0] += lat
            c[1] += lon
            c[2] += depth
            if depth < c[3]:
                c[3] = depth
            if depth > c[4]:
                c[4] = depth
            c[5] += 1
    for la, lo, d, dmin, dmax, n in cells.values():
        yield la / n, lo / n, d / n, dmin, dmax, n


def _is_block_start(line: str) -> bool:
    return line == "Rute" or line.startswith("Rute ")   # not "Rutetype"


def parse(text) -> OlexFile:
    """Parse Olex plot text: a string, or an iterable of lines (for example an open file)."""
    result = OlexFile()
    block: Optional[Block] = None
    lines = text.splitlines() if isinstance(text, str) else text
    for number, raw in enumerate(lines, start=1):
        line = raw.rstrip("\r\n")
        if _is_block_start(line):
            block = Block(route=line[4:].strip(), line_number=number)
            result.blocks.append(block)
            continue
        if block is None:
            if line.strip():
                if len(result.header) >= 20:
                    raise ValueError("no Olex objects ('Rute' lines) at the start of the file: "
                                     "this is not an Olex plot file")
                result.header.append(line)
            continue
        if not line.strip():
            continue
        m = POSITION.match(line)
        if m:
            block.positions.append(Position(
                lat=float(m.group(1)) / 60.0, lon=float(m.group(2)) / 60.0,
                time=int(m.group(3)), symbol=m.group(4)))
            continue
        word, _, rest = line.partition(" ")
        rest = rest.strip()
        if word == "Rutetype":
            block.rutetype = rest or None
        elif word == "Linjefarge":
            block.colour = rest or None
        elif word == "Plottsett":
            block.plottsett = rest or None
        elif word == "Fikspos":
            block.fikspos = True
        elif word == "Levetid":
            block.levetid = rest or None
        elif word == "Navn":
            if block.positions and block.positions[-1].name is None:
                block.positions[-1].name = rest
            else:
                block.extra.append(line)
        elif line.strip() == "Ferdig forenklet":
            pass   # header line repeated inside joined exports
        elif word == "MTekst":
            mt = MTEKST.match(line)
            if mt:
                n, content = int(mt.group(1)), mt.group(2)
                if n == 0 or not block.notes:
                    block.notes.append([])
                block.notes[-1].append(content)
            else:
                block.extra.append(line)
        else:
            block.extra.append(line)
    return result


# ---------------------------------------------------------------------------------------
# geometry helpers
# ---------------------------------------------------------------------------------------
def distance_m(a: Tuple[float, float], b: Tuple[float, float]) -> float:
    """Great-circle distance in metres between two (lon, lat) points in degrees."""
    lon1, lat1, lon2, lat2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(min(1.0, h)))


def circle_parts(block: Block) -> Tuple[Tuple[float, float], List[Tuple[float, float]], float]:
    """(centre (lon, lat), ring [(lon, lat), ...], radius in metres) of a Sirkel block."""
    centre = (block.positions[0].lon, block.positions[0].lat)
    ring = [(p.lon, p.lat) for p in block.positions[1:]]
    radius = sum(distance_m(centre, p) for p in ring) / len(ring)
    return centre, ring, radius


def utc_text(seconds: int) -> Optional[str]:
    """ISO 8601 UTC time, or None for a time that cannot be shown (negative or very large)."""
    try:
        return datetime.fromtimestamp(seconds, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError):
        return None


# ---------------------------------------------------------------------------------------
# writing
# ---------------------------------------------------------------------------------------
def _fmt(value: float) -> str:
    return f"{value * 60.0:.7f}"


def _latin1_safe(text: str) -> str:
    return text.encode(ENCODING, errors="replace").decode(ENCODING)


def _one_line(text) -> str:
    """A value for one line of the file: a line break in it would start a new (wrong) line."""
    return " ".join(str(text).splitlines())


def block_lines(block: Block) -> List[str]:
    """The text lines of one block (without the blank separator line)."""
    lines = ["Rute " + _one_line(block.route or "uten navn")]
    if block.rutetype:
        lines.append("Rutetype " + _one_line(block.rutetype))
    if block.colour:
        lines.append("Linjefarge " + _one_line(block.colour))
    if block.plottsett:
        lines.append("Plottsett " + _one_line(block.plottsett))
    if block.fikspos:
        lines.append("Fikspos")
    if block.levetid:
        lines.append("Levetid " + _one_line(block.levetid))
    # other block lines that this module does not interpret, kept so that a read and write
    # round trip loses nothing (stray Navn / MTekst lines would attach to the wrong place)
    lines.extend(_one_line(e) for e in block.extra if e.split(" ", 1)[0] not in ("Navn", "MTekst"))
    for p in block.positions:
        lines.append(f"{_fmt(p.lat)} {_fmt(p.lon)} {int(p.time)} {_one_line(p.symbol)}")
        if p.name:
            lines.append("Navn " + _one_line(p.name))
    for note in block.notes:
        for i, text in enumerate(note):
            lines.append(f"MTekst {i}:{_one_line(text)}")
    return [_latin1_safe(l) for l in lines]


def to_text(olex: OlexFile) -> str:
    header = olex.header or ["Ferdig forenklet"]
    out = list(header)
    for block in olex.blocks:
        out.append("")
        out.extend(block_lines(block))
    return "\n".join(out) + "\n"


def write_path(olex: OlexFile, path: str, compress: Optional[bool] = None) -> str:
    """Write an Olex file. Compressed (gzip) when the path ends in .gz, or when compress is True."""
    data = to_text(olex).encode(ENCODING, errors="replace")
    if compress is None:
        compress = path.lower().endswith(".gz")
    if compress:
        # mtime fixed so that the same input gives the same bytes
        with open(path, "wb") as fh, gzip.GzipFile(filename="", mode="wb", fileobj=fh, mtime=0) as gz:
            gz.write(data)
    else:
        with open(path, "wb") as fh:
            fh.write(data)
    return path


def now_seconds() -> int:
    return int(time.time())
