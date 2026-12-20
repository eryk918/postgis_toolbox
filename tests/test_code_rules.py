# -*- coding: utf-8 -*-
import ast
import configparser
import io
import os
import re
import tokenize
import unittest

import support

CODING_HEADER = '# -*- coding: utf-8 -*-'
FORBIDDEN = {
    'direct PyQt import': re.compile(r'^\s*(from|import)\s+PyQt[56]\b'),
    'exec_()': re.compile(r'\.exec_\('),
    'QRegExp': re.compile(r'\bQRegExp\b'),
    'QSqlDatabase': re.compile(r'\bQSqlDatabase\b'),
    'requests': re.compile(r'^\s*(from|import)\s+requests\b'),
    'QgsWkbTypes constant': re.compile(
        r'\bQgsWkbTypes\.[A-Z]\w*'),
}
SHORT_ENUMS = re.compile(
    r'\bQt\.(UserRole|DisplayRole|Checked|Unchecked|Horizontal|Vertical|'
    r'AlignLeft|AlignRight|AlignCenter|WaitCursor|ItemIsEnabled|'
    r'ItemIsSelectable|ItemIsEditable|ItemIsUserCheckable|Window|'
    r'CaseInsensitive|AscendingOrder|DescendingOrder|LeftButton|'
    r'CustomContextMenu|ToolButtonTextBesideIcon)\b')


class CodeRulesTest(unittest.TestCase):
    def test_forbidden_api(self):
        for relative in support.plugin_files('.py'):
            lines = support.read_text(relative).splitlines()
            for number, line in enumerate(lines, 1):
                for label, pattern in FORBIDDEN.items():
                    with self.subTest(rule=label, file=relative, line=number):
                        self.assertIsNone(pattern.search(line))

    def test_scoped_qt_enums(self):
        for relative in support.plugin_files('.py'):
            lines = support.read_text(relative).splitlines()
            for number, line in enumerate(lines, 1):
                with self.subTest(file=relative, line=number):
                    self.assertIsNone(SHORT_ENUMS.search(line))

    def test_no_comments(self):
        for relative in support.plugin_files('.py'):
            text = support.read_text(relative)
            tokens = tokenize.generate_tokens(io.StringIO(text).readline)
            comments = [
                (token.start[0], token.string) for token in tokens
                if token.type == tokenize.COMMENT
                and token.string != CODING_HEADER]
            with self.subTest(file=relative):
                self.assertEqual(comments, [])

    def test_no_docstrings(self):
        kinds = (ast.Module, ast.ClassDef, ast.FunctionDef,
                 ast.AsyncFunctionDef)
        for relative in support.plugin_files('.py'):
            tree = ast.parse(support.read_text(relative))
            found = [
                getattr(node, 'name', 'module') for node in ast.walk(tree)
                if isinstance(node, kinds) and ast.get_docstring(node)]
            with self.subTest(file=relative):
                self.assertEqual(found, [])

    def test_no_f_strings_in_tr(self):
        for relative in support.plugin_files('.py'):
            tree = ast.parse(support.read_text(relative))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) \
                        and isinstance(node.func, ast.Name) \
                        and node.func.id == 'tr' and node.args:
                    with self.subTest(file=relative, line=node.lineno):
                        self.assertNotIsInstance(node.args[0], ast.JoinedStr)

    def test_metadata(self):
        parser = configparser.ConfigParser(interpolation=None)
        parser.read(os.path.join(support.PLUGIN_DIR, 'metadata.txt'),
                    encoding='utf-8')
        general = parser['general']
        for key in ('name', 'version', 'qgisMinimumVersion', 'description',
                    'about', 'author', 'email', 'repository', 'tracker',
                    'icon'):
            with self.subTest(key=key):
                self.assertTrue(general.get(key))
        self.assertRegex(general['version'], r'^\d+(\.\d+)+$')
        self.assertNotIn('supportsQt6', general)
        self.assertTrue(os.path.isfile(
            os.path.join(support.PLUGIN_DIR, general['icon'])))


if __name__ == '__main__':
    unittest.main()
