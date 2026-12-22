import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from reading_check import MAX_SAMPLES, check_reading


class TestReadingCheck(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.log = Path(tmp.name) / "output" / "errors.jsonl"
        self.first = range(100)
        self.retry = Mock(return_value=range(110))

    def check(self, *heard):
        return check_reading(
            "≠ME",
            "ノットイコールミー",
            self.first,
            35,
            self.retry,
            Mock(side_effect=heard),
            self.log,
        )

    def test_failed_audio_audit_keeps_initial_take_and_records_reason(self):
        result = check_reading(
            "声",
            "こえ",
            self.first,
            35,
            self.retry,
            Mock(side_effect=["あ", "こえ"]),
            self.log,
            audit=lambda audio: "音割れ",
        )
        self.assertEqual(result, (self.first, 35))
        record = json.loads(self.log.read_text())
        self.assertFalse(record["accepted"])
        self.assertEqual(record["retry_issue"], "音割れ")

    def test_matching_take_needs_no_retry_or_log(self):
        audio, seed = self.check("not equal me")
        self.assertIs(audio, self.first)
        self.assertEqual(seed, 35)
        self.retry.assert_not_called()
        self.assertFalse(self.log.exists())

    def test_retry_once_and_keep_log_for_review(self):
        audio, seed = self.check("思いにい", "ノットイコールミー")
        self.assertIs(audio, self.retry.return_value)
        self.assertEqual(seed, 10042)
        self.retry.assert_called_once_with(seed)
        self.assertEqual(self.check("思いにい", "ミー"), (self.first, 35))
        rows = [
            json.loads(line)
            for line in self.log.read_text(encoding="utf-8").splitlines()
        ]
        self.assertEqual([row["accepted"] for row in rows], [True, False])
        self.assertEqual(rows[0]["text"], "≠ME")
        self.assertEqual(rows[0]["heard"], "思いにい")
        self.assertEqual(rows[1]["retry_heard"], "ミー")

    def test_wrong_duration_or_partial_transcript_cannot_win(self):
        for length in (79, 121, MAX_SAMPLES + 1):
            self.retry.return_value = range(length)
            self.assertEqual(self.check("違う", "ノットイコールミー"), (self.first, 35))

    def test_skip_unscorable_lines_instead_of_transcribing_a_prefix(self):
        transcribe = Mock()
        for line, audio in [("…", self.first), ("おはよう", range(MAX_SAMPLES + 1))]:
            self.assertEqual(
                check_reading(line, line, audio, 0, self.retry, transcribe, self.log),
                (audio, 0),
            )
        transcribe.assert_not_called()
        self.retry.assert_not_called()
        self.assertFalse(self.log.exists())
