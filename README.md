# Olex tools

Two parts, with two licences:

| Folder | What | Licence |
|---|---|---|
| [olexfile](olexfile) | Python library: read and write Olex plot files, depth exports and binary depth stores. Standard library only, no QGIS | MIT |
| [qgis-plugin](qgis-plugin) | QGIS plugin "Olex Tools", built on a copy of the library | GPL-2.0-or-later (required for the QGIS plugin repository) |

Olex is a trademark of Olex AS. This project is not made or supported by Olex AS. Not for
navigation.

## Notes

- Written with AI assistance and reviewed and tested by a person.
- Neither part makes network calls: they only read and write the files you give them.
- The reader for binary depth stores (`Format 3`) is experimental. Olex does not publish that
  layout; it was worked out from files for interoperability and checked against Olex text
  exports of the same data. See [olexfile/docs/olex-depth-store.md](olexfile/docs/olex-depth-store.md).
- The test data is made up, except for two KIS-ORCA records (public subsea cable data).
