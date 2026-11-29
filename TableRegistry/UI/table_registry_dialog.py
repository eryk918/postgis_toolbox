# -*- coding: utf-8 -*-
import os
from typing import Dict, List, Optional, Tuple

from qgis.PyQt import uic
from qgis.PyQt.QtGui import QPalette
from qgis.PyQt.QtWidgets import QDialog, QTableWidgetItem, QTreeWidgetItem, \
    QHeaderView, QMenu

from .registry_view import LAYER_URI_ROLE
from ..utils.admin_utils import GEOMETRY_TYPES, OVERVIEW_LIMITS, TILE_SIZES
from ..utils.registry_utils import TableInfo, kind_key
from ...utils import repair_dialog, tr, Qt

FORM_CLASS, _ = uic.loadUiType(os.path.join(
    os.path.dirname(__file__), 'table_registry_dialog.ui'))

KIND_LABELS = {
    'vector': 'Vector',
    'raster': 'Raster',
    'r': 'Table',
    'p': 'Table',
    'v': 'View',
    'm': 'Materialized view',
    'f': 'Foreign table',
}

DETAIL_LABELS = {
    'selection': 'Selected objects',
    'comment': 'Comment',
    'rows': 'Estimated rows',
    'exact_rows': 'Row count',
    'size': 'Size on disk',
    'index_size': 'Index size',
    'maintenance': 'Maintenance',
    'owner': 'Owner',
    'privileges': 'Privileges',
    'styles': 'Styles',
    'primary_key': 'Primary key',
    'geometry': 'Geometry columns',
    'raster': 'Raster',
    'overviews': 'Overviews',
    'columns': 'Columns',
    'indexes': 'Indexes',
    'invalid': 'Invalid geometries',
}

SUB_LABELS = {
    'bands': 'Bands',
    'scale': 'Resolution',
    'block_size': 'Block size',
    'last_vacuum': 'Last vacuum',
    'last_analyze': 'Last analyze',
    'dead_rows': 'Dead rows',
}

KIND_FILTERS = {
    'all': 'All types',
    'vector': 'Vector data',
    'raster': 'Raster data',
    'table': 'Tables',
    'view': 'Views',
}

COLLAPSED_SECTIONS = ('indexes', 'columns', 'privileges', 'styles')


class SizeItem(QTableWidgetItem):
    def __lt__(self, other: QTableWidgetItem) -> bool:
        return (self.data(Qt.ItemDataRole.UserRole) or 0) \
            < (other.data(Qt.ItemDataRole.UserRole) or 0)


class TableRegistryDialog(QDialog, FORM_CLASS):
    def __init__(self, registry, parent=None) -> None:
        super().__init__(parent)
        self.setupUi(self)
        self.registry = registry
        self.busy = False
        self.preview_key = None
        repair_dialog(self, 'table_registry.svg')
        self.progress_label.hide()
        self.progress_bar.hide()
        self.setWindowFlags(Qt.WindowType.Window)
        self.filter_lineedit.setShowSearchIcon(True)
        self.filter_lineedit.setPlaceholderText(tr('Filter tables'))
        for key, label in KIND_FILTERS.items():
            self.kind_cbbx.addItem(tr(label), key)
        self.tables_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents)
        self.details_tree.header().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents)
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 2)
        self.tools_menu = QMenu(self)
        self.tools_btn.setMenu(self.tools_menu)
        self.refresh_btn.clicked.connect(self.registry.refresh)
        self.health_btn.clicked.connect(self.registry.health_check)
        self.add_layer_btn.clicked.connect(self.registry.add_layer)
        self.export_btn.clicked.connect(self.registry.export_table)
        self.rename_btn.clicked.connect(self.registry.rename_table)
        self.delete_btn.clicked.connect(self.registry.delete_table)
        self.privileges_btn.clicked.connect(self.registry.edit_privileges)
        self.filter_lineedit.valueChanged.connect(self.apply_filter)
        self.kind_cbbx.currentIndexChanged.connect(self.apply_filter)
        self.tables_table.itemSelectionChanged.connect(
            self.selection_changed)
        self.tables_table.itemDoubleClicked.connect(
            lambda item: self.registry.add_layer())
        self.tables_table.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu)
        self.tables_table.customContextMenuRequested.connect(
            self.show_context_menu)
        self.tables_table.delete_requested.connect(self.delete_btn.click)
        self.details_tabs.currentChanged.connect(self.update_preview)
        self.selection_changed()

    def fill_tables(self, tables: List[TableInfo]) -> None:
        self.tables_table.setSortingEnabled(False)
        self.tables_table.setRowCount(0)
        self.tables_table.setRowCount(len(tables))
        for row, info in enumerate(tables):
            values = [info.schema, info.name,
                      tr(KIND_LABELS[kind_key(info)]),
                      self.geometry_label(info), self.srid_label(info)]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, info)
                    item.setData(LAYER_URI_ROLE,
                                 self.registry.layer_uris(info))
                self.tables_table.setItem(row, column, item)
            size_item = SizeItem(info.index_size_label)
            size_item.setData(Qt.ItemDataRole.UserRole, info.index_size)
            self.tables_table.setItem(row, len(values), size_item)
        self.tables_table.setSortingEnabled(True)
        self.tables_table.sortItems(0)
        self.apply_filter()
        self.details_tree.clear()
        self.preview_key = None
        self.selection_changed()

    def geometry_label(self, info: TableInfo) -> str:
        if info.is_raster():
            return tr('{0} band(s)').format(info.num_bands)
        if info.is_vector():
            return ', '.join(sorted({geometry_type for _, geometry_type, _, _
                                     in info.geometry_columns}))
        return ''

    def srid_label(self, info: TableInfo) -> str:
        if info.is_raster():
            return str(info.raster_srid)
        if info.is_vector():
            return ', '.join(sorted({str(srid) for _, _, srid, _
                                     in info.geometry_columns}))
        return ''

    def kind_matches(self, info: TableInfo, kind: str) -> bool:
        if kind == 'vector':
            return info.is_vector()
        if kind == 'raster':
            return info.is_raster()
        if kind == 'view':
            return info.relkind in ('v', 'm')
        if kind == 'table':
            return info.relkind not in ('v', 'm') \
                and not info.is_vector() and not info.is_raster()
        return True

    def apply_filter(self, *args) -> None:
        kind = self.kind_cbbx.currentData()
        pattern = (self.filter_lineedit.value() or '').strip().lower()
        for row in range(self.tables_table.rowCount()):
            item = self.tables_table.item(row, 0)
            schema = item.text().lower()
            name = self.tables_table.item(row, 1).text().lower()
            visible = self.kind_matches(
                item.data(Qt.ItemDataRole.UserRole), kind) and (
                not pattern or pattern in schema or pattern in name
                or pattern in f'{schema}.{name}')
            self.tables_table.setRowHidden(row, not visible)
        selected = self.tables_table.selectionModel().selectedRows()
        if any(self.tables_table.isRowHidden(index.row())
               for index in selected):
            self.tables_table.clearSelection()

    def selected_tables(self) -> List[TableInfo]:
        rows = sorted(index.row() for index
                      in self.tables_table.selectionModel().selectedRows())
        return [self.tables_table.item(row, 0).data(Qt.ItemDataRole.UserRole)
                for row in rows if not self.tables_table.isRowHidden(row)]

    def selected_table(self) -> Optional[TableInfo]:
        infos = self.selected_tables()
        return infos[0] if len(infos) == 1 else None

    def selection_changed(self) -> None:
        infos = self.selected_tables()
        single = len(infos) == 1
        for button in (self.add_layer_btn, self.delete_btn,
                       self.privileges_btn, self.tools_btn):
            button.setEnabled(bool(infos) and not self.busy)
        for button in (self.export_btn, self.rename_btn):
            button.setEnabled(single and not self.busy)
        self.details_tree.clear()
        self.tools_menu.clear()
        if single:
            self.registry.show_details(infos[0])
            self.fill_tools_menu(self.tools_menu, infos[0])
        elif infos:
            self.fill_details({'selection': [('', str(len(infos)))]})
            self.fill_bulk_menu(self.tools_menu)
        self.update_preview()

    def update_preview(self, *args) -> None:
        if self.details_tabs.currentWidget() is not self.preview_tab:
            return
        info = self.selected_table()
        if info is None:
            self.clear_preview(tr('Select one table to preview its data.'))
            return
        if self.busy or self.preview_key == (info.schema, info.name):
            return
        self.registry.show_preview(info)

    def clear_preview(self, text: str) -> None:
        self.preview_key = None
        self.preview_label.setText(text)
        self.preview_table.setRowCount(0)
        self.preview_table.setColumnCount(0)

    def start_preview(self, info: TableInfo) -> None:
        self.clear_preview(tr('Loading...'))
        self.preview_key = (info.schema, info.name)

    def fill_preview(self, columns: List[str], rows: list,
                     limit: int) -> None:
        table = self.preview_table
        table.setColumnCount(len(columns))
        table.setHorizontalHeaderLabels(columns)
        table.setRowCount(len(rows))
        null_color = self.palette().color(
            QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text)
        for row, values in enumerate(rows):
            for column, value in enumerate(values):
                item = QTableWidgetItem('NULL' if value is None
                                        else str(value))
                if value is None:
                    item.setForeground(null_color)
                table.setItem(row, column, item)
        table.resizeColumnsToContents()
        self.preview_label.setText(
            tr('First {0} rows.').format(limit) if len(rows) >= limit
            else tr('All rows: {0}.').format(len(rows)))

    def set_busy(self, busy: bool, text: str = '') -> None:
        self.busy = busy
        self.progress_label.setText(text)
        self.progress_label.setVisible(busy)
        self.progress_bar.setVisible(busy)
        self.set_progress(None)
        self.refresh_btn.setEnabled(not busy)
        self.health_btn.setEnabled(not busy)
        self.selection_changed()

    def select_table(self, schema: str, name: str) -> bool:
        for row in range(self.tables_table.rowCount()):
            if self.tables_table.item(row, 0).text() == schema and \
                    self.tables_table.item(row, 1).text() == name:
                if self.tables_table.isRowHidden(row):
                    self.filter_lineedit.clearValue()
                    self.kind_cbbx.setCurrentIndex(0)
                self.tables_table.clearSelection()
                self.tables_table.selectRow(row)
                self.tables_table.scrollToItem(
                    self.tables_table.item(row, 0))
                return True
        return False

    def set_progress(self, value: Optional[int]) -> None:
        if value is None:
            self.progress_bar.setRange(0, 0)
        else:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(value)

    def show_context_menu(self, pos) -> None:
        item = self.tables_table.itemAt(pos)
        if item is None or self.busy:
            return
        if not item.isSelected():
            self.tables_table.clearSelection()
            self.tables_table.selectRow(item.row())
        infos = self.selected_tables()
        if not infos:
            return
        registry = self.registry
        menu = QMenu(self)
        menu.addAction(tr('Add to project'), registry.add_layer)
        if len(infos) == 1:
            menu.addAction(tr('Export...'), registry.export_table)
            menu.addSeparator()
            menu.addAction(tr('Rename...'), registry.rename_table)
        menu.addAction(tr('Delete'), registry.delete_table)
        menu.addAction(tr('Privileges...'), registry.edit_privileges)
        menu.addSeparator()
        if len(infos) == 1:
            self.fill_tools_menu(menu, infos[0])
        else:
            self.fill_bulk_menu(menu)
        menu.exec(self.tables_table.viewport().mapToGlobal(pos))

    def fill_bulk_menu(self, menu: QMenu) -> None:
        registry = self.registry
        menu.addAction(tr('Vacuum and analyze'), registry.bulk_vacuum)
        menu.addAction(tr('Move to schema...'), registry.bulk_move)

    def fill_tools_menu(self, menu: QMenu, info: TableInfo) -> None:
        registry = self.registry
        menu.addAction(tr('Count rows'), registry.count_rows)
        if info.relkind in ('r', 'p', 'm'):
            menu.addAction(tr('Vacuum and analyze'), registry.vacuum)
        if info.relkind == 'm':
            menu.addAction(tr('Refresh materialized view'),
                           registry.refresh_view)
        if info.relkind in ('r', 'p'):
            menu.addAction(tr('Add primary key'), registry.add_primary_key)
        if info.is_vector() or info.is_raster():
            menu.addAction(tr('Create spatial index'),
                           registry.create_spatial_index)
        menu.addSeparator()
        menu.addAction(tr('Move or rename...'), registry.move_table)
        menu.addAction(tr('Copy to schema...'), registry.copy_table)
        if info.relkind in ('r', 'p', 'v', 'm', 'f'):
            menu.addAction(tr('Copy to another database...'),
                           registry.copy_to_database)
        menu.addSeparator()
        self.fill_definition_tools(menu, info)
        if info.is_vector():
            self.fill_vector_tools(menu)
        if info.is_raster():
            self.fill_raster_tools(menu)

    def fill_definition_tools(self, menu: QMenu, info: TableInfo) -> None:
        registry = self.registry
        menu.addAction(tr('Edit comment...'), registry.edit_comment)
        if info.relkind in ('r', 'p'):
            menu.addAction(tr('Edit columns...'), registry.edit_columns)
        if info.relkind in ('r', 'p', 'v', 'm'):
            menu.addAction(tr('Copy CREATE statement'), registry.copy_ddl)
        if info.is_vector() or info.is_raster():
            menu.addAction(tr('Layer styles...'), registry.manage_styles)

    def fill_vector_tools(self, menu: QMenu) -> None:
        registry = self.registry
        menu.addSeparator()
        menu.addAction(tr('Check geometries'), registry.check_geometries)
        menu.addAction(tr('Update SRID...'), registry.update_srid)
        type_menu = menu.addMenu(tr('Force geometry type'))
        for geometry_type in GEOMETRY_TYPES:
            type_menu.addAction(
                geometry_type,
                lambda checked=False, value=geometry_type:
                registry.force_geometry_type(value))

    def fill_raster_tools(self, menu: QMenu) -> None:
        registry = self.registry
        menu.addSeparator()
        overview_menu = menu.addMenu(tr('Build overviews'))
        for limit in OVERVIEW_LIMITS:
            overview_menu.addAction(
                tr('Up to 1:{0}').format(limit),
                lambda checked=False, value=limit:
                registry.build_overviews(value))
        menu.addAction(tr('Add raster constraints'),
                       registry.add_raster_constraints)
        tile_menu = menu.addMenu(tr('Retile into a new table'))
        for size in TILE_SIZES:
            tile_menu.addAction(
                f'{size} x {size}',
                lambda checked=False, value=size: registry.retile(value))

    def fill_details(
            self, details: Dict[str, List[Tuple[str, str]]]) -> None:
        self.details_tree.clear()
        for key, rows in details.items():
            if not rows:
                continue
            section = QTreeWidgetItem([tr(DETAIL_LABELS[key]), ''])
            if len(rows) == 1 and not rows[0][0]:
                section.setText(1, rows[0][1])
            else:
                for name, value in rows:
                    label = tr(SUB_LABELS[name]) if name in SUB_LABELS \
                        else name
                    child = QTreeWidgetItem([label, value])
                    child.setToolTip(1, value)
                    section.addChild(child)
            self.details_tree.addTopLevelItem(section)
            section.setExpanded(key not in COLLAPSED_SECTIONS)

    def add_detail_section(self, key: str,
                           rows: List[Tuple[str, str]]) -> None:
        for index in range(self.details_tree.topLevelItemCount()):
            item = self.details_tree.topLevelItem(index)
            if item.text(0) == tr(DETAIL_LABELS[key]):
                self.details_tree.takeTopLevelItem(index)
                break
        section = QTreeWidgetItem([tr(DETAIL_LABELS[key]), ''])
        if len(rows) == 1 and not rows[0][0]:
            section.setText(1, rows[0][1])
        else:
            for name, value in rows:
                child = QTreeWidgetItem([name, value])
                child.setToolTip(1, value)
                section.addChild(child)
        self.details_tree.insertTopLevelItem(0, section)
        section.setExpanded(True)
