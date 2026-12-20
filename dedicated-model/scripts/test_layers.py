import unittest
from unittest.mock import patch

from lexicon import registered
from pronunciation import Dictionary


class Layers(unittest.TestCase):
    def test_curated_wins_same_key_and_overlapping_base(self):
        dictionary = Dictionary(base={'永田栞': 'ゴヨミ', '永田栞さん': 'ナガイ', '新永田栞': 'マエ'})
        for text, expected in [('永田栞', 'ナガタシオリ'), ('永田栞さん', 'ナガタシオリさん'),
                               ('新永田栞', '新ナガタシオリ')]:
            self.assertEqual(dictionary(text), expected)
            with patch('lexicon.default_dictionary', return_value=dictionary):
                self.assertEqual(registered(text), expected)

    def test_longest_and_boundary(self):
        dictionary = Dictionary(base={'AI': 'エーアイ', '夕日': 'ユウヒ', '夕日岳': 'ユウヒダケ'})
        self.assertEqual(dictionary('夕日岳と夕日'), 'ユウヒダケとユウヒ')
        self.assertEqual(dictionary('AI AＩ MAIL AI3 ＭＡＩＬ [AI] https://x/AI'),
                         'エーアイ エーアイ MAIL AI3 ＭＡＩＬ [AI] https://x/AI')

    def test_compounds_and_inflections(self):
        dictionary = Dictionary(base={'この世': 'コノヨ', '世界': 'セカイ', '思い出': 'オモイデ',
                                      '時間': 'ジカン', '秋田県': 'アキタケン', '秋田県横手市': 'ゴヨミ'})
        self.assertEqual(dictionary('この世界で思い出した'), 'このセカイで思い出した')
        self.assertEqual(dictionary('思い出を語る'), 'オモイデを語る')
        self.assertEqual(dictionary('秋田県横手市'), 'アキタケンヨコテシ')
        self.assertEqual(dictionary('1時間'), '1時間')
