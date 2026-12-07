# Olex binary depth store ("Format 3")

Olex keeps the soundings it has logged in a binary file. Copies of that file are often saved
from the plotter (with a name such as `VESSEL_20190430_sn1234.gz`) instead of the text depth
export (`# Format: lat lon dybde [ hardhet ]`). Olex does not publish the layout. The layout
below was found by comparing stores with text exports of the same plotter. Treat the reader as
**experimental**.

## Layout

The file is usually gzip-compressed. After decompression:

| Offset | Size | Type | Content |
|---|---|---|---|
| 0 | 9 | bytes | Magic `Format 3` followed by one zero byte |
| 9 + 16·i | 4 | int32, little-endian | Latitude, in units of 360/2³² degrees (about 8.4·10⁻⁸ °, under 1 cm) |
| 13 + 16·i | 4 | int32, little-endian | Longitude, same units |
| 17 + 16·i | 4 | float32, little-endian | Depth in metres, positive down |
| 21 + 16·i | 4 | uint32, little-endian | Not decoded (see below) |

There is no header after the magic and no trailer: the number of records is
(decompressed size − 9) / 16. In Python: `struct.Struct("<iifI")`.

The last field is not used by the reader:

- Its high 16 bits are the same in every record of a file. Three values were seen:
  `0x0805`, `0xbfa1` and `0x4019`. They may be a format or software version.
- Its low 16 bits are 0 for 97–100 % of records. The others are between 1 and 98.
  They may be a quality value, a count or hardness. None of the paired text exports has a
  hardness column, so this could not be checked.

So the reader gives position and depth only, and the `hardness` field is empty.

## Validation

16 stores from 6 plotters, saved between 2018 and 2022 (checked 7 December 2026):

- Every file is a whole number of 16-byte records (no bytes left over).
- No NaN or infinite depths and no depths of 0 or less. Depths are 0.01–721 m, except the
  stray records below.

Eight stores have a text export of the same plotter. For each text point, the nearest store
point was found:

| Store | Text export | Text points within 5 cm of a store point | Same depth (±5 mm) |
|---|---|---|---|
| Plotter A, 2018 | same plotter | 100 % | 100 % |
| Plotter B, 2018 | same plotter | 100 % | 100 % |
| Plotter C, 2018 | same plotter | 100 % | 100 % |
| Plotter D, 2019 | same plotter | 100 % | 100 % |
| Plotter E, 2018 | same plotter | 100 % | 100 % |
| Plotter E, 2019 | same plotter | 100 % | 82 % |
| Plotter E, 2019 (second) | same plotter | 100 % | 82 % |
| Plotter E, 2021 | same plotter | 100 % | 83 % |

The median distance between matched points is 8.5 mm and the 99th percentile 1.3 cm: this is
the rounding of the text export (7 decimal places of a degree).

For the three later pairs of plotter E with 82–83 % equal depths, every position matches but about one
depth in six differs. All three are `0x4019` stores. The cause is not known. Possible causes are
that the store and the export were saved at different times (Olex updates a cell's depth when
it logs it again), or that the plotter applied a correction (tide, draught) to the export.

## Stray records

Some stores start with a few records at impossible places:

| Stores | Records | Where | Depth |
|---|---|---|---|
| Three stores of plotter E (2021–2022) | 118 | Near the South Pole (to 88.2° S), longitudes to ±178° | up to 11143 m |
| Three stores of plotter F (2021–2022) | 4–5 | Off Japan (34.7° N 135.4° E) and 4° S 12.9° W | normal |

They are the first records of each file and are identical in the stores of the same plotter, so
they are probably data that came with the plotter software or a test, not soundings. The reader
does not remove them, because there is no safe rule for every user. The import tool counts the
points in 1-degree squares and gives a warning, with positions, for each square that holds 100
points or fewer (and under 0.1 % of all points) with no data in the 8 squares around it. A real
passage leaves a chain of squares, so it is not flagged. Select and delete the stray points in
QGIS. On the stores above it flags 101 of the 118 polar records (the others lie in squares next
to each other) and all of the 4–5 others. It flags nothing in the other ten stores.

All 16 stores read in 0.1–19 s each on a laptop with 50 m cells (3,491 to 737,363 cells).

A stray first point also showed a bug in version 0.1 cell averaging: the east-west size of the
cells came from the latitude of the first point, so a first point near the South Pole made every
cell about 30 times too wide. From 0.2.0 the cell width follows the latitude of each row of cells.
