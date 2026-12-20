import unittest

from prepare import assign, audio_reason
from summary import check_asr


class Adoption(unittest.TestCase):
    def test_asr_uses_haas_even_when_reference_disagrees(self):
        result = dict(text='はい。', stop='complete')
        for other, tier in [(None, 'haas_only'), ('はい', 'whisper_match'), ('いいえ', 'whisper_disagree')]:
            with self.subTest(tier=tier):
                row = dict(id='a', path='test', text='別の原稿')
                assign(row, result, False, 'はい', other, None)
                self.assertEqual((row['status'], row['tier'], row['asr_tier']), ('adopted', 'asr', tier))
                self.assertEqual(row['text'], result['text'])
                check_asr([row], {'a': result}, {'a': {'whisper_text': other}})
                row['text'] = '別の原稿'
                with self.assertRaisesRegex(ValueError, 'evidence'):
                    check_asr([row], {'a': result}, {})

    def test_whisper_cannot_replace_or_supply_text(self):
        row = {'id': 'a', 'path': 'test'}
        result = dict(text='はい。', stop='complete')
        assign(row, result, False, 'はい', 'はい', None)
        self.assertEqual(row['source'], 'haas')
        self.assertEqual(row['text'], result['text'])
        row['text'] = 'はい'
        with self.assertRaisesRegex(ValueError, 'evidence'):
            check_asr([row], {'a': result}, {'a': {'whisper_text': 'はい'}})
        assign(row, dict(text='', stop='complete'), False, '', 'はい', None)
        self.assertEqual((row['tier'], row['reason']), ('held', 'unintelligible'))

    def test_verified_and_held_do_not_have_asr_weights(self):
        row = dict(text='確認済み')
        assign(row, {}, True, None, None, None)
        self.assertEqual((row['tier'], row['text'], row['asr_tier']), ('verified', '確認済み', None))
        for stop, heard, reason in [('complete', '', 'unintelligible'), ('limit', 'あ', 'haas_incomplete')]:
            assign(row, {'stop': stop}, False, heard, None, None)
            self.assertEqual((row['tier'], row['reason'], row['asr_tier']), ('held', reason, None))

    def test_audible_contamination_has_priority(self):
        scores = dict(Speech=0.3, Music=0, Laughter=0, Singing=0)
        self.assertIsNone(audio_reason(scores, None))
        for label in ('Music', 'Laughter', 'Singing'):
            flagged = dict(scores, **{label: 0.1})
            with self.assertRaisesRegex(ValueError, 'audio review required'):
                audio_reason(flagged, None)
            reason = audio_reason(flagged, {'reason': label.lower()})
            self.assertIsNone(audio_reason(flagged, {'reason': None}))
            row = {}
            assign(row, {}, True, None, None, reason)
            self.assertEqual(row['tier'], 'held')
        self.assertEqual(audio_reason(scores, {'reason': 'laughter'}), 'laughter')
