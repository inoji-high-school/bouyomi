import unittest
from unittest.mock import patch

from dictionary_coverage import BASELINE, EVIDENCE, REVIEWS, audit, evidence
from inventory import DATA, lines, read
from lexicon import registered
from pronunciation import Dictionary
from subtier_profile import PROFILE, SOURCE
from subtier_v4 import OUTPUT, decide


class CorpusChecks(unittest.TestCase):
    def test_all_attestations(self):
        from pronunciation import use_layer0
        self.enterContext(use_layer0.set(False))
        manifest = list(lines(DATA/'dataset-manifest-v1.jsonl'))
        old = list(lines(BASELINE))
        locations, _, _ = audit(manifest, old)
        reviews = read(REVIEWS)
        hashes = {r['id']: r['sha256'] for r in lines(DATA/'inventory.jsonl')}
        self.assertEqual(list(evidence(locations, reviews, hashes)), list(lines(EVIDENCE)))
        texts = {r['id']: r['text'] for r in manifest}
        for word in reviews:
            self.assertTrue(locations[word])
            for hit in locations[word]:
                self.assertEqual(texts[hit['id']][hit['start']:hit['end']], word)
        with self.assertRaisesRegex(ValueError, 'unattested'):
            list(evidence({}, reviews, hashes))
        with self.assertRaisesRegex(ValueError, 'unattested'):
            list(evidence(locations, reviews, dict.fromkeys(hashes, 'changed')))
        with self.assertRaisesRegex(ValueError, 'requires a review'):
            list(evidence(locations, {}, hashes))
        with self.assertRaisesRegex(ValueError, 'corpus changed'):
            audit([dict(manifest[0], text='差し替え')], old[:1])

    def test_generated_layer_and_preserved_syntax(self):
        from layer0 import CORPUS, LAYER0, METADATA, extract, sha, Sudachi
        from inventory import lines
        from pronunciation import default_dictionary, reading_key
        info, = lines(METADATA)
        words = list(extract(lines(CORPUS), Sudachi(dict='full'), info['source']))
        self.assertTrue(all(w['count'] > 0 for w in words))
        self.assertEqual(len(words), info['words'])
        if LAYER0.exists():
            self.assertEqual(sha(LAYER0), info['output'])
            self.assertEqual(words, list(lines(LAYER0)))
            dictionary = default_dictionary()
        else:
            dictionary = Dictionary(base={w['word']:w['kana'] for w in words})
        for word, kana in dictionary.entries.items():
            self.assertEqual(dictionary(word), kana)
            with patch('lexicon.default_dictionary', return_value=dictionary):
                self.assertEqual(registered(word), kana)
            if LAYER0.exists():
                self.assertEqual(reading_key(word), reading_key(kana))
        self.assertEqual(dictionary('iphone'), 'アイフォン')
        self.assertEqual(dictionary('受付は3〜5名です。'), 'ウケツケは3から5名です。')
        self.assertEqual(dictionary('配信日は６／９。'), '配信日は6月9日。')
        self.assertEqual(dictionary('SNS、郵便局。'), 'エスエヌエス、ユウビンキョク。')
        line = '[東京] <番組> https://example.org/ai abc@example.com MAIL'
        self.assertEqual(dictionary(line), line)

    def test_manifest(self):
        ds = iter(lines(PROFILE))
        for a, b in zip(lines(SOURCE), lines(OUTPUT), strict=True):
            if a['tier'] == 'verified':
                self.assertEqual(a, b)
                continue
            d = next(ds)
            self.assertEqual(d['id'], a['id'])
            self.assertEqual(b['previous_asr_subtier'], a['asr_subtier'])
            self.assertEqual(b['previous_asr_reason'], a['asr_reason'])
            self.assertEqual(
                dict(a, asr_subtier=b['asr_subtier'], asr_reason=b['asr_reason']),
                {k: b[k] for k in a},
            )
            self.assertEqual((b['asr_subtier'], b['asr_reason']), decide(d))
            if d.get('content_delta'):
                self.assertEqual(b['asr_subtier'], 'unresolved')
            if b['asr_subtier'] == 'minor':
                self.assertLessEqual(d['errors'] * 5, d['length'])
        self.assertIsNone(next(ds, None))
