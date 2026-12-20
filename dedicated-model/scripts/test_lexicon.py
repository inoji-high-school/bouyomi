import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from inventory import read
from lexicon import PROJECT, default_dictionary, registered, terms
from prepare import reading


class SharedDictionary(unittest.TestCase):
    def test_synthesis_and_comparison(self):
        for word, kana in read(PROJECT).items():
            with self.subTest(word=word):
                self.assertEqual(default_dictionary()(word), kana)
                self.assertEqual(registered(word), kana)
                self.assertEqual(reading(word), reading(kana))

    def test_matcher_and_native_routing(self):
        text = 'ＴＴＳ・Ｃodex・はてなブログ・MyCodex・[TTS]・https://example.org/TTS'
        self.assertEqual(terms(text), ['TTS', 'Codex', 'はてなブログ'])
        self.assertEqual(registered(text, native={'Codex'}),
                         'ティーティーエス・Ｃodex・ハテナブログ・MyCodex・[TTS]・https://example.org/TTS')

    def test_edited_source_requires_no_second_word_list(self):
        with TemporaryDirectory() as folder:
            project = Path(folder)/'dictionary.json'
            project.write_text('{"仮の語":"カリノゴ","TTS":"テスト"}')
            with patch('pronunciation.PROJECT', project):
                default_dictionary.cache_clear()
                try:
                    self.assertEqual(registered('仮の語、ＴＴＳ'), 'カリノゴ、テスト')
                    self.assertEqual(reading('仮の語、ＴＴＳ'), 'かりのごてすと')
                finally:
                    default_dictionary.cache_clear()
