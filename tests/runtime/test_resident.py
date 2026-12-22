import os
import socket
import subprocess
import sys
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
from unittest.mock import patch

import resident


class DummyWorker:
    def __init__(self, command, *, pack_int8):
        self.rate = 48000
        self.packed = pack_int8
        self.process = subprocess.Popen(
            [
                sys.executable,
                "-u",
                "-c",
                """import sys
for line in sys.stdin:
    if not line.strip():
        continue
    if line == '{"type":"cancel","id":"bouyomi-stop"}\\n':
        print('{"type":"cancelled","id":"bouyomi-stop"}')
    else:
        print(line.strip()*int(line))
""",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )

    def close(self):
        assert self.process.stdin and self.process.stdout
        self.process.stdin.close()
        self.process.wait(timeout=4)
        self.process.stdout.close()


class TestResident(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory(dir="/tmp")))
        self.enterContext(patch.object(resident, "DIRECTORY", self.path))
        self.enterContext(patch.object(resident, "ENABLED", self.path / "on"))
        self.enterContext(
            patch.dict(
                "sys.modules", irodori_worker=SimpleNamespace(Worker=DummyWorker)
            )
        )

    def serve(self):
        command = [
            sys.executable,
            "worker",
            "model",
            "--precision",
            "int8",
        ]
        listener = socket.socket(socket.AF_UNIX)
        listener.bind(str(self.path / "turbo.sock"))
        listener.listen(1)
        thread = Thread(
            target=resident.serve,
            args=(listener, resident.signature(command), command),
            daemon=True,
        )
        thread.start()
        return command, thread

    def test_repeated_turbo_reuses_the_same_worker_pipes(self):
        cmd, thread = self.serve()
        with patch.object(resident, "launch", side_effect=AssertionError):
            try:
                for _ in range(2):
                    with closing(resident.acquire(cmd)) as engine:
                        self.assertEqual(engine.rate, 48000)
                        engine.process.stdin.write("2\n")
                        self.assertEqual(engine.process.stdout.readline(), "22\n")
            finally:
                resident.control("off")
        thread.join(5)
        self.assertFalse(thread.is_alive())

    def test_restart_stops_worker_but_preserves_setting(self):
        resident.ENABLED.touch()
        command, thread = self.serve()
        with closing(resident.acquire(command)) as engine:
            self.assertEqual(engine.rate, 48000)
        resident.control("restart")
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertTrue(resident.ENABLED.exists())
        self.assertIsNone(resident.connect())

    def test_overlap_keeps_warm_worker_and_avoids_duplicate_weight_cache(self):
        command, thread = self.serve()
        try:
            with closing(resident.acquire(command)) as warm:
                with closing(resident.acquire(command)) as temporary:
                    self.assertFalse(temporary.packed)
                    temporary.process.stdin.write("3\n")
                    temporary.process.stdin.flush()
                    self.assertEqual(temporary.process.stdout.readline(), "333\n")
                self.assertEqual(temporary.process.returncode, 0)
                warm.process.stdin.write("2\n")
                self.assertEqual(warm.process.stdout.readline(), "22\n")
            with (
                patch.object(resident, "launch", side_effect=AssertionError),
                closing(resident.acquire(command)) as reused,
            ):
                self.assertEqual(reused.rate, 48000)
        finally:
            resident.control("off")
            thread.join(5)
        self.assertFalse(thread.is_alive())

    def test_disconnected_reader_cannot_leave_a_blocked_writer(self):
        command, thread = self.serve()
        with (
            self.assertRaises(ValueError),
            closing(resident.acquire(command)) as engine,
        ):
            engine.process.stdin.write("1000000\n")
            raise ValueError("aborted")
        thread.join(5)
        self.assertFalse(thread.is_alive())

    def test_explicit_stop_drains_old_output_before_reuse(self):
        command, thread = self.serve()
        try:
            with (
                self.assertRaises(SystemExit),
                closing(resident.acquire(command)) as engine,
            ):
                engine.process.stdin.write("1000000\n")
                raise SystemExit(143)
            with (
                patch.object(resident, "launch", side_effect=AssertionError),
                closing(resident.acquire(command)) as next_engine,
            ):
                next_engine.process.stdin.write("3\n")
                self.assertEqual(next_engine.process.stdout.readline(), "333\n")
        finally:
            resident.control("off")
            thread.join(5)
        self.assertFalse(thread.is_alive())

    def test_partial_or_missing_stop_ack_never_allows_reuse(self):
        with subprocess.Popen(
            [
                sys.executable,
                "-u",
                "-c",
                """import sys
print('{"type":"cancelled","id":"other"}')
sys.stdin.read()
""",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        ) as proc:
            self.assertFalse(resident.cancel_and_drain(proc, timeout=0.1))

    def test_idle_expiry_spares_active_reader_and_preserves_setting(self):
        with patch.dict(os.environ, BOUYOMI_RESIDENT_IDLE_SECONDS="1"):
            resident.ENABLED.touch()
            command, thread = self.serve()
            with closing(resident.acquire(command)) as engine:
                thread.join(1.1)
                self.assertTrue(thread.is_alive())
                engine.process.stdin.write("3\n")
                self.assertEqual(engine.process.stdout.readline(), "333\n")
            thread.join(4)
            self.assertFalse(thread.is_alive())
            self.assertTrue(resident.ENABLED.exists())
            self.assertIsNone(resident.connect())

    def test_expiry_waits_for_client_between_lock_and_connect(self):
        with (
            resident.lock(),
            socket.socket(socket.AF_UNIX) as listener,
            patch(
                "resident.select.select",
                side_effect=[([], [], []), ([listener], [], [])],
            ) as wait,
        ):
            self.assertTrue(resident.wait_for_client(listener, 0))
            self.assertGreater(wait.call_args.args[-1], 0)
            self.assertNotEqual(listener.fileno(), -1)

    def test_invalid_idle_timeout_fails_before_launch(self):
        for value in ("", "0", "-1", "nan", "0.5", "1000000000"):
            with (
                self.subTest(value=value),
                patch.dict(os.environ, BOUYOMI_RESIDENT_IDLE_SECONDS=value),
                patch.object(resident, "launch", side_effect=AssertionError),
                self.assertRaisesRegex(ValueError, "BOUYOMI_RESIDENT_IDLE_SECONDS"),
            ):
                resident.acquire([sys.executable])

    def test_changed_files_change_worker_signature(self):
        model = self.path / "test.gguf"
        model.write_bytes(b"first")
        cmd = [sys.executable, "worker", str(model)]
        before = resident.signature(cmd)
        model.write_bytes(b"second")
        self.assertNotEqual(before, resident.signature(cmd))

    def test_unsafe_directory_rejected(self):
        os.chmod(self.path, 0o755)
        with self.assertRaises(PermissionError):
            resident.lock()
