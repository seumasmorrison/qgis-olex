# SPDX-License-Identifier: GPL-2.0-or-later
import os

from qgis.core import QgsProcessingProvider
from qgis.PyQt.QtGui import QIcon

from .algorithms import ExportOlex, ImportOlex, ImportOlexDepth

ICON = os.path.join(os.path.dirname(__file__), "icon.svg")


class OlexProvider(QgsProcessingProvider):
    def id(self):
        return "olex"

    def name(self):
        return "Olex"

    def longName(self):
        return "Olex plotter files"

    def icon(self):
        return QIcon(ICON)

    def loadAlgorithms(self):
        self.addAlgorithm(ImportOlex())
        self.addAlgorithm(ExportOlex())
        self.addAlgorithm(ImportOlexDepth())
