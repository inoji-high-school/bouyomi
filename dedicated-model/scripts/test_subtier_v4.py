import unittest

from subtier_profile import analyze
from subtier_v4 import classify, decide


class TestComparison(unittest.TestCase):
    def test_same(self):
        for a, b in [
            ('歌います…', '歌います！'),
            ('１つ', '一つ'),
            ('十回', '10回'),
            ('番組です', '番組です'),
        ]:
            with self.subTest(a=a):
                self.assertEqual(decide(analyze(a, b))[0], 'match')

    def test_content_veto(self):
        for a, b in [
            ('橋', '箸'),
            ('あの人', '人'),
            ('あの、人', '人'),
            ('10回', '11回'),
            ('1、2', '12'),
            ('一、二', '12'),
            ('1.2', '12'),
            ('会います', '会いません'),
            ('休館', '休刊'),
            ('永田', '長田'),
            ('月', '日'),
            ('捨てる', '捨ている'),
            ('あの、橋', '箸'),
        ]:
            prefix = '赤い箱と青い箱を順に並べてから、最後にラベルを貼ります。'
            with self.subTest(a=a):
                self.assertEqual(
                    decide(analyze(prefix + a, prefix + b))[0], 'unresolved'
                )

    def test_limit(self):
        self.assertEqual(
            decide(analyze('今日は、あの、楽しいです', '今日は楽しいです'))[0], 'minor'
        )
        self.assertEqual(
            decide(analyze('あの、楽しいです', '楽しいです'))[1], 'high_cer'
        )
        self.assertEqual(
            decide(analyze('模型を組み立ててるのかな', '模型を組み立てているのかな'))[0],
            'minor',
        )

    def test_misaligned(self):
        with self.assertRaises(ValueError):
            list(
                classify(
                    [dict(id='a', tier='asr', asr_subtier='match')],
                    [dict(id='b', v3='match')],
                )
            )
