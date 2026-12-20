import unittest
from unittest.mock import patch

from asr_normalize import canonical, normalize, replay
from asr_revision import compare, project
from prepare import reading


def original(text, clip='test'):
    return dict(id='a', path=clip+'.flac', text=text, reading=reading(text),
                tier='asr', source='haas', asr_tier='haas_only')


class Revision(unittest.TestCase):
    def test_local_replacements_and_word_boundaries(self):
        raw = 'キレキレのダンス、キレキレ係、キレキレ公式、absとabs、labs'
        fixed, edits = canonical(raw)
        self.assertEqual(fixed, 'キレキレのダンス、ケレケレ係、ケレケレ公式、ABSとABS、labs')
        self.assertEqual(canonical(fixed), (fixed, []))
        self.assertEqual(replay(raw, edits), fixed)
        with self.assertRaises(ValueError):
            replay('別文', edits)

    def test_ambiguous_name_is_clip_specific_and_kana_only(self):
        row = original('試験用の別名', 'sample')
        review = {'kana': {row['text']: {'headword': '永田栞'}}}
        self.enterContext(patch.dict('asr_normalize.REVIEWS', {'sample': review}))
        corrected = normalize(row, None)
        self.assertEqual(corrected['text'], row['text'])
        self.assertEqual(corrected['reading'], 'ながたしおり')
        self.assertNotEqual(normalize(original(row['text']), None)['reading'], corrected['reading'])

    def test_counters_require_reading_support(self):
        row = original('小学6年生、2人。')
        result = normalize(row, {'kana': 'ショウガクロクネンセイフタリ'})
        self.assertEqual(result['reading'], 'しょうがくろくねんせいふたり')
        self.assertEqual(replay(row['reading'], result['reading_edits']), result['reading'])
        self.assertEqual(normalize(row, None)['reading'], row['reading'])

    def test_agreement_only_moves_the_subtier(self):
        row = original('1つです')
        result = normalize(row, {'kana': 'ヒトツデス'})
        for text, expected in [('1つです', 'match'), ('ひとつです', 'reconciled'),
                               ('', 'unresolved'), ('別の原稿', 'unresolved')]:
            evidence = compare(row, result, text)
            self.assertEqual(evidence['asr_subtier'], expected)
            new = project(row, dict(result, previous_tier=row['asr_tier'], **evidence))
            self.assertEqual(new['text'], row['text'])
            self.assertEqual(new['text_v1'], row['text'])
            self.assertEqual(new['reading'], 'ひとつです')
            self.assertEqual(new['reading_v1'], row['reading'])
        self.assertEqual(compare(row, result, '')['asr_reason'], 'whisper_empty')

    def test_matching_unknown_number_is_still_unresolved(self):
        row = original('12345')
        self.assertEqual(compare(row, normalize(row, None), row['text'])['asr_reason'], 'non_kana')
