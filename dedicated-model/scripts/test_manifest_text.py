import unittest
from unittest.mock import patch

from asr_normalize import canonical
from manifest_text import affected, dictionary_fields, kana_sentence, publish, version
from pronunciation import Dictionary


class ManifestText(unittest.TestCase):
    def example(self, source, tier='verified'):
        return dict(
            text=source,
            id='sample',
            path='sample.flac',
            split='train',
            tier=tier,
            **dictionary_fields(source, tier, 'sample'),
        )

    def test_untouched_spelling_and_punctuated_input(self):
        original = 'abs、キレキレ係です。'
        row = dict(
            text=canonical(original)[0],
            text_v1=original,
            tier='asr',
            path='sample.flac',
        )
        result = publish(row, {'reading_edits': []}, None, 'test')
        self.assertEqual(result['text'], original)
        self.assertEqual(result['normalized_text'], 'ABS、ケレケレ係です。')
        self.assertEqual(
            result['dictionary_text'], 'エービーエス、ケレケレガカリです。'
        )
        self.assertEqual(result['reading_text'], 'えーびーえす、けれけれがかりです。')
        self.assertEqual(result['dictionary_version'], 'test')

    def test_verified_and_residuals(self):
        row = dict(text='TTSです。', tier='verified', path='sample.flac')
        self.assertEqual(
            publish(row, None, None, 'v')['reading_text'], 'てぃーてぃーえすです。'
        )
        self.assertEqual(kana_sentence('はい、12。', []), ('はい、じゅうに。', ['12']))
        self.assertEqual(
            kana_sentence(
                'あ、入った。', [dict(at=1, before='いっっ', after='はいっ')]
            ),
            ('あ、はいった。', []),
        )

    def test_addition_and_longer_match_do_not_invalidate_unrelated_rows(self):
        old = Dictionary(base={'AI': 'えーあい'})
        new = Dictionary(
            base={'AI': 'えーあい', 'AI技術': 'えーあいぎじゅつ', 'XYZ': 'てすと'}
        )
        with (
            patch('lexicon.default_dictionary', return_value=old),
            patch('manifest_text.default_dictionary', return_value=old),
        ):
            rows = [self.example(s) for s in ('AI技術', 'XYZ', 'MAIL', 'AI', '[XYZ]')]
            self.assertFalse(list(affected(rows)))
        with (
            patch('lexicon.default_dictionary', return_value=new),
            patch('manifest_text.default_dictionary', return_value=new),
        ):
            changed = list(affected(rows))
        self.assertEqual([x['after'] for x in changed], ['えーあいぎじゅつ', 'てすと'])

    def test_removal_and_hidden_change(self):
        old = Dictionary(base={'iphone': 'べつ', 'XYZ': 'てすと'})
        new = Dictionary(base={'iphone': 'よみ'})
        with (
            patch('lexicon.default_dictionary', return_value=old),
            patch('manifest_text.default_dictionary', return_value=old),
        ):
            rows = [self.example(s) for s in ('iphone', 'XYZ')]
        with (
            patch('lexicon.default_dictionary', return_value=new),
            patch('manifest_text.default_dictionary', return_value=new),
        ):
            self.assertEqual([x['before'] for x in affected(rows)], ['てすと'])

    def test_version_covers_both_files(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from manifest_text import LAYER0, PROJECT

        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'config').mkdir()
            (root / 'src').mkdir()
            for name in ('term_matcher.py', 'pronunciation.py'):
                (root / 'src' / name).write_text(name)
            lower = root / LAYER0.name
            upper = root / 'config' / PROJECT.name
            lower.write_text('base')
            upper.write_text('curated')
            with (
                patch('manifest_text.PROJECT', upper),
                patch('manifest_text.LAYER0', lower),
            ):
                first = version()
                self.assertEqual(first, version())
                lower.write_text('changed')
                second = version()
                upper.write_text('changed')
                third = version()
                self.assertEqual(
                    len({s['dictionary_version'] for s in [first, second, third]}), 3
                )
