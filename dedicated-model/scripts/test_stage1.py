import hashlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from inventory import lines, write
from prepare import SEED, candidates, difference, silences, splits
from summary import validate


def record(path, split, reason=None):
    return dict(path=path, id=hashlib.sha256(path.encode()).hexdigest(), seed=SEED,
                episode=path.split('/')[-1][:2], split=split, frames=48000, rate=48000,
                start=0, end=1, seconds=1, reading='あ', text='あ',
                status='held' if reason else 'adopted', reason=reason,
                tier='held' if reason else 'verified', asr_tier=None, source='v260')


class StageOne(unittest.TestCase):
    def setUp(self):
        self.original = record('parts/01/01_001.flac', 'dev')
        self.copy = record('verified/dev/01_001.wav', 'dev', 'verified_copy')
        self.inventory = [self.original, self.copy]

    def check(self, adopted, held):
        return validate(self.inventory, adopted, held, {'verified_copy'})

    def test_partial_write_never_replaces_previous_inventory(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)/'inventory.jsonl'
            write(path, self.inventory)

            def interrupted():
                yield self.copy
                self.assertEqual(list(lines(path)), self.inventory)
                raise OSError('interrupted')

            with self.assertRaisesRegex(OSError, 'interrupted'):
                write(path, interrupted())
            self.assertEqual(list(lines(path)), self.inventory)
            write(path, [self.original])
            self.assertEqual(list(lines(path)), [self.original])

    def test_verified_pins_episode_and_seen_is_not_a_split(self):
        rows = self.inventory + [record('verified/seen/01_002.wav', 'dev')]
        self.assertEqual(splits(rows), {'01': 'dev'})
        self.assertEqual(self.check([self.original], [self.copy]), (1, 0))
        with self.assertRaisesRegex(ValueError, 'conflicting'):
            splits(rows + [record('verified/test/01_003.wav', 'test')])
        with self.assertRaisesRegex(ValueError, 'leakage'):
            self.check([dict(self.original, split='train')], [self.copy])

    def test_reject_equal_count_with_missing_id(self):
        with self.assertRaisesRegex(ValueError, 'ID'):
            self.check([self.original, self.original], [])

    def test_reject_unknown_hold_and_changed_duration(self):
        with self.assertRaisesRegex(ValueError, 'reason'):
            self.check([self.original], [dict(self.copy, reason='other')])
        with self.assertRaisesRegex(ValueError, 'duration'):
            self.check([dict(self.original, end=0.9)], [self.copy])

    def test_pause_inside_audio_matches_punctuation(self):
        audio = np.repeat([0., 1., 0., 1., 0.], 200)
        result = dict(tokens=[dict(text='あ', end=0.4), dict(text='、', end=0.5)])
        gap, = candidates(silences(audio, 1000), result)
        self.assertEqual((gap['start'], gap['end'], gap['boundary']), (0.4, 0.6, True))
        self.assertEqual(gap['decision'], 'candidate')

    def test_reading_edit_preserves_filler(self):
        edit, = difference('id', 'まず', 'まずあの')['edits']
        self.assertEqual((edit['kind'], edit['after']), ('insert', 'あの'))


if __name__ == '__main__':
    unittest.main()
