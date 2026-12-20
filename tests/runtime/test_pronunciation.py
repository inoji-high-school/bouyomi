import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from pronunciation import Dictionary, default_dictionary, reading_key


class TestDictionary(unittest.TestCase):
    def setUp(self):
        # These exact strings are the committed Layer 1 baseline and must
        # also be reproducible when a local corpus dictionary is installed.
        from pronunciation import use_layer0

        self.enterContext(use_layer0.set(False))

    def test_read_numbers_by_context_only(self):
        pronounce = default_dictionary()
        for line, expected in (
            ("受付は3〜5名です。", "受付は3から5名です。"),
            ("到着は3〜4分後です。", "到着は3から4分後です。"),
            ("公開日は7/20です。", "公開日は7月20日です。"),
            ("配信日は６／９、収録日は5/31。", "配信日は6月9日、収録日は5月31日。"),
            ("あと2〜3日後です。", "あと2から3日後です。"),
            ("4〜5時間後、3〜5分前。", "4から5時間後、3から5分前。"),
            ("開演日は１２／２４です。", "開演日は12月24日です。"),
            ("２～４人、10〜12本", "２から４人、10から12本"),
            ("分数の4/5です。", "分数の5分の4です。"),
            ("分数は７／１２。", "分数は１２分の７。"),
            ("次の開催日は4/5です。", "次の開催日は4月5日です。"),
            ("日付は０２／２９。", "日付は2月29日。"),
            ("締切は12/1、メモは4/5", "締切は12月1日、メモは4/5"),
        ):
            with self.subTest(line=line):
                self.assertEqual(pronounce(line), expected)
        for line in (
            "公開日は7/32、3〜4日前後、3〜5日後半、予定は7/20。",
            "開演日は4/31、3〜4分後半、型番A3〜4分後。",
            "受付番号007、型番A12、4/5、4/5/6、分数の3/0、日付は2/30。",
            "3〜5、A3〜5名、1.3〜5名、3〜5人形、ね〜、あ〜、１日休む。",
            "分数の4/5,000、日付は4/5，000、型番＿3〜5名、1,200〜1500円。",
            "12月1日に1日休む。朝7時30分。型番4/5、v3.05、IDは007。",
            "https://example.org/3〜5名 [3〜5名] <分数の4/5>",
        ):
            with self.subTest(line=line):
                self.assertEqual(pronounce(line), line)

    def test_script_dictionary_can_override_number_reading(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "custom.json"
            path.write_text('{"4/5":"よんすらっしゅご"}', encoding="utf-8")
            self.assertEqual(Dictionary(path)("日付は4/5"), "日付はよんすらっしゅご")

    def test_alphabet_width_in_dictionary_and_identifiers(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "custom.json"
            path.write_text(
                '{"API":"エーピーアイ","Wi-Fi":"ワイファイ"}', encoding="utf-8"
            )
            pronounce = Dictionary(path)
            self.assertEqual(
                pronounce("ＡＰＩ・Ｗｉ－Ｆｉ"), "エーピーアイ・ワイファイ"
            )
            self.assertEqual(pronounce("ＡPI・Wi－Ｆi"), "エーピーアイ・ワイファイ")
            line = (
                "https://example.org/ＡPI・ＡPI@example.org・Wi－Ｆi@example.org・"
                "ＡPI２・Ｗi－Fi_1・ＸAPI・API２・API_KEY・ＡＰＩ＿KEY・https://example.org/API・[ＡＰＩ]"
            )
            self.assertEqual(pronounce(line), line)
            path.write_text('{"API":"エーピーアイ","ＡＰＩ":"あぴ"}', encoding="utf-8")
            self.assertEqual(Dictionary(path)("API、ＡＰＩ"), "エーピーアイ、あぴ")

    def test_group_names_and_nicknames(self):
        pronounce = default_dictionary()
        self.assertEqual(
            pronounce("≠MEの山田太郎です。＝LOVEと≒JOY。"),
            "ノットイコールミーの山田太郎です。イコールラブとニアリーイコールジョイ。",
        )
        self.assertEqual(pronounce("≠ＭＥと=LOVE"), "ノットイコールミーとイコールラブ")
        line = "あの…ノイミーとイコラブとニアジョイ。たろう、イコノイジョイ！"
        self.assertEqual(pronounce(line), line)

    def test_mixed_width_names_and_speech_terms(self):
        pronounce = default_dictionary()
        self.assertEqual(
            pronounce("≠ＭE、＝ＬＯＶＥ、=ＬOＶE、≒JＯY、Ｃodex、ＴＴＳ"),
            "ノットイコールミー、イコールラブ、イコールラブ、ニアリーイコールジョイ、コーデックス、ティーティーエス",
        )
        line = "≠ＭＥＥＴＩＮＧ、＝ＬＯＶＥ２、≒ＪＯＹ＿X、[≠ＭE]、MyCodex、TTS_1、https://example.org/≠ME/＝LOVE/≒ＪＯＹ"
        self.assertEqual(pronounce(line), line)
        with TemporaryDirectory() as d:
            path = Path(d) / "custom.json"
            path.write_text(
                '{"＝LOVE":"イコラブ","≒ＪＯＹ":"ニアジョイ"}', encoding="utf-8"
            )
            self.assertEqual(
                Dictionary(path)("＝ＬOVE、=LOVE、≒ＪＯＹ"),
                "イコラブ、イコールラブ、ニアジョイ",
            )

    def test_public_dictionary_only_for_complete_proper_nouns(self):
        pronounce = default_dictionary()
        self.assertEqual(
            pronounce("昨日、はてなブログとGitHub、YouTubeとSHOWROOMを見た。"),
            "昨日、ハテナブログとギットハブ、ユーチューブとショールームを見た。",
        )
        line = "DM、SNS、郵便局。≠MEETING、=LOVELY、MyGitHub、GitHub_2、GitHubXYZ"
        self.assertEqual(pronounce(line), line)

    def test_markup_and_addresses_stay_intact(self):
        line = "[GitHub] <YouTube> https://example.org/?name=LOVE GitHub@example.com"
        self.assertEqual(default_dictionary()(line), line)

    def test_overrides_longest_term_and_no_cascading(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "custom.json"
            path.write_text(
                '{"≠ME":"ノイミー","ノイミー":"のいみー","≠ME会":"のいみーかい","GitHub":"ぎっとはぶ"}',
                encoding="utf-8",
            )
            self.assertEqual(
                Dictionary(path)("≠MEと≠ME会。GitHubと＝LOVE"),
                "ノイミーとのいみーかい。ぎっとはぶとイコールラブ",
            )
            self.assertEqual(default_dictionary()("≠ME"), "ノットイコールミー")

    def test_reject_bad_dictionary(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "custom.json"
            for data in (
                "[]",
                '{"":"ア"}',
                '{"本":5}',
                '{"本":"[happy]"}',
                '{"本":"ホン","本":"もと"}',
            ):
                with self.subTest(data=data), self.assertRaises(ValueError):
                    path.write_text(data, encoding="utf-8")
                    Dictionary(path)

    def test_asr_variants_are_comparison_only(self):
        for text, heard in (
            (
                "わたし、≠MEの曲をよく聴くんです。",
                "私、Not Equal Meの曲をよく聞くんです",
            ),
            ("イコールラブとニアリーイコールジョイ", "Equal Loveとnearly equal joy"),
            ("山田太郎", "やまだたろう"),
            ("≠MEの山田太郎", "NotEqualMeの山田太郎"),
        ):
            self.assertEqual(reading_key(text), reading_key(heard))
        self.assertNotEqual(reading_key("≠ME"), reading_key("ME"))
        self.assertNotEqual(reading_key("≠ME"), reading_key("ノイミー"))
        self.assertNotEqual(reading_key("山田太郎"), reading_key("山川太郎"))
