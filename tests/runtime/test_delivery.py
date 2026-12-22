import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from delivery import audit_take, default_profile


class TestTakeAudit(unittest.TestCase):
    def test_accepts_a_quiet_tail_but_rejects_clipping_and_truncation(self):
        audio = np.full(48000, 0.1)
        self.assertIsNotNone(audit_take(audio, 48000))
        audio[-2400:] = 0.001
        self.assertIsNone(audit_take(audio, 48000))
        audio[0] = -1
        self.assertIsNotNone(audit_take(audio, 48000))
        self.assertIsNotNone(audit_take(np.zeros(48000), 48000))
        self.assertIsNotNone(audit_take(np.zeros(2400), 48000))


class TestProfiles(unittest.TestCase):
    def test_local_overrides_user_and_invalid_config_is_reported(self):
        with (
            TemporaryDirectory() as folder,
            patch.dict("os.environ", XDG_CONFIG_HOME=folder),
        ):
            root = Path(folder)
            user = root / "bouyomi/config.toml"
            local = root / "config/local.toml"
            self.assertEqual(default_profile(root), "standard")
            user.parent.mkdir()
            user.write_text('profile = "expressive"')
            self.assertEqual(default_profile(root), "expressive")
            local.parent.mkdir()
            local.write_text('profile = "radio"')
            self.assertEqual(default_profile(root), "radio")
            for invalid in (
                'profile = "unknown"',
                "profile = [1]",
                'unknown = "radio"',
                "profile = ",
            ):
                local.write_text(invalid)
                with self.assertRaises(ValueError):
                    default_profile(root)
