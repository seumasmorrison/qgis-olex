# olexfile

Read and write [Olex](https://olex.no) plotter files with the Python standard library only.

- **Plot files** (`olexplot.gz`, plain text, or a zip such as the [KIS-ORCA](https://kis-orca.org/) cable files):
  marks, lines, areas, circles, names and notes. `read_path()` and `write_path()`.
- **Depth exports** (text, `# Format: lat lon dybde [ hardhet ]`): `iter_depth()` streams the
  soundings, `bin_depth()` averages them into grid cells.
- **Binary depth stores** (`Format 3`), **experimental**: `iter_depth()` reads them too, as
  position and depth. Olex does not publish this layout; see
  [docs/olex-depth-store.md](docs/olex-depth-store.md) for how it was worked out and checked.

```python
import olexfile as ox

plot = ox.read_path("olexplot.gz")
print(plot.counts())                  # {'mark': ..., 'line': ..., 'area': ..., 'circle': ...}
for lat, lon, depth, hardness in ox.iter_depth("depths.gz"):
    ...
```

`sniff(path)` tells a plot file, a depth export and a binary store apart.

Not for navigation. Olex is a trademark of Olex AS; this library is not made or supported by
Olex AS.

## Tests

```
python -m unittest discover -s tests
```

## Licence

MIT. See [LICENSE](LICENSE).
