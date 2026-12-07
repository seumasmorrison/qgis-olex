# SPDX-License-Identifier: GPL-2.0-or-later
def classFactory(iface):  # noqa: N802 (QGIS name)
    from .plugin import OlexPlugin
    return OlexPlugin(iface)
