# -*- coding: utf-8 -*-
import os
import sys
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from qgis.PyQt.QtCore import QDateTime, QEvent, QPoint, Qt
from qgis.PyQt.QtGui import QKeyEvent
from qgis.PyQt.QtNetwork import QNetworkReply
from qgis.PyQt.QtWidgets import QApplication, QDialog, QDialogButtonBox, \
    QMessageBox, QWidget
from qgis.core import QgsCoordinateReferenceSystem, QgsMimeDataUtils, \
    QgsProject, QgsRasterLayer

import support


class Signals:
    def __init__(self, *signals):
        self.received = []
        for signal in signals:
            signal.connect(self.record)

    def record(self, *args) -> None:
        self.received.append(args)


class FakeReply:
    def __init__(self, status: int = 200, body: bytes = b'',
                 cancelled: bool = False):
        self.status = status
        self.body = body
        self.cancelled = cancelled
        self.aborted = False
        self.callbacks = []
        self.finished = SimpleNamespace(connect=self.callbacks.append)

    def abort(self) -> None:
        self.aborted = True

    def deleteLater(self) -> None:
        pass

    def error(self):
        errors = QNetworkReply.NetworkError
        return errors.OperationCanceledError if self.cancelled \
            else errors.NoError

    def attribute(self, code) -> int:
        return self.status

    def readAll(self) -> bytes:
        return self.body


class FakeDrag:
    created = []

    def __init__(self, source):
        self.data = None
        self.action = None
        FakeDrag.created.append(self)

    def setMimeData(self, data) -> None:
        self.data = data

    def exec(self, action) -> None:
        self.action = action


class FakeCrsDialog:
    code = ''

    def __init__(self, parent=None):
        pass

    def setCrs(self, crs) -> None:
        pass

    def exec(self) -> int:
        return 1 if self.code else 0

    def crs(self) -> QgsCoordinateReferenceSystem:
        return QgsCoordinateReferenceSystem(self.code)


class FakeRegistry:
    def __init__(self):
        self.calls = []

    def layer_uris(self, info) -> list:
        provider = 'postgresraster' if info.is_raster() else 'postgres'
        return [(provider, f'table="{info.schema}"."{info.name}"', info.name)]

    def __getattr__(self, name: str):
        def call(*args) -> None:
            self.calls.append(name)
        return call


def menu_texts(menu) -> list:
    texts = []
    for action in menu.actions():
        if action.isSeparator():
            continue
        texts.append(action.text())
        if action.menu() is not None:
            texts.extend(menu_texts(action.menu()))
    return texts


def find_row(table, text: str, column: int = 0) -> int:
    for row in range(table.rowCount()):
        if table.item(row, column).text() == text:
            return row
    return -1


class DialogsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.utils = support.plugin_module('utils')
        cls.registry_utils = support.plugin_module(
            'TableRegistry.utils.registry_utils')
        cls.admin = support.plugin_module('TableRegistry.utils.admin_utils')

    def setUp(self):
        self.previous_db = support.plugin.db
        support.plugin.db = None

    def tearDown(self):
        support.plugin.db = self.previous_db
        QgsProject.instance().clear()

    def accepted(self, dialog) -> bool:
        return dialog.result() == QDialog.DialogCode.Accepted

    def tables(self) -> list:
        info = self.registry_utils.TableInfo
        points = info('data', 'points', 'r', 36, 8192, '8 kB')
        points.geometry_columns = [('geom', 'POINT', 3857, 2)]
        dem = info('data', 'dem', 'r', 4, 16384, '16 kB')
        dem.raster_column = 'rast'
        dem.raster_srid = 3857
        dem.num_bands = 1
        return [points, dem, info('data', 'notes', 'r', 2),
                info('other', 'seen', 'v', 0),
                info('other', 'stored', 'm', 0)]

    def test_columns_dialog(self):
        columns = support.plugin_module('TableRegistry.UI.columns_dialog')
        dialog = columns.ColumnsDialog('"data"."points"')
        self.assertEqual(dialog.object_name_label.text(), '"data"."points"')
        dialog.fill([('id', 'integer', True, "nextval('seq')"),
                     ('name', 'text', False, '')])
        table = dialog.columns_table
        self.assertEqual(table.rowCount(), 2)
        self.assertTrue(table.item(0, 2).text())
        self.assertEqual(table.item(1, 2).text(), '')
        self.assertEqual(table.item(0, 3).text(), "nextval('seq')")
        self.assertIsNone(dialog.selected_column())
        self.assertFalse(dialog.edit_btn.isEnabled())
        self.assertFalse(dialog.delete_btn.isEnabled())
        signals = Signals(dialog.add_requested, dialog.edit_requested,
                          dialog.delete_requested)
        table.selectRow(1)
        self.assertTrue(dialog.edit_btn.isEnabled())
        dialog.add_btn.click()
        dialog.edit_btn.click()
        dialog.delete_btn.click()
        self.assertEqual(signals.received, [(), ('name',), ('name',)])

    def test_column_dialog(self):
        columns = support.plugin_module('TableRegistry.UI.columns_dialog')
        dialog = columns.ColumnDialog(['id'])
        self.assertEqual(dialog.definition(), ('', 'text', False, ''))
        dialog.validate()
        dialog.name_lineedit.setText('id')
        dialog.validate()
        dialog.name_lineedit.setText(' note ')
        dialog.type_cbbx.setEditText('text; DROP TABLE x')
        dialog.validate()
        self.assertEqual(len(dialog.bar.items()), 3)
        self.assertFalse(self.accepted(dialog))
        dialog.type_cbbx.setEditText('numeric(10, 2)')
        dialog.not_null_chkbox.setChecked(True)
        dialog.default_lineedit.setText(' 0 ')
        dialog.validate()
        self.assertTrue(self.accepted(dialog))
        self.assertEqual(
            dialog.definition(), ('note', 'numeric(10, 2)', True, '0'))

    def test_column_dialog_for_spatial_column(self):
        columns = support.plugin_module('TableRegistry.UI.columns_dialog')
        definition = ('geom', 'geometry(Point,3857)', False, '')
        dialog = columns.ColumnDialog(['id'], definition, True)
        self.assertEqual(dialog.definition(), definition)
        for widget in (dialog.name_lineedit, dialog.type_cbbx,
                       dialog.default_lineedit):
            self.assertFalse(widget.isEnabled())
        self.assertTrue(dialog.not_null_chkbox.isEnabled())
        dialog.validate()
        self.assertTrue(self.accepted(dialog))

    def test_copy_dialog(self):
        copy = support.plugin_module('TableRegistry.UI.copy_dialog')
        dialog = copy.CopyDialog('"data"."points"', ['first', 'second'],
                                 'points')
        signals = Signals(dialog.connection_changed, dialog.database_changed)
        self.assertEqual(dialog.connection_name(), 'first')
        self.assertEqual(dialog.table_name(), 'points')
        dialog.validate()
        self.assertEqual(len(dialog.bar.items()), 1)
        self.assertFalse(self.accepted(dialog))
        dialog.connection_cbbx.setCurrentText('second')
        dialog.set_databases(['one', 'two'], 'two')
        dialog.set_schemas(['public', 'data'], 'data')
        self.assertIn(('second',), signals.received)
        self.assertEqual(signals.received[-1], ('second', 'two'))
        self.assertEqual(
            (dialog.database(), dialog.schema()), ('two', 'data'))
        dialog.name_lineedit.setText('  ')
        dialog.validate()
        self.assertFalse(self.accepted(dialog))
        dialog.name_lineedit.setText(' copied ')
        dialog.overwrite_chkbox.setChecked(True)
        dialog.index_chkbox.setChecked(False)
        dialog.validate()
        self.assertTrue(self.accepted(dialog))
        self.assertEqual(
            (dialog.table_name(), dialog.overwrite(), dialog.spatial_index()),
            ('copied', True, False))

    def test_health_dialog(self):
        health = support.plugin_module('TableRegistry.UI.health_dialog')
        dialog = health.HealthDialog()
        self.assertFalse(dialog.refresh_btn.isEnabled())
        self.assertTrue(dialog.summary_label.text())
        dialog.fill({
            'no_primary_key': [('data', 'points', '')],
            'unused_indexes': [('data', 'points', 'points_idx'),
                               ('data', 'dem', 'dem_idx')]})
        tree = dialog.findings_tree
        self.assertEqual(tree.topLevelItemCount(), 2)
        self.assertIn('(2)', tree.topLevelItem(1).text(0))
        self.assertIn('3', dialog.summary_label.text())
        self.assertTrue(dialog.refresh_btn.isEnabled())
        self.assertFalse(dialog.fix_btn.isEnabled())
        self.assertFalse(dialog.show_btn.isEnabled())
        signals = Signals(dialog.fix_requested, dialog.show_requested,
                          dialog.refresh_requested)
        tree.setCurrentItem(tree.topLevelItem(0))
        self.assertIsNone(dialog.selected_finding())
        tree.setCurrentItem(tree.topLevelItem(0).child(0))
        self.assertEqual(
            dialog.selected_finding(),
            ('no_primary_key', 'data', 'points', ''))
        self.assertTrue(dialog.fix_btn.isEnabled())
        dialog.fix_btn.click()
        tree.setCurrentItem(tree.topLevelItem(1).child(1))
        self.assertFalse(dialog.fix_btn.isEnabled())
        self.assertTrue(dialog.show_btn.isEnabled())
        dialog.request_fix()
        dialog.show_btn.click()
        dialog.refresh_btn.click()
        self.assertEqual(signals.received, [
            ('no_primary_key', 'data', 'points'), ('data', 'dem'), ()])
        dialog.set_busy(True)
        self.assertFalse(dialog.show_btn.isEnabled())
        dialog.fill({})
        self.assertEqual(tree.topLevelItemCount(), 0)
        self.assertTrue(dialog.summary_label.text())

    def test_privileges_dialog(self):
        privileges = support.plugin_module(
            'TableRegistry.UI.privileges_dialog')
        everything = set(self.admin.TABLE_PRIVILEGES)
        dialog = privileges.PrivilegesDialog(
            '"data"."points"', ['first', 'second'], 'second')
        self.assertEqual(dialog.selected_owner(), 'second')
        self.assertEqual(dialog.selected_role(), 'PUBLIC')
        self.assertEqual(set(dialog.checkboxes), everything)
        dialog.set_privileges({'SELECT'}, {'INSERT'})
        self.assertEqual(dialog.checked_privileges(), {'SELECT'})
        self.assertEqual(
            dialog.unchecked_privileges(), everything - {'SELECT', 'INSERT'})
        dialog.all_btn.click()
        self.assertEqual(dialog.checked_privileges(), everything)
        dialog.none_btn.click()
        self.assertEqual(dialog.unchecked_privileges(), everything)
        signals = Signals(dialog.role_changed, dialog.apply_requested)
        dialog.role_cbbx.setCurrentText('first')
        self.assertFalse(dialog.schema_scope())
        self.assertFalse(dialog.default_privileges())
        dialog.schema_radio.setChecked(True)
        self.assertTrue(dialog.schema_scope())
        self.assertTrue(dialog.default_chkbox.isEnabled())
        self.assertFalse(dialog.owner_cbbx.isEnabled())
        dialog.default_chkbox.setChecked(True)
        self.assertTrue(dialog.default_privileges())
        dialog.button_box.button(
            QDialogButtonBox.StandardButton.Apply).click()
        self.assertEqual(
            [args for args in signals.received if args != (False,)],
            [('first',), ('first',), ()])
        bulk = privileges.PrivilegesDialog('2 objects', ['first'], '')
        bulk.set_bulk()
        self.assertFalse(bulk.scope_groupbox.isEnabled())
        self.assertFalse(bulk.owner_cbbx.isEnabled())

    def test_styles_dialog(self):
        styles = support.plugin_module('TableRegistry.UI.styles_dialog')
        layer = support.memory_layer('styled')
        QgsProject.instance().addMapLayer(layer)
        dialog = styles.StylesDialog('"data"."styled"', [layer])
        self.assertIs(dialog.selected_layer(), layer)
        self.assertTrue(dialog.save_btn.isEnabled())
        self.assertFalse(dialog.apply_btn.isEnabled())
        dialog.fill([
            (1, 'first', 'geom', True, 'me', '2026-01-01', 'described', ''),
            (2, 'second', None, False, None, None, None, '')])
        table = dialog.styles_table
        self.assertEqual(table.rowCount(), 2)
        self.assertTrue(table.item(0, 1).text())
        self.assertEqual(table.item(1, 1).text(), '')
        self.assertIsNone(dialog.selected_style())
        signals = Signals(
            dialog.apply_requested, dialog.save_requested,
            dialog.default_requested, dialog.rename_requested,
            dialog.delete_requested)
        dialog.request_apply()
        table.selectRow(0)
        self.assertEqual(dialog.selected_style(), (1, 'first', 'geom'))
        for button in (dialog.apply_btn, dialog.save_btn, dialog.default_btn,
                       dialog.rename_btn, dialog.delete_btn):
            self.assertTrue(button.isEnabled())
            button.click()
        self.assertEqual(signals.received, [
            (1,), (), (1, 'geom'), (1, 'first'), (1, 'first')])
        dialog.layer_cbbx.setCurrentIndex(0)
        self.assertIsNone(dialog.selected_layer())
        self.assertFalse(dialog.apply_btn.isEnabled())
        self.assertFalse(dialog.save_btn.isEnabled())
        self.assertTrue(dialog.delete_btn.isEnabled())
        empty = styles.StylesDialog('"data"."styled"', [])
        self.assertIsNone(empty.selected_layer())
        self.assertFalse(empty.save_btn.isEnabled())

    def test_registry_dialog_lists_and_filters(self):
        module = support.plugin_module(
            'TableRegistry.UI.table_registry_dialog')
        registry = FakeRegistry()
        dialog = module.TableRegistryDialog(registry)
        dialog.fill_tables(self.tables())
        table = dialog.tables_table
        self.assertEqual(table.rowCount(), 5)
        row = find_row(table, 'points', 1)
        self.assertEqual(
            [table.item(row, column).text() for column in (0, 3, 4, 5)],
            ['data', 'POINT', '3857', '8 kB'])
        row = find_row(table, 'dem', 1)
        self.assertEqual(table.item(row, 4).text(), '3857')
        self.assertIn('1', table.item(row, 3).text())
        self.assertLess(
            table.item(find_row(table, 'points', 1), 5), table.item(row, 5))

        def visible() -> list:
            return sorted(table.item(index, 1).text()
                          for index in range(table.rowCount())
                          if not table.isRowHidden(index))

        expected = {
            'vector': ['points'], 'raster': ['dem'], 'table': ['notes'],
            'view': ['seen', 'stored'],
            'all': ['dem', 'notes', 'points', 'seen', 'stored']}
        for kind, names in expected.items():
            with self.subTest(kind=kind):
                dialog.kind_cbbx.setCurrentIndex(
                    dialog.kind_cbbx.findData(kind))
                self.assertEqual(visible(), names)
        for pattern, names in (('OTHER', ['seen', 'stored']),
                               ('data.po', ['points']), ('missing', [])):
            with self.subTest(pattern=pattern):
                dialog.filter_lineedit.setValue(pattern)
                self.assertEqual(visible(), names)
        self.assertTrue(dialog.select_table('data', 'points'))
        self.assertEqual(dialog.filter_lineedit.value() or '', '')
        self.assertEqual(dialog.selected_table().name, 'points')
        self.assertFalse(dialog.select_table('data', 'missing'))
        dialog.filter_lineedit.setValue('dem')
        self.assertEqual(dialog.selected_tables(), [])

    def test_registry_dialog_selection(self):
        module = support.plugin_module(
            'TableRegistry.UI.table_registry_dialog')
        registry = FakeRegistry()
        dialog = module.TableRegistryDialog(registry)
        dialog.fill_tables(self.tables())
        single = (dialog.rename_btn,)
        many = (dialog.add_layer_btn, dialog.export_btn, dialog.delete_btn,
                dialog.privileges_btn, dialog.tools_btn)
        for button in single + many:
            self.assertFalse(button.isEnabled())
        dialog.select_table('data', 'points')
        self.assertIn('show_details', registry.calls)
        for button in single + many:
            self.assertTrue(button.isEnabled())
        self.assertTrue(dialog.tools_menu.actions())
        dialog.tables_table.selectAll()
        self.assertEqual(len(dialog.selected_tables()), 5)
        self.assertIsNone(dialog.selected_table())
        self.assertEqual(dialog.details_tree.topLevelItem(0).text(1), '5')
        self.assertEqual(len(menu_texts(dialog.tools_menu)), 2)
        for button in single:
            self.assertFalse(button.isEnabled())
        for button in many:
            self.assertTrue(button.isEnabled())
        dialog.set_busy(True, 'Working')
        self.assertFalse(dialog.progress_bar.isHidden())
        self.assertEqual(dialog.progress_label.text(), 'Working')
        self.assertEqual(dialog.progress_bar.maximum(), 0)
        for button in many + (dialog.refresh_btn, dialog.health_btn):
            self.assertFalse(button.isEnabled())
        dialog.set_progress(40)
        self.assertEqual(dialog.progress_bar.value(), 40)
        dialog.set_busy(False)
        self.assertTrue(dialog.progress_bar.isHidden())
        self.assertTrue(dialog.refresh_btn.isEnabled())
        registry.calls.clear()
        for button, name in ((dialog.refresh_btn, 'refresh'),
                             (dialog.health_btn, 'health_check'),
                             (dialog.add_layer_btn, 'add_layer'),
                             (dialog.privileges_btn, 'edit_privileges')):
            button.click()
            self.assertEqual(registry.calls[-1], name)
        dialog.tables_table.keyPressEvent(QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_Delete,
            Qt.KeyboardModifier.NoModifier))
        self.assertEqual(registry.calls[-1], 'delete_table')

    def test_registry_dialog_menus(self):
        module = support.plugin_module(
            'TableRegistry.UI.table_registry_dialog')
        registry = FakeRegistry()
        dialog = module.TableRegistryDialog(registry)
        dialog.fill_tables(self.tables())
        tr = self.utils.tr
        vacuum, key = tr('Vacuum and analyze'), tr('Add primary key')
        columns, styles = tr('Edit columns...'), tr('Layer styles...')
        refresh = tr('Refresh materialized view')
        expected = {
            'points': ([vacuum, key, columns, styles, 'MULTIPOLYGON',
                        tr('Update SRID...')],
                       [refresh, tr('Add raster constraints')]),
            'dem': ([vacuum, key, styles, tr('Add raster constraints'),
                     '256 x 256', tr('Up to 1:{0}').format(8)],
                    [tr('Check geometries'), 'POINT']),
            'notes': ([vacuum, key, columns], [styles, refresh]),
            'seen': ([tr('Count rows'), tr('Copy CREATE statement')],
                     [vacuum, key, columns, refresh]),
            'stored': ([vacuum, refresh], [key, columns])}
        for info in self.tables():
            with self.subTest(table=info.name):
                dialog.select_table(info.schema, info.name)
                texts = menu_texts(dialog.tools_menu)
                present, absent = expected[info.name]
                for text in present:
                    self.assertIn(text, texts)
                for text in absent:
                    self.assertNotIn(text, texts)
        dialog.select_table('data', 'points')
        registry.calls.clear()
        dialog.tools_menu.actions()[0].trigger()
        for action in dialog.tools_menu.actions():
            if action.menu() is not None:
                action.menu().actions()[0].trigger()
        self.assertEqual(registry.calls, ['count_rows', 'force_geometry_type'])

    def test_registry_dialog_details_and_preview(self):
        module = support.plugin_module(
            'TableRegistry.UI.table_registry_dialog')
        registry = FakeRegistry()
        dialog = module.TableRegistryDialog(registry)
        dialog.fill_tables(self.tables())
        tree = dialog.details_tree
        dialog.fill_details({
            'rows': [('', '5')], 'comment': [],
            'raster': [('bands', '1'), ('rast', 'SRID 3857')],
            'columns': [('id', 'integer')]})
        self.assertEqual(tree.topLevelItemCount(), 3)
        self.assertEqual(tree.topLevelItem(0).text(1), '5')
        self.assertEqual(tree.topLevelItem(1).childCount(), 2)
        self.assertEqual(
            tree.topLevelItem(1).child(0).text(0),
            self.utils.tr(module.SUB_LABELS['bands']))
        self.assertTrue(tree.topLevelItem(1).isExpanded())
        self.assertFalse(tree.topLevelItem(2).isExpanded())
        dialog.add_detail_section('exact_rows', [('', '7')])
        dialog.add_detail_section('exact_rows', [('', '8')])
        self.assertEqual(tree.topLevelItemCount(), 4)
        self.assertEqual(tree.topLevelItem(0).text(1), '8')
        dialog.add_detail_section('invalid', [('1', 'reason'), ('2', 'why')])
        self.assertEqual(tree.topLevelItem(0).childCount(), 2)
        dialog.details_tabs.setCurrentWidget(dialog.preview_tab)
        self.assertNotIn('show_preview', registry.calls)
        self.assertTrue(dialog.preview_label.text())
        dialog.select_table('data', 'points')
        self.assertIn('show_preview', registry.calls)
        info = dialog.selected_table()
        dialog.start_preview(info)
        self.assertEqual(dialog.preview_key, ('data', 'points'))
        registry.calls.clear()
        dialog.update_preview()
        self.assertEqual(registry.calls, [])
        dialog.fill_preview(['id', 'name'], [[1, None], [2, 'b']], 2)
        self.assertEqual(dialog.preview_table.rowCount(), 2)
        self.assertEqual(dialog.preview_table.item(0, 1).text(), 'NULL')
        self.assertEqual(dialog.preview_table.item(1, 0).text(), '2')
        first = dialog.preview_label.text()
        dialog.fill_preview(['id'], [[1]], 100)
        self.assertNotEqual(dialog.preview_label.text(), first)
        dialog.clear_preview('nothing')
        self.assertIsNone(dialog.preview_key)
        self.assertEqual(dialog.preview_table.columnCount(), 0)

    def test_registry_view_drag_data(self):
        module = support.plugin_module(
            'TableRegistry.UI.table_registry_dialog')
        dialog = module.TableRegistryDialog(FakeRegistry())
        dialog.fill_tables(self.tables())
        table = dialog.tables_table
        items = [table.item(find_row(table, name, 1), column)
                 for name in ('points', 'dem') for column in (0, 1)]
        uris = QgsMimeDataUtils.decodeUriList(table.mimeData(items))
        self.assertEqual(
            [(uri.layerType, uri.providerKey, uri.name) for uri in uris],
            [('vector', 'postgres', 'points'),
             ('raster', 'postgresraster', 'dem')])
        self.assertEqual(uris[0].uri, 'table="data"."points"')

    def test_registry_view_drag(self):
        module = support.plugin_module(
            'TableRegistry.UI.table_registry_dialog')
        view = support.plugin_module('TableRegistry.UI.registry_view')
        dialog = module.TableRegistryDialog(FakeRegistry())
        dialog.fill_tables(self.tables())
        table = dialog.tables_table
        FakeDrag.created.clear()
        with mock.patch.object(view, 'QDrag', FakeDrag):
            dialog.select_table('data', 'points')
            table.startDrag(Qt.DropAction.CopyAction)
        self.assertEqual(len(FakeDrag.created), 1)
        drag = FakeDrag.created[0]
        self.assertEqual(
            [uri.name for uri in QgsMimeDataUtils.decodeUriList(drag.data)],
            ['points'])
        self.assertEqual(drag.action, Qt.DropAction.CopyAction)
        name_item = table.item(find_row(table, 'points', 1), 1)
        self.assertFalse(
            QgsMimeDataUtils.isUriList(table.mimeData([name_item])))
        signals = Signals(table.delete_requested)
        for key, modifier in (
                (Qt.Key.Key_Down, Qt.KeyboardModifier.NoModifier),
                (Qt.Key.Key_Delete, Qt.KeyboardModifier.ShiftModifier)):
            table.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, key, modifier))
        self.assertEqual(signals.received, [])

    def test_registry_dialog_without_selection(self):
        module = support.plugin_module(
            'TableRegistry.UI.table_registry_dialog')
        view = support.plugin_module('TableRegistry.UI.registry_view')
        dialog = module.TableRegistryDialog(FakeRegistry())
        dialog.fill_tables(self.tables())
        dialog.show()
        QApplication.processEvents()
        table = dialog.tables_table
        with mock.patch.object(
                table, 'mimeData', return_value=None), mock.patch.object(
                view, 'QDrag') as drag:
            table.startDrag(Qt.DropAction.CopyAction)
        drag.assert_not_called()
        position = table.visualItemRect(
            table.item(find_row(table, 'points', 1), 1)).center()
        with mock.patch.object(
                dialog, 'selected_tables',
                return_value=[]), mock.patch.object(
                module.QMenu, 'exec') as shown:
            dialog.show_context_menu(position)
        shown.assert_not_called()
        dialog.close()

    def test_registry_dialog_context_menu(self):
        module = support.plugin_module(
            'TableRegistry.UI.table_registry_dialog')
        dialog = module.TableRegistryDialog(FakeRegistry())
        dialog.fill_tables(self.tables())
        dialog.show()
        QApplication.processEvents()
        table = dialog.tables_table
        tr = self.utils.tr
        shown = []

        def position(name: str) -> QPoint:
            row = find_row(table, name, 1)
            return table.visualItemRect(table.item(row, 1)).center()

        with mock.patch.object(
                module.QMenu, 'exec',
                lambda menu, point: shown.append(menu_texts(menu))):
            dialog.show_context_menu(QPoint(5, 100000))
            dialog.set_busy(True)
            dialog.show_context_menu(position('points'))
            dialog.set_busy(False)
            self.assertEqual(shown, [])
            dialog.show_context_menu(position('points'))
            self.assertEqual(dialog.selected_table().name, 'points')
            table.selectAll()
            dialog.show_context_menu(position('dem'))
            self.assertEqual(len(dialog.selected_tables()), 5)
        dialog.close()
        single, many = shown
        self.assertEqual(
            single[:5],
            [tr('Add to project'), tr('Export...'), tr('Rename...'),
             tr('Delete'), tr('Privileges...')])
        self.assertIn(tr('Count rows'), single)
        self.assertEqual(
            many,
            [tr('Add to project'), tr('Export...'), tr('Delete'),
             tr('Privileges...'), tr('Vacuum and analyze'),
             tr('Move to schema...')])

    def sessions(self) -> list:
        long_query = 'SELECT ' + ', '.join(['column_name'] * 40)
        return [
            (10, 'me', 'first', 'QGIS', '127.0.0.1', 'active', '00:00:01',
             '', '', 'SELECT 1', True),
            (11, 'me', 'first', 'psql', None, 'idle', None, None, None,
             None, False),
            (12, 'you', 'second', 'app', '10.0.0.1', 'active', '00:10:00',
             'Lock: relation', '11', long_query, False),
            (13, 'you', 'second', 'app', '10.0.0.1',
             'idle in transaction (aborted)', '', '', '', 'BEGIN', False)]

    def test_sessions_dialog(self):
        module = support.plugin_module('DBManager.UI.sessions_dialog')
        dialog = module.SessionsDialog()
        dialog.fill(self.sessions())
        table = dialog.sessions_table
        self.assertEqual(table.rowCount(), 4)
        for number in ('4', '2', '1'):
            self.assertIn(number, dialog.summary_label.text())
        self.assertEqual(
            dialog.session_counts(),
            {'first': [1, 1, 0, 0], 'second': [1, 0, 1, 1]})
        self.assertFalse(dialog.cancel_btn.isEnabled())
        signals = Signals(dialog.cancel_requested, dialog.terminate_requested,
                          dialog.refresh_requested)
        dialog.request_cancel()
        dialog.select_pid(10)
        self.assertEqual(dialog.selected_pid(), 10)
        self.assertEqual(dialog.query_text.toPlainText(), 'SELECT 1')
        self.assertFalse(dialog.cancel_btn.isEnabled())
        self.assertFalse(dialog.terminate_btn.isEnabled())
        dialog.select_pid(12)
        self.assertTrue(dialog.cancel_btn.isEnabled())
        self.assertEqual(
            dialog.query_text.toPlainText(), self.sessions()[2][9])
        preview = table.item(table.currentRow(), 9).text()
        self.assertEqual(len(preview), module.QUERY_PREVIEW_LENGTH + 3)
        dialog.cancel_btn.click()
        dialog.terminate_btn.click()
        dialog.refresh_btn.click()
        self.assertEqual(signals.received, [(12,), (12,), ()])
        dialog.fill(self.sessions())
        self.assertEqual(dialog.selected_pid(), 12)
        dialog.active_chkbox.setChecked(True)
        hidden = [table.item(row, 0).data(module.PID_ROLE)
                  for row in range(table.rowCount())
                  if table.isRowHidden(row)]
        self.assertEqual(hidden, [11])

    def test_sessions_dialog_activity(self):
        module = support.plugin_module('DBManager.UI.sessions_dialog')
        dialog = module.SessionsDialog()
        dialog.fill(self.sessions())
        dialog.add_activity([])
        self.assertEqual(dialog.activity, [])

        def sample(step: int) -> list:
            return [('first',) + (10.0 * step,) * 10 + (100.0 + 2 * step,),
                    ('second',) + (1.0 * step,) * 10 + (100.0 + 2 * step,)]

        dialog.add_activity(sample(1))
        dialog.add_activity(sample(2))
        scopes = dialog.scope_cbbx
        self.assertEqual(
            [scopes.itemText(index) for index in range(1, scopes.count())],
            ['first', 'second'])
        previous, current = dialog.activity
        self.assertEqual(dialog.scope_rates(previous, current), [5.5] * 10)
        self.assertEqual(
            dialog.scope_total(current[2], 4), [2.0, 1.0, 1.0, 1.0])
        scopes.setCurrentIndex(scopes.findData('second'))
        self.assertEqual(dialog.scope_rates(previous, current), [0.5] * 10)
        self.assertEqual(
            dialog.scope_total(current[2], 4), [1.0, 0.0, 1.0, 1.0])
        dialog.add_activity(sample(1))
        self.assertEqual(
            dialog.scope_rates(dialog.activity[1], dialog.activity[2]),
            [0.0] * 10)
        self.assertEqual(scopes.currentData(), 'second')
        for step in range(module.HISTORY + 5):
            dialog.add_activity(sample(step))
        self.assertEqual(len(dialog.activity), module.HISTORY)
        dialog.reset_activity()
        self.assertEqual(dialog.activity, [])

    def test_sessions_dialog_settings_and_timer(self):
        module = support.plugin_module('DBManager.UI.sessions_dialog')
        interval = self.utils.read_setting('sessions/interval', 5)
        auto = self.utils.read_bool_setting('sessions/auto_refresh', True)
        try:
            dialog = module.SessionsDialog()
            dialog.interval_spin.setValue(9)
            dialog.auto_chkbox.setChecked(True)
            self.assertEqual(dialog.timer.interval(), 9000)
            dialog.show()
            self.assertTrue(dialog.timer.isActive())
            dialog.add_activity([('first',) + (1.0,) * 10 + (100.0,)])
            dialog.hide()
            self.assertFalse(dialog.timer.isActive())
            self.assertEqual(dialog.activity, [])
            dialog.auto_chkbox.setChecked(False)
            restored = module.SessionsDialog()
            self.assertEqual(restored.interval_spin.value(), 9)
            self.assertFalse(restored.auto_chkbox.isChecked())
            restored.show()
            self.assertFalse(restored.timer.isActive())
            restored.close()
            self.utils.save_setting('sessions/interval', 'broken')
            broken = module.SessionsDialog()
            self.assertGreater(broken.interval_spin.value(), 0)
        finally:
            self.utils.save_setting('sessions/interval', interval)
            self.utils.save_setting('sessions/auto_refresh', auto)

    def test_sessions_dialog_scopes(self):
        module = support.plugin_module('DBManager.UI.sessions_dialog')
        dialog = module.SessionsDialog()
        combo = dialog.scope_cbbx
        dialog.fill_scopes(['first', 'second'])
        combo.setCurrentIndex(2)
        dialog.fill_scopes(['second', 'third'])
        self.assertEqual(
            [combo.itemText(index) for index in range(1, combo.count())],
            ['second', 'third'])
        self.assertEqual(combo.currentText(), 'second')

    def test_roles_dialog(self):
        module = support.plugin_module('DBManager.UI.roles_dialog')
        role = support.plugin_module('DBManager.db_utils.role_utils').Role
        dialog = module.RolesDialog('server')
        self.assertEqual(dialog.server_name_label.text(), 'server')
        buttons = (dialog.edit_btn, dialog.remove_btn)
        self.assertEqual(
            [button.isEnabled() for button in buttons], [False, False])
        roles = [
            role('anna', True, False, True, False, 5, '2030-01-02 03:04:05',
                 ['editors', 'readers'], 'analyst'),
            role('editors', comment='group'),
            role('postgres', True, True, True, True, current=True)]
        dialog.fill(roles)
        table = dialog.roles_table
        yes = self.utils.tr('Yes')
        self.assertEqual(
            [table.item(find_row(table, 'anna'), column).text()
             for column in range(table.columnCount())],
            ['anna', yes, '', yes, '', '5', '2030-01-02 03:04',
             'editors, readers', 'analyst'])
        self.assertEqual(dialog.current_role, 'postgres')
        self.assertEqual(
            [table.item(find_row(table, name), 0).font().bold()
             for name in ('anna', 'postgres')], [False, True])
        for name, expected in (('anna', [True, True]),
                               ('postgres', [True, False])):
            with self.subTest(name=name):
                table.selectRow(find_row(table, name))
                self.assertEqual(dialog.selected_name(), name)
                self.assertEqual(
                    [button.isEnabled() for button in buttons], expected)
        signals = Signals(dialog.add_requested, dialog.edit_requested,
                          dialog.remove_requested)
        table.selectRow(find_row(table, 'anna'))
        dialog.add_btn.click()
        dialog.edit_btn.click()
        dialog.remove_btn.click()
        table.itemDoubleClicked.emit(table.item(find_row(table, 'anna'), 0))
        self.assertEqual(
            signals.received, [(), ('anna',), ('anna',), ('anna',)])
        dialog.fill(roles)
        self.assertEqual(dialog.selected_name(), 'anna')
        dialog.filter_lineedit.setValue('GROUP')
        self.assertEqual(dialog.selected_name(), '')
        self.assertEqual(
            [table.isRowHidden(find_row(table, name))
             for name in ('anna', 'editors', 'postgres')],
            [True, False, True])
        dialog.filter_lineedit.setValue('readers')
        self.assertFalse(table.isRowHidden(find_row(table, 'anna')))
        dialog.filter_lineedit.setValue('')
        dialog.login_chkbox.setChecked(True)
        self.assertEqual(
            [table.isRowHidden(find_row(table, name))
             for name in ('anna', 'editors', 'postgres')],
            [False, True, False])
        dialog.fill([])
        self.assertEqual(dialog.current_role, '')

    def test_role_dialog(self):
        module = support.plugin_module('DBManager.UI.roles_dialog')
        roles = support.plugin_module('DBManager.db_utils.role_utils')
        tr = self.utils.tr
        new = module.RoleDialog(['anna'], ['editors', 'readers'])
        ok = QDialogButtonBox.StandardButton.Ok
        self.assertEqual(new.button_box.button(ok).text(), tr('Add'))
        self.assertTrue(new.login_chkbox.isChecked())
        self.assertEqual(new.valid_until(), '')
        self.assertEqual(new.password_lineedit.placeholderText(), '')
        self.assertEqual(new.checked_groups(), [])
        new.validate()
        new.name_lineedit.setText(' anna ')
        new.validate()
        self.assertFalse(self.accepted(new))
        new.name_lineedit.setText('maria')
        new.password_lineedit.setText('secret')
        new.groups_list.item(1).setCheckState(Qt.CheckState.Checked)
        new.limit_spin.setValue(2)
        new.create_db_chkbox.setChecked(True)
        new.valid_edit.setDateTime(QDateTime.fromString(
            '2031-05-06 07:08:09', roles.VALID_UNTIL_FORMAT))
        new.comment_lineedit.setText(' note ')
        new.validate()
        self.assertTrue(self.accepted(new))
        created = new.role()
        self.assertEqual(
            (created.name, created.login, created.superuser,
             created.create_db, created.create_role,
             created.connection_limit, created.valid_until,
             created.member_of, created.comment),
            ('maria', True, False, True, False, 2, '2031-05-06 07:08:09',
             ['readers'], 'note'))
        self.assertEqual(new.password(), 'secret')
        anna = roles.Role(
            'anna', True, False, True, False, 5, '2030-01-02 03:04:05',
            ['editors'], 'analyst')
        edit = module.RoleDialog([], ['editors', 'readers'], anna)
        self.assertEqual(edit.button_box.button(ok).text(), tr('Save'))
        self.assertTrue(edit.password_lineedit.placeholderText())
        self.assertTrue(edit.name_lineedit.isEnabled())
        self.assertEqual(edit.checked_groups(), ['editors'])
        self.assertEqual(
            roles.alter_role_statements(anna, edit.role(), edit.password()),
            [])
        edit.valid_edit.clear()
        self.assertEqual(edit.valid_until(), '')
        own = module.RoleDialog(
            [], [], roles.Role('postgres', True, True, current=True))
        self.assertFalse(own.name_lineedit.isEnabled())
        self.assertTrue(own.superuser_chkbox.isChecked())

    def test_role_privileges_dialog(self):
        module = support.plugin_module('DBManager.UI.role_privileges_dialog')
        roles = support.plugin_module('DBManager.db_utils.role_utils')
        privilege = roles.RolePrivilege
        tr = self.utils.tr
        dialog = module.RolePrivilegesDialog(
            'anna', ['first', 'second'], 'second')
        self.assertEqual(
            (dialog.role_name_label.text(), dialog.role, dialog.database(),
             dialog.with_groups(), dialog.revoke_btn.isEnabled()),
            ('anna', 'anna', 'second', False, False))
        dialog.fill([
            privilege('database', '', 'second', 'anna', False, 'CONNECT'),
            privilege('table', 'data', 'roads', 'anna', True, ''),
            privilege('view', 'data', 'roads_view', 'editors', False,
                      'SELECT'),
            privilege('default', 'data', 'TABLES', 'anna', False, 'SELECT',
                      'postgres')])
        table = dialog.privileges_table

        def texts(row: int) -> list:
            return [table.item(row, column).text()
                    for column in range(table.columnCount())]

        self.assertEqual(
            texts(find_row(table, 'roads_view', 2)),
            [tr('View'), 'data', 'roads_view', 'editors', 'SELECT'])
        self.assertEqual(
            texts(find_row(table, 'roads', 2)),
            [tr('Table'), 'data', 'roads', 'anna', tr('owner')])
        self.assertEqual(
            texts(find_row(table, tr('Default privileges'))),
            [tr('Default privileges'), 'data',
             tr('New tables of {0}').format('postgres'), 'anna', 'SELECT'])
        self.assertEqual(
            dialog.summary_label.text(), tr('Shown: {0} of {1}').format(4, 4))
        signals = Signals(dialog.load_requested, dialog.revoke_requested)
        table.selectRow(find_row(table, 'roads', 2))
        self.assertFalse(dialog.revoke_btn.isEnabled())
        table.selectAll()
        self.assertTrue(dialog.revoke_btn.isEnabled())
        dialog.revoke_btn.click()
        dialog.database_cbbx.setCurrentIndex(0)
        dialog.groups_chkbox.setChecked(True)
        self.assertEqual((dialog.database(), dialog.with_groups()),
                         ('first', True))
        self.assertEqual(signals.received[1:], [(), ()])
        self.assertEqual(
            sorted(item.name for item in signals.received[0][0]),
            ['TABLES', 'roads_view', 'second'])
        dialog.filter_lineedit.setValue('EDITORS')
        self.assertEqual(
            dialog.summary_label.text(), tr('Shown: {0} of {1}').format(1, 4))
        table.selectAll()
        self.assertEqual(
            [item.name for item in dialog.selected_privileges()],
            ['roads_view'])
        dialog.filter_lineedit.setValue('missing')
        self.assertFalse(dialog.revoke_btn.isEnabled())
        parent = support.plugin_module(
            'DBManager.UI.roles_dialog').RolesDialog('server')
        self.assertFalse(parent.privileges_btn.isEnabled())
        parent.fill([roles.Role('anna', True)])
        parent.roles_table.selectRow(0)
        self.assertTrue(parent.privileges_btn.isEnabled())
        signals = Signals(parent.privileges_requested)
        parent.privileges_btn.click()
        self.assertEqual(signals.received, [('anna',)])

    def test_sessions_dialog_statements(self):
        module = support.plugin_module('DBManager.UI.sessions_dialog')
        statement = support.plugin_module(
            'DBManager.db_utils.stats_utils').Statement
        tr = self.utils.tr
        self.assertEqual(
            [module.format_time(value)
             for value in (0, 12.34, 999.94, 2500, 120000)],
            ['0.0 ms', '12.3 ms', '999.9 ms', '2.50 s', '2.0 min'])
        self.assertEqual(
            [module.format_percent(value) for value in (None, 0, 99.46)],
            ['', '0.0%', '99.5%'])
        dialog = module.SessionsDialog()
        hint = dialog.statements_hint_label
        self.assertEqual(
            (dialog.statements_database_only(), hint.isHidden()),
            (True, True))
        signals = Signals(dialog.statements_requested,
                          dialog.statements_reset_requested)
        dialog.refresh_btn.click()
        self.assertEqual(signals.received, [])
        dialog.tabs.setCurrentWidget(dialog.statements_tab)
        dialog.refresh_btn.click()
        dialog.statements_reset_btn.click()
        dialog.statements_database_chkbox.setChecked(False)
        self.assertEqual(signals.received, [(), (), (), ()])
        self.assertFalse(dialog.statements_database_only())
        long_query = 'SELECT *\n   FROM roads\nWHERE ' + 'x = 1 AND ' * 20
        dialog.fill_statements('data', [
            statement(long_query, 10, 2500.0, 250.0, 900.0, 40, 99.46, 7,
                      'data', 'anna'),
            statement('VACUUM', 100, 12.34, 0.12, 5.0, 0, None, 0, 'data',
                      'postgres'),
            statement('SELECT 2', 2, 120000.0, 60000.0, 61000.0, 2, 0.0, 0,
                      'other', 'anna')])
        table = dialog.statements_table
        row = find_row(table, 'VACUUM')
        self.assertEqual(
            [table.item(row, column).text()
             for column in range(table.columnCount())],
            ['VACUUM', '100', '12.3 ms', '0.1 ms', '5.0 ms', '0', '', '0',
             'data', 'postgres'])
        shortened = [table.item(row, 0).text()
                     for row in range(table.rowCount())
                     if table.item(row, 0).text().startswith('SELECT * ')][0]
        self.assertEqual(len(shortened), module.QUERY_PREVIEW_LENGTH)
        self.assertTrue(shortened.startswith('SELECT * FROM roads WHERE x'))
        for column, expected in ((1, ['2', '10', '100']),
                                 (2, ['12.3 ms', '2.50 s', '2.0 min']),
                                 (6, ['', '0.0%', '99.5%'])):
            table.sortItems(column, Qt.SortOrder.AscendingOrder)
            with self.subTest(column=column):
                self.assertEqual(
                    [table.item(row, column).text()
                     for row in range(table.rowCount())], expected)
        summary = tr('Database "{0}". Shown: {1} of {2}')
        self.assertEqual(dialog.statement_text.toPlainText(), '')
        table.selectRow(find_row(table, shortened))
        self.assertEqual(dialog.statement_text.toPlainText(), long_query)
        dialog.statements_filter.setValue('POSTGRES')
        self.assertEqual(dialog.statement_text.toPlainText(), '')
        self.assertEqual(
            dialog.statements_summary_label.text(),
            summary.format('data', 1, 3))
        dialog.statements_filter.setValue('from roads')
        self.assertEqual(dialog.statement_text.toPlainText(), long_query)
        dialog.statements_filter.setValue('other')
        self.assertFalse(table.isRowHidden(find_row(table, 'SELECT 2')))
        dialog.show_statements_hint('not ready')
        self.assertEqual(
            (hint.isHidden(), hint.text(), table.rowCount(),
             dialog.statements_filter.isEnabled(),
             dialog.statements_summary_label.text(),
             dialog.statement_text.toPlainText()),
            (False, 'not ready', 0, False, '', ''))
        dialog.fill_statements('data', [])
        self.assertEqual(
            (hint.isHidden(), dialog.statements_filter.isEnabled(),
             dialog.statements_summary_label.text()),
            (True, True, summary.format('data', 0, 0)))

    def test_extensions_dialog_settings(self):
        module = support.plugin_module('DBManager.UI.extensions_dialog')
        setting = support.plugin_module(
            'DBManager.db_utils.stats_utils').Setting
        tr = self.utils.tr
        dialog = module.ExtensionsDialog('data')
        dialog.fill_settings([
            setting('work_mem', '4MB', '4096 kB', 'default', 'Memory',
                    'Sort memory', False, False),
            setting('port', '5433', '5432', 'configuration file',
                    'Connections', 'TCP port', False, True),
            setting('max_connections', '200', '100', 'configuration file',
                    'Connections', 'Sessions', True, True)])
        table = dialog.settings_table
        self.assertEqual(
            [table.columnWidth(column) for column in range(1, 5)],
            list(module.SETTINGS_WIDTHS.values()))
        row = find_row(table, 'max_connections')
        self.assertEqual(
            [table.item(row, column).text()
             for column in range(table.columnCount())],
            ['max_connections', tr('{0} (restart pending)').format('200'),
             '100', 'configuration file', 'Connections', 'Sessions'])
        self.assertEqual(
            [table.item(find_row(table, name), 1).font().bold()
             for name in ('work_mem', 'port')], [False, True])

        def hidden() -> list:
            return [table.isRowHidden(find_row(table, name))
                    for name in ('work_mem', 'port', 'max_connections')]

        self.assertEqual(hidden(), [False, False, False])
        dialog.changed_chkbox.setChecked(True)
        self.assertEqual(hidden(), [True, False, False])
        dialog.settings_filter.setValue('TCP')
        self.assertEqual(hidden(), [True, False, True])
        self.assertEqual(
            dialog.settings_summary_label.text(),
            tr('Shown: {0} of {1}').format(1, 3))
        dialog.changed_chkbox.setChecked(False)
        dialog.settings_filter.setValue('memory')
        self.assertEqual(hidden(), [False, True, True])
        buttons = (dialog.install_btn, dialog.update_btn, dialog.remove_btn)
        dialog.tabs.setCurrentWidget(dialog.settings_tab)
        self.assertEqual(
            [button.isHidden() for button in buttons], [True, True, True])
        dialog.tabs.setCurrentWidget(dialog.extensions_tab)
        self.assertEqual(
            [button.isHidden() for button in buttons], [False, False, False])

    def test_extensions_dialog(self):
        module = support.plugin_module('DBManager.UI.extensions_dialog')
        dialog = module.ExtensionsDialog('data')
        self.assertEqual(dialog.database_name_label.text(), 'data')
        dialog.fill([('postgis', '3.4', '3.5', 'spatial types'),
                     ('pg_trgm', None, '1.6', 'trigram matching'),
                     ('plpgsql', '1.0', '1.0', None)])
        table = dialog.extensions_table
        buttons = (dialog.install_btn, dialog.update_btn, dialog.remove_btn)
        self.assertEqual([button.isEnabled() for button in buttons],
                         [False, False, False])
        states = {'postgis': [False, True, True],
                  'pg_trgm': [True, False, False],
                  'plpgsql': [False, False, True]}
        for name, expected in states.items():
            with self.subTest(name=name):
                table.selectRow(find_row(table, name))
                self.assertEqual(dialog.selected_name(), name)
                self.assertEqual(
                    [button.isEnabled() for button in buttons], expected)
        signals = Signals(dialog.install_requested, dialog.update_requested,
                          dialog.remove_requested)
        table.selectRow(find_row(table, 'postgis'))
        dialog.update_btn.click()
        dialog.remove_btn.click()
        table.selectRow(find_row(table, 'pg_trgm'))
        dialog.install_btn.click()
        self.assertEqual(
            signals.received, [('postgis',), ('postgis',), ('pg_trgm',)])
        dialog.fill([('pg_trgm', '1.6', '1.6', 'trigram matching'),
                     ('postgis', '3.4', '3.5', 'spatial types')])
        self.assertEqual(dialog.selected_name(), 'pg_trgm')
        self.assertTrue(dialog.remove_btn.isEnabled())
        dialog.filter_lineedit.setValue('SPATIAL')
        self.assertEqual(dialog.selected_name(), '')
        self.assertFalse(dialog.remove_btn.isEnabled())
        self.assertEqual(
            [table.isRowHidden(find_row(table, name))
             for name in ('pg_trgm', 'postgis')], [True, False])
        dialog.filter_lineedit.setValue('')
        dialog.fill(
            [('pg_trgm', '', '1.6', ''), ('postgis', '3.4', '3.5', '')])
        dialog.installed_chkbox.setChecked(True)
        self.assertEqual(
            [table.isRowHidden(find_row(table, name))
             for name in ('pg_trgm', 'postgis')], [True, False])

    def test_name_dialog(self):
        module = support.plugin_module('DBManager.UI.db_manager_add')
        dialog = module.DBManagerAdd_UI(None)
        dialog.setup_dialog('Enter a name', 'Name...')
        self.assertEqual(dialog.object_label.text(), 'Enter a name')
        self.assertEqual(dialog.object_lineEdit.placeholderText(), 'Name...')
        names = []
        dialog.run_func = names.append
        dialog.existing_obj_list = ['taken']
        with support.Messages() as messages:
            dialog.unsupported_text()
            dialog.object_lineEdit.setText('taken')
            dialog.unsupported_text()
        self.assertEqual(len(messages.errors()), 2)
        self.assertEqual(names, [])
        self.assertFalse(self.accepted(dialog))
        dialog.object_lineEdit.setText('fresh_name')
        with support.Messages() as messages:
            dialog.unsupported_text()
        self.assertEqual(messages.shown, [])
        self.assertEqual(names, ['fresh_name'])
        self.assertTrue(self.accepted(dialog))
        validator = dialog.object_lineEdit.validator()
        self.assertTrue(
            validator.regularExpression().match('abc_1-2').hasMatch())

    def test_name_dialog_runs(self):
        module = support.plugin_module('DBManager.UI.db_manager_add')
        dialog = module.DBManagerAdd_UI(None)
        names = []
        with mock.patch.object(
                module.DBManagerAdd_UI, 'exec', return_value=0) as shown:
            dialog.run_dialog(names.append, ['taken'])
        shown.assert_called_once_with()
        self.assertEqual(dialog.existing_obj_list, ['taken'])
        dialog.object_lineEdit.setText('fresh')
        dialog.unsupported_text()
        self.assertEqual(names, ['fresh'])

    def test_new_object_dialog(self):
        module = support.plugin_module(
            'CustomQueryBuilder.UI.new_object_dialog')
        dialog = module.NewObjectDialog(
            'Create a table', 'Table name', ['public', 'data'])
        button = dialog.button_box.button(QDialogButtonBox.StandardButton.Ok)
        self.assertIn('Create a table', dialog.windowTitle())
        self.assertEqual(dialog.name_label.text(), 'Table name')
        self.assertFalse(button.isEnabled())
        dialog.name_lineedit.setText(' made ')
        self.assertTrue(button.isEnabled())
        self.assertEqual(
            (dialog.schema_name(), dialog.object_name()), ('public', 'made'))
        dialog.name_lineedit.setText('with space')
        self.assertEqual(
            dialog.object_name(),
            self.utils.remove_unsupported_chars('with space'))
        empty = module.NewObjectDialog('Create a view', 'View name', [])
        empty.name_lineedit.setText('made')
        self.assertFalse(empty.button_box.button(
            QDialogButtonBox.StandardButton.Ok).isEnabled())

    def test_sql_log_dialog(self):
        module = support.plugin_module('SqlLog.UI.sql_log_dialog')
        directory = self.utils.read_setting('sql_log/export_dir', '')
        self.utils.clear_sql_log()
        self.utils.record_sql('SELECT 1;', time.time())
        self.utils.record_sql('SELECT broken;', time.time(), 'it failed')
        dialog = module.SqlLogDialog()
        dialog.refresh()
        text = dialog.log_text.toPlainText()
        self.assertIn('SELECT 1;', text)
        self.assertIn('-- it failed\nSELECT broken;', text)
        self.assertIn('2', dialog.summary_label.text())
        self.assertIn('1', dialog.summary_label.text())
        dialog.errors_chkbox.setChecked(True)
        self.assertNotIn('SELECT 1;', dialog.log_text.toPlainText())
        self.assertIn('SELECT broken;', dialog.log_text.toPlainText())
        dialog.errors_chkbox.setChecked(False)
        dialog.copy_btn.click()
        self.assertEqual(QApplication.clipboard().text(), text)
        path = support.temp_path('exported_log')
        try:
            with support.Messages() as messages, mock.patch.object(
                    module.QFileDialog, 'getSaveFileName',
                    return_value=(path, 'Log files (*.log)')):
                dialog.save_log()
            self.assertEqual(
                messages.texts(QMessageBox.Icon.Information),
                [text for _, text, _ in messages.shown])
            self.assertEqual(len(messages.shown), 1)
            with open(f'{path}.log', encoding='utf-8') as log_file:
                self.assertEqual(log_file.read(), text)
            self.assertEqual(
                os.path.normpath(
                    self.utils.read_setting('sql_log/export_dir')),
                os.path.normpath(os.path.dirname(path)))
            with support.Messages() as messages, mock.patch.object(
                    module.QFileDialog, 'getSaveFileName',
                    return_value=('', '')):
                dialog.save_log()
            self.assertEqual(messages.shown, [])
            missing = os.path.join(support.PROFILE_DIR, 'missing', 'log.txt')
            with support.Messages() as messages, mock.patch.object(
                    module.QFileDialog, 'getSaveFileName',
                    return_value=(missing, '')):
                dialog.save_log()
            self.assertEqual(len(messages.errors()), 1)
        finally:
            self.utils.save_setting('sql_log/export_dir', directory)
        dialog.clear_btn.click()
        self.assertEqual(self.utils.sql_log, [])
        self.assertEqual(dialog.log_text.toPlainText(), '')

    def test_sql_log_tool(self):
        module = support.plugin_module('SqlLog.SqlLog')
        tool = module.SqlLog(support.plugin)
        tool.close()
        self.utils.clear_sql_log()
        self.utils.record_sql('SELECT 2;', time.time())
        tool.run()
        dialog = tool.dlg
        self.assertTrue(dialog.isVisible())
        self.assertIn('SELECT 2;', dialog.log_text.toPlainText())
        tool.run()
        self.assertIs(tool.dlg, dialog)
        tool.close()
        self.assertFalse(dialog.isVisible())
        self.utils.clear_sql_log()

    def test_help_dialog(self):
        module = support.plugin_module(
            'CustomQueryBuilder.UI.PostGISHelpDialog')
        with mock.patch.object(module, 'create_web_view', return_value=None):
            dialog = module.PostGISHelpDialog()
        dialog.load_functions(['ST_Buffer(', 'coalesce', 'ST_Srid', 'ST_Area'])
        combo = dialog.function_cbbx
        self.assertEqual(
            [combo.itemText(index) for index in range(combo.count())],
            ['ST_Buffer', 'ST_SRID', 'ST_Area'])
        self.assertIsNone(dialog.reply)
        dialog.doc_check_finished('ST_Buffer')
        dialog.show_function_doc('')
        self.assertIsNone(dialog.reply)
        with mock.patch.object(module.QDesktopServices, 'openUrl') as opened:
            dialog.open_url('https://postgis.net/docs/ST_Buffer.html')
        self.assertEqual(
            opened.call_args[0][0].toString(),
            'https://postgis.net/docs/ST_Buffer.html')

    def test_help_dialog_web_view(self):
        module = support.plugin_module(
            'CustomQueryBuilder.UI.PostGISHelpDialog')
        engine = 'qgis.PyQt.QtWebEngineWidgets'
        kit = 'qgis.PyQt.QtWebKitWidgets'
        engine_view = type('EngineView', (QWidget,), {})
        kit_view = type('KitView', (QWidget,), {})
        cases = (
            ({engine: SimpleNamespace(QWebEngineView=engine_view),
              kit: None}, engine_view),
            ({engine: None, kit: SimpleNamespace(QWebView=kit_view)},
             kit_view),
            ({engine: None, kit: None}, type(None)))
        for modules, expected in cases:
            with self.subTest(view=expected.__name__), mock.patch.dict(
                    sys.modules, modules):
                self.assertIsInstance(module.create_web_view(), expected)
        view = QWidget()
        with mock.patch.object(module, 'create_web_view', return_value=view):
            dialog = module.PostGISHelpDialog()
        self.assertIs(view.parentWidget(), dialog.frame_web)

    def test_help_dialog_checks_the_page(self):
        module = support.plugin_module(
            'CustomQueryBuilder.UI.PostGISHelpDialog')
        query_utils = support.plugin_module(
            'CustomQueryBuilder.utils.query_utils')
        with mock.patch.object(module, 'create_web_view', return_value=None):
            dialog = module.PostGISHelpDialog()
        replies = [FakeReply(), FakeReply(404),
                   FakeReply(200, b'<h1>404 Not Found</h1>'),
                   FakeReply(cancelled=True), FakeReply(), FakeReply()]
        requests = []
        opened = []

        def get(request) -> FakeReply:
            requests.append(request.url().toString())
            return replies[len(requests) - 1]

        manager = SimpleNamespace(
            instance=lambda: SimpleNamespace(get=get))
        dialog.web_view = SimpleNamespace(
            setUrl=lambda url: opened.append(url.toString()))
        vector = query_utils.function_doc_url('ST_Buffer')
        raster = query_utils.raster_function_doc_url('ST_Buffer')
        with mock.patch.object(module, 'QgsNetworkAccessManager', manager):
            for expected in ([vector], [raster], [raster], []):
                opened.clear()
                dialog.show_function_doc('ST_Buffer')
                dialog.reply.callbacks[0]()
                self.assertEqual(opened, expected)
                self.assertIsNone(dialog.reply)
            dialog.show_function_doc('ST_Buffer')
            pending = dialog.reply
            dialog.run(['ST_Area(', 'ST_Buffer('])
            self.assertTrue(pending.aborted)
            self.assertIs(dialog.reply, replies[5])
            self.assertTrue(dialog.isVisible())
        self.assertEqual(requests[0], vector)
        self.assertEqual(
            requests[5], query_utils.function_doc_url('ST_Area'))
        dialog.close()

    def test_import_tools_open_their_dialogs(self):
        for package, dialog_name in (('ImportVector', 'ImportVector_UI'),
                                     ('ImportRaster', 'ImportRaster_UI')):
            with self.subTest(tool=package):
                module = support.plugin_module(f'{package}.{package}')
                tool = getattr(module, package)(support.plugin)
                with mock.patch.object(
                        getattr(module, dialog_name), 'exec',
                        return_value=0) as shown:
                    tool.run()
                shown.assert_called_once_with()
                self.assertTrue(tool.dlg.isVisible())
                tool.dlg.close()

    def test_import_raster_dialog_asks_for_crs(self):
        tool_module = support.plugin_module('ImportRaster.ImportRaster')
        module = support.plugin_module('ImportRaster.UI.import_raster_ui')
        dialog = module.ImportRaster_UI(
            tool_module.ImportRaster(support.plugin))
        dialog.setup_dialog()
        crs_dialog = type('CrsDialog', (FakeCrsDialog,), {})
        with mock.patch.object(
                module, 'QgsProjectionSelectionDialog', crs_dialog):
            self.assertIsNone(dialog.ask_srid())
            crs_dialog.code = 'EPSG:2180'
            self.assertEqual(dialog.ask_srid(), 2180)

    def test_import_vector_dialog(self):
        tool_module = support.plugin_module('ImportVector.ImportVector')
        module = support.plugin_module('ImportVector.UI.import_vector_ui')
        tool = tool_module.ImportVector(support.plugin)
        dialog = module.ImportVector_UI(tool)
        dialog.setup_dialog()
        button = dialog.button_box.button(QDialogButtonBox.StandardButton.Ok)
        self.assertFalse(button.isEnabled())
        self.assertFalse(dialog.destination_groupbox.isEnabled())
        self.assertEqual(dialog.schema_cbbx.count(), 0)
        dialog.validate_fields()
        self.assertEqual(len(dialog.bar.items()), 1)
        dialog.set_object_visibility(True)
        dialog.select_vector_file(support.vector_file('Roads'))
        checked = dialog.vector_layer_cbbx.checkedItems()
        self.assertEqual(len(checked), 1)
        self.assertEqual(
            dialog.tablename_lineedit.text(), checked[0].lower())
        self.assertTrue(dialog.tablename_lineedit.isEnabled())
        source, wkb_type, layer_id = dialog.vector_dict[checked[0]]
        self.assertIn('|layername=', source)
        self.assertEqual(layer_id, '')
        self.assertEqual(dialog.input_files(), ([source], [False]))
        dialog.select_vector_file(support.vector_file('Paths'))
        dialog.vector_layer_cbbx.setCheckedItems(list(dialog.vector_dict))
        self.assertFalse(dialog.tablename_lineedit.isEnabled())
        self.assertEqual(
            len(dialog.tablename_lineedit.text().split(', ')), 2)
        dialog.select_vector_file(os.path.join(
            support.PROFILE_DIR, 'missing.gpkg'))
        self.assertEqual(len(dialog.vector_dict), 2)

    def test_import_vector_dialog_rejects_other_files(self):
        tool_module = support.plugin_module('ImportVector.ImportVector')
        module = support.plugin_module('ImportVector.UI.import_vector_ui')
        dialog = module.ImportVector_UI(
            tool_module.ImportVector(support.plugin))
        dialog.setup_dialog()
        for name in ('broken.gpkg', 'broken.shp'):
            with self.subTest(name=name):
                path = support.temp_path(name)
                with open(path, 'w', encoding='utf-8') as text_file:
                    text_file.write('not a vector file')
                dialog.bar.clearWidgets()
                dialog.select_vector_file(path)
                self.assertEqual(len(dialog.bar.items()), 1)
                self.assertEqual(dialog.vector_dict, {})

    def test_import_vector_dialog_shapefile(self):
        tool_module = support.plugin_module('ImportVector.ImportVector')
        module = support.plugin_module('ImportVector.UI.import_vector_ui')
        dialog = module.ImportVector_UI(
            tool_module.ImportVector(support.plugin))
        dialog.setup_dialog()
        path = support.vector_file('shapes', driver='ESRI Shapefile')
        dialog.select_vector_file(path)
        self.assertEqual(dialog.vector_layer_cbbx.checkedItems(), ['shapes'])
        self.assertEqual(
            dialog.vector_dict['shapes'][0], self.utils.standardize_path(path))
        with mock.patch.object(
                dialog, 'get_layers_from_container',
                return_value={'broken': 'missing.gpkg|layername=broken'}):
            dialog.select_vector_file(support.vector_file('container'))
        self.assertEqual(len(dialog.bar.items()), 1)
        self.assertEqual(list(dialog.vector_dict), ['shapes'])

    def test_import_vector_dialog_without_temporary_copy(self):
        tool_module = support.plugin_module('ImportVector.ImportVector')
        module = support.plugin_module('ImportVector.UI.import_vector_ui')
        QgsProject.instance().addMapLayer(support.memory_layer('scratch'))
        dialog = module.ImportVector_UI(
            tool_module.ImportVector(support.plugin))
        dialog.setup_dialog()
        dialog.vector_layer_cbbx.setCheckedItems(['scratch'])
        dialog.schema_cbbx.addItem('data')
        with mock.patch.object(
                module, 'save_temporary_copy', return_value=None):
            self.assertIsNone(dialog.input_files())
            self.assertEqual(len(dialog.bar.items()), 1)
            dialog.bar.clearWidgets()
            dialog.validate_fields()
        self.assertEqual(len(dialog.bar.items()), 1)
        self.assertNotEqual(dialog.result(), dialog.DialogCode.Accepted)

    def test_import_dialogs_restore_the_schema(self):
        cases = (
            ('ImportVector', 'ImportVector_UI', 'import_vector_ui'),
            ('ImportRaster', 'ImportRaster_UI', 'import_raster_ui'))
        saved = {'import_vector/schema': 'second',
                 'import_raster/schema': 'second',
                 'import_raster/overview_levels': '4'}
        for package, class_name, module_name in cases:
            with self.subTest(dialog=class_name):
                tool_module = support.plugin_module(f'{package}.{package}')
                module = support.plugin_module(f'{package}.UI.{module_name}')
                dialog = getattr(module, class_name)(
                    getattr(tool_module, package)(support.plugin))
                dialog.setup_dialog()
                dialog.schema_cbbx.addItems(['first', 'second'])
                with mock.patch.object(
                        module, 'read_setting',
                        lambda key, default=None: saved.get(key, default)):
                    dialog.restore_settings()
                self.assertEqual(dialog.schema_cbbx.currentText(), 'second')
                if package == 'ImportRaster':
                    self.assertEqual(
                        dialog.overview_combobox.checkedItems(), ['4'])

    def test_import_raster_dialog_without_chosen_crs(self):
        tool_module = support.plugin_module('ImportRaster.ImportRaster')
        module = support.plugin_module('ImportRaster.UI.import_raster_ui')
        dialog = module.ImportRaster_UI(
            tool_module.ImportRaster(support.plugin))
        dialog.setup_dialog()
        dialog.schema_cbbx.addItem('data')
        dialog.select_raster_files(support.raster_file('plain', srid=0))
        dialog.pyramids_chkbox.setChecked(False)
        with mock.patch.object(
                dialog, 'ask_srid', return_value=None) as asked:
            dialog.validate_fields()
        asked.assert_called_once_with()
        self.assertEqual(dialog.bar.items(), [])
        self.assertNotEqual(dialog.result(), dialog.DialogCode.Accepted)

    def test_import_vector_dialog_project_layers(self):
        tool_module = support.plugin_module('ImportVector.ImportVector')
        module = support.plugin_module('ImportVector.UI.import_vector_ui')
        project = QgsProject.instance()
        project.addMapLayer(support.memory_layer('scratch'))
        project.addMapLayer(support.memory_layer(
            'scratch_fid', 'fid:integer&field=name:string'))
        dialog = module.ImportVector_UI(
            tool_module.ImportVector(support.plugin))
        dialog.setup_dialog()
        self.assertEqual(
            sorted(dialog.vector_dict), ['scratch', 'scratch_fid'])
        dialog.vector_layer_cbbx.setCheckedItems(['scratch', 'scratch_fid'])
        paths, copies = dialog.input_files()
        self.assertEqual(
            dict(zip(dialog.vector_layer_cbbx.checkedItems(), copies)),
            {'scratch': True, 'scratch_fid': False})
        for path in paths:
            self.assertTrue(path.endswith('.gpkg'))
            self.assertTrue(os.path.exists(path))

    def test_import_vector_dialog_settings(self):
        tool_module = support.plugin_module('ImportVector.ImportVector')
        module = support.plugin_module('ImportVector.UI.import_vector_ui')
        tool = tool_module.ImportVector(support.plugin)
        dialog = module.ImportVector_UI(tool)
        dialog.setup_dialog()
        boxes = dialog.option_checkboxes()
        before = {name: box.isChecked() for name, box in boxes.items()}
        try:
            for box in boxes.values():
                box.setChecked(not box.isChecked())
            dialog.save_settings()
            restored = module.ImportVector_UI(tool)
            restored.setup_dialog()
            self.assertEqual(
                {name: box.isChecked() for name, box
                 in restored.option_checkboxes().items()},
                {name: not value for name, value in before.items()})
        finally:
            for name, value in before.items():
                self.utils.save_setting(f'import_vector/{name}', value)

    def test_import_raster_dialog(self):
        tool_module = support.plugin_module('ImportRaster.ImportRaster')
        module = support.plugin_module('ImportRaster.UI.import_raster_ui')
        tool = tool_module.ImportRaster(support.plugin)
        dialog = module.ImportRaster_UI(tool)
        dialog.setup_dialog()
        button = dialog.button_box.button(QDialogButtonBox.StandardButton.Ok)
        self.assertFalse(button.isEnabled())
        self.assertEqual(dialog.selected_keys(), [])
        dialog.validate_fields()
        self.assertEqual(len(dialog.bar.items()), 1)
        dialog.set_object_visibility(True)
        first = support.raster_file('Elevation')
        dialog.select_raster_files(first)
        self.assertEqual(dialog.selected_keys(), ['Elevation'])
        self.assertEqual(dialog.tablename_lineedit.text(), 'elevation')
        self.assertTrue(dialog.tablename_lineedit.isEnabled())
        dialog.tablename_lineedit.setText('terrain')
        self.assertEqual(dialog.build_jobs(['Elevation']), [{
            'input_file': self.utils.standardize_path(first), 'srid': 3857,
            'layer_name': 'Elevation', 'destination_table': 'terrain'}])
        dialog.select_raster_files(support.raster_file('Second'))
        self.assertEqual(dialog.selected_keys(), ['Elevation', 'Second'])
        self.assertFalse(dialog.tablename_lineedit.isEnabled())
        self.assertEqual(
            dialog.tablename_lineedit.text(), 'elevation, second')
        self.assertEqual(
            [job['destination_table'] for job
             in dialog.build_jobs(dialog.selected_keys())],
            ['elevation', 'second'])
        dialog.select_raster_files(os.path.join(
            support.PROFILE_DIR, 'missing.tif'))
        self.assertEqual(len(dialog.raster_dict), 2)
        self.assertEqual(
            module.table_name_for(
                f'My Layer{module.LAYER_ID_SEPARATOR}layer_id'),
            self.utils.remove_unsupported_chars('my layer'))

    def test_import_raster_dialog_without_crs(self):
        tool_module = support.plugin_module('ImportRaster.ImportRaster')
        module = support.plugin_module('ImportRaster.UI.import_raster_ui')
        dialog = module.ImportRaster_UI(
            tool_module.ImportRaster(support.plugin))
        dialog.setup_dialog()
        for name in ('plain_a', 'plain_b'):
            dialog.select_raster_files(support.raster_file(name, srid=0))
        keys = dialog.selected_keys()
        with mock.patch.object(dialog, 'ask_srid', return_value=None) as asked:
            self.assertIsNone(dialog.build_jobs(keys))
        asked.assert_called_once()
        with mock.patch.object(dialog, 'ask_srid', return_value=2180) as asked:
            jobs = dialog.build_jobs(keys)
        asked.assert_called_once()
        self.assertEqual([job['srid'] for job in jobs], [2180, 2180])

    def test_import_raster_dialog_tiling(self):
        tool_module = support.plugin_module('ImportRaster.ImportRaster')
        module = support.plugin_module('ImportRaster.UI.import_raster_ui')
        tool = tool_module.ImportRaster(support.plugin)
        dialog = module.ImportRaster_UI(tool)
        dialog.setup_dialog()
        dialog.set_object_visibility(True)
        dialog.tiling_groupbox.setChecked(True)
        width = dialog.raster_tile_width_spinbox
        height = dialog.raster_tile_height_spinbox
        presets = dialog.tile_preset_cbbx
        self.assertEqual(presets.count(), len(module.TILE_PRESETS) + 1)
        presets.setCurrentIndex(len(module.TILE_PRESETS))
        self.assertTrue(width.isEnabled())
        width.setValue(100)
        height.setValue(300)
        presets.setCurrentIndex(module.TILE_PRESETS.index(512))
        self.assertEqual((width.value(), height.value()), (512, 512))
        self.assertFalse(width.isEnabled())
        width.setValue(100)
        dialog.sync_tile_preset()
        self.assertEqual(presets.currentIndex(), len(module.TILE_PRESETS))
        self.assertTrue(height.isEnabled())
        self.assertEqual(
            dialog.overview_combobox.checkedItems(), module.OVERVIEW_LEVELS)
        dialog.tiling_groupbox.setChecked(False)
        with mock.patch.object(module, 'max_raster_untiled_size', 1):
            dialog.select_raster_files(support.raster_file('Large'))
        self.assertTrue(dialog.tiling_forced)
        self.assertTrue(dialog.tiling_groupbox.isChecked())
        dialog.tiling_groupbox.setChecked(False)
        dialog.keep_forced_tiling()
        self.assertTrue(dialog.tiling_groupbox.isChecked())
        dialog.selection_changed()
        self.assertFalse(dialog.tiling_forced)

    def test_import_raster_dialog_settings(self):
        tool_module = support.plugin_module('ImportRaster.ImportRaster')
        module = support.plugin_module('ImportRaster.UI.import_raster_ui')
        tool = tool_module.ImportRaster(support.plugin)
        dialog = module.ImportRaster_UI(tool)
        dialog.setup_dialog()
        boxes = dialog.option_checkboxes()
        before = {name: box.isChecked() for name, box in boxes.items()}
        size = (dialog.raster_tile_width_spinbox.value(),
                dialog.raster_tile_height_spinbox.value())
        try:
            for box in boxes.values():
                box.setChecked(not box.isChecked())
            dialog.tile_preset_cbbx.setCurrentIndex(len(module.TILE_PRESETS))
            dialog.raster_tile_width_spinbox.setValue(100)
            dialog.raster_tile_height_spinbox.setValue(300)
            dialog.overview_combobox.deselectAllOptions()
            dialog.overview_combobox.setCheckedItems(['2', '8'])
            dialog.save_settings()
            restored = module.ImportRaster_UI(tool)
            restored.setup_dialog()
            self.assertEqual(
                {name: box.isChecked() for name, box
                 in restored.option_checkboxes().items()},
                {name: not value for name, value in before.items()})
            self.assertEqual(
                (restored.raster_tile_width_spinbox.value(),
                 restored.raster_tile_height_spinbox.value()), (100, 300))
            self.assertEqual(
                restored.tile_preset_cbbx.currentIndex(),
                len(module.TILE_PRESETS))
            self.assertEqual(
                restored.overview_combobox.checkedItems(), ['2', '8'])
        finally:
            for name, value in before.items():
                self.utils.save_setting(f'import_raster/{name}', value)
            self.utils.save_setting('import_raster/tile_width', size[0])
            self.utils.save_setting('import_raster/tile_height', size[1])
            self.utils.save_setting(
                'import_raster/overview_levels', module.OVERVIEW_LEVELS)

    def test_import_dialogs_list_project_rasters(self):
        tool_module = support.plugin_module('ImportRaster.ImportRaster')
        module = support.plugin_module('ImportRaster.UI.import_raster_ui')
        layer = QgsRasterLayer(support.raster_file('In Project'), 'In Project')
        QgsProject.instance().addMapLayer(layer)
        dialog = module.ImportRaster_UI(
            tool_module.ImportRaster(support.plugin))
        dialog.setup_dialog()
        keys = dialog.selected_keys()
        self.assertEqual(len(keys), 1)
        self.assertTrue(keys[0].startswith('In Project'))
        self.assertEqual(
            dialog.tablename_lineedit.text(),
            self.utils.remove_unsupported_chars('in project'))
        self.assertEqual(
            dialog.build_jobs(keys)[0]['layer_name'], 'In Project')


if __name__ == '__main__':
    unittest.main()
