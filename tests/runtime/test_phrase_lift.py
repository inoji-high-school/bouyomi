from unittest import TestCase

from phrase_lift import direct


class TestPhraseLift(TestCase):
    def test_phrase_selection_and_bounds(self):
        model = {"mean": 1, "weights": {"R次": 2}}
        text = "あのね、ここから、次のお話を始めますよ。"
        self.assertEqual(
            direct(model, text, text), text.replace("次", "[excited, pitch lifts]次")
        )
        for tail in (
            "次です。",
            "次" + "あ" * 30,
            "別のお話を始めますよ。",
            "[quiet]次のお話を始めますよ。",
        ):
            line = "あのね、" + tail
            self.assertEqual(direct(model, line, line), line)

    def test_repair_preserves_words_and_dictionary(self):
        text = "地図を地図に描いて、その町の名所を探す。"
        self.assertEqual(
            direct({"mean": 0, "weights": {}}, text, text.replace("名所", "めいしょ")),
            "地図を……<emphasis>地図に</emphasis>描いて、[excited, pitch lifts]<fast>その町の</fast>めいしょを探す。",
        )

    def test_character_limit_uses_pronunciation(self):
        text = "それで、東京都の美術館と博物館を一日中見学しました。"
        self.assertEqual(direct({"mean": 3, "weights": {}}, text, text), text)

    def test_keep_a_repeated_syllable_in_the_reading(self):
        text = "迷って、結局もう一度聞いてみた。"
        reading = "ま、まよって、けっきょくもういちどきいてみた。"
        self.assertEqual(
            direct({"mean": 3, "weights": {}}, text, reading),
            reading.replace("けっきょく", "[excited, pitch lifts]けっきょく"),
        )
