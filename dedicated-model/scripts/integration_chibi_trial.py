import unittest
from pathlib import Path
from unittest.mock import patch

from chibi_trial import MODES, OUT, report, sample
from inventory import lines, read
from prepare import difference, reading


class ChibiTrial(unittest.TestCase):
    def setUp(self):
        # These exact strings are the committed Layer 1 baseline and must
        # also be reproducible when a local corpus dictionary is installed.
        from pronunciation import use_layer0
        self.enterContext(use_layer0.set(False))

    def test_fixed_inputs_match_stage_one(self):
        rows, entries = sample()
        self.assertEqual(rows, list(lines(OUT/'inputs.jsonl')))
        run, = lines(OUT/'run.jsonl')
        routes = run['routes']
        self.assertEqual(routes['literal'] | routes['add_word'], entries)
        self.assertFalse(routes['literal'].keys() & routes['add_word'].keys())

    def test_raw_predictions_explain_every_candidate(self):
        reviews = read(Path(__file__).with_name('chibi_review.json'))
        rows = list(lines(OUT/'inputs.jsonl'))
        candidates = list(lines(OUT/'candidates.jsonl'))
        for mode in MODES:
            predictions = lines(OUT/(mode+'.jsonl'))
            expected = []
            for row, p in zip(rows, predictions, strict=True):
                self.assertEqual(row['id'], p['id'])
                self.assertEqual(len(p['pitch']), len(p['symbols']))
                if p['layer1_error']:
                    self.assertFalse(p['symbols'])
                    self.assertTrue(p['kana'])
                else:
                    self.assertTrue(p['symbols'])
                edits = difference(row['id'], reading(p['kana']), reading(row['haas']))['edits']
                self.assertEqual(edits, p['edits'])
                if edits:
                    self.assertEqual(p['reason'], 'chibi_haas_mismatch')
                    verdict = 'unreviewed'
                    if row['sample']:
                        review = reviews[Path(row['path']).stem]
                        self.assertEqual(review['sha256'], row['sha256'])
                        self.assertEqual(review['kana'], p['kana'])
                        verdict = review['verdict']
                    expected.append((row['id'], edits, verdict))
            self.assertEqual(expected, [(r['id'], r['edits'], r['verdict'])
                                        for r in candidates if r['mode'] == mode])

    def test_stale_results_are_not_reported(self):
        with patch('chibi_trial.fingerprints', return_value={}):
            self.assertNotIn('中央値', report())
