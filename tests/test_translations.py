# -*- coding: utf-8 -*-
import ast
import os
import re
import unittest
import xml.etree.ElementTree as ElementTree

import support

UNTRANSLATED = {'&PostGIS Toolbox'}


def translation_contexts() -> dict:
    tree = ElementTree.parse(
        os.path.join(support.PLUGIN_DIR, 'i18n', 'pl.ts'))
    return {
        context.find('name').text: context.findall('message')
        for context in tree.getroot().findall('context')}


def python_sources() -> dict:
    found = {}
    for relative in support.plugin_files('.py'):
        for node in ast.walk(ast.parse(support.read_text(relative))):
            if isinstance(node, ast.Call) \
                    and isinstance(node.func, ast.Name) \
                    and node.func.id == 'tr' and node.args \
                    and isinstance(node.args[0], ast.Constant) \
                    and isinstance(node.args[0].value, str):
                found.setdefault(node.args[0].value, relative)
    return found


def form_sources(relative: str) -> tuple:
    root = ElementTree.parse(
        os.path.join(support.PLUGIN_DIR, relative)).getroot()
    strings = set()
    for element in root.iter('string'):
        if element.get('notr') == 'true' or not element.text:
            continue
        if any(char.isalpha() for char in element.text):
            strings.add(element.text)
    return root.find('class').text, strings


class TranslationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.contexts = translation_contexts()

    def sources(self, context: str) -> list:
        return [message.find('source').text
                for message in self.contexts.get(context, [])]

    def test_python_strings_translated(self):
        translated = set(self.sources('@default'))
        for source, relative in sorted(python_sources().items()):
            if source in UNTRANSLATED:
                continue
            with self.subTest(source=source, file=relative):
                self.assertIn(source, translated)

    def test_form_strings_translated(self):
        for relative in support.plugin_files('.ui'):
            context, strings = form_sources(relative)
            translated = set(self.sources(context))
            for source in sorted(strings):
                with self.subTest(source=source, form=relative):
                    self.assertIn(source, translated)

    def test_no_duplicates(self):
        for context in self.contexts:
            sources = self.sources(context)
            duplicates = sorted(
                {source for source in sources if sources.count(source) > 1})
            with self.subTest(context=context):
                self.assertEqual(duplicates, [])

    def test_no_unfinished_or_obsolete(self):
        for context, messages in self.contexts.items():
            for message in messages:
                translation = message.find('translation')
                source = message.find('source').text
                with self.subTest(context=context, source=source):
                    self.assertIsNotNone(translation)
                    self.assertIsNone(translation.get('type'))
                    if source not in UNTRANSLATED:
                        self.assertTrue(translation.text)

    def test_placeholders_kept(self):
        for context, messages in self.contexts.items():
            for message in messages:
                source = message.find('source').text or ''
                translation = message.find('translation').text or ''
                if not translation:
                    continue
                with self.subTest(context=context, source=source):
                    self.assertEqual(
                        sorted(set(re.findall(r'\{\d+\}', source))),
                        sorted(set(re.findall(r'\{\d+\}', translation))))


if __name__ == '__main__':
    unittest.main()
