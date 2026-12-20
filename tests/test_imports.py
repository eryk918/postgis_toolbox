# -*- coding: utf-8 -*-
import os
import re
import unittest

from qgis.PyQt import uic
from qgis.PyQt.QtWidgets import QDialog, QMainWindow, QWidget

import support

QUERY_EDITOR = 'CustomQueryBuilder'


class ImportTest(unittest.TestCase):
    def test_modules_import(self):
        for relative in support.plugin_files('.py'):
            name = relative[:-3].replace(os.sep, '.')
            if name == '__init__':
                continue
            if name.endswith('.__init__'):
                name = name[:-len('.__init__')]
            if name.startswith(QUERY_EDITOR) \
                    and not support.db_manager_available():
                continue
            with self.subTest(module=name):
                support.plugin_module(name)

    def test_forms_load(self):
        bases = {'QDialog': QDialog, 'QMainWindow': QMainWindow,
                 'QWidget': QWidget}
        for relative in support.plugin_files('.ui'):
            with self.subTest(form=relative):
                form_class, base_class = uic.loadUiType(
                    os.path.join(support.PLUGIN_DIR, relative))
                widget = bases.get(base_class.__name__, base_class)()
                form_class().setupUi(widget)
                widget.deleteLater()

    def test_icons_exist(self):
        for relative in support.plugin_files('.py'):
            text = support.read_text(relative)
            for name in sorted(set(
                    re.findall(r"'([a-z_0-9]+\.svg)'", text))):
                with self.subTest(icon=name, file=relative):
                    self.assertTrue(os.path.isfile(os.path.join(
                        support.PLUGIN_DIR, 'icons', name)))


if __name__ == '__main__':
    unittest.main()
