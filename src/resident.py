"""Keep one PDD worker warm. Only the active reader owns its pipes."""

import fcntl
import hashlib
import json
import os
import select
import signal
import socket
import stat
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from time import monotonic
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
ENABLED = ROOT / "output" / ".resident"
KEY = hashlib.sha256(os.fsencode(ROOT)).hexdigest()[:16]
DIRECTORY = Path(f"/tmp/bouyomi-{os.getuid()}-{KEY}")


def lock():
    DIRECTORY.mkdir(mode=0o700, exist_ok=True)
    info = DIRECTORY.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
    ):
        raise PermissionError(
            f"常駐用ディレクトリの権限を確認してください。{DIRECTORY}"
        )
    handle = (DIRECTORY / "turbo.lock").open("a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        return None
    return handle


def signature(command):
    paths = [Path(__file__), Path(command[0])]
    for arg in command[2:]:
        if arg.endswith(".gguf"):
            paths.append(Path(arg.split("=", 1)[-1]))
    stamps = [(s.st_ino, s.st_size, s.st_mtime_ns) for s in (p.stat() for p in paths)]
    env = {
        k: v
        for k, v in os.environ.items()
        if k.startswith(("BOUYOMI_", "OMP_", "OPENBLAS_", "VECLIB_", "IRODORI_"))
    }
    return hashlib.sha256(
        json.dumps([command, stamps, env], sort_keys=True).encode()
    ).digest()


def connect():
    channel = socket.socket(socket.AF_UNIX)
    try:
        channel.connect(str(DIRECTORY / "turbo.sock"))
    except FileNotFoundError, ConnectionRefusedError:
        channel.close()
        return None
    return channel


def control(action):
    if action == "on":
        ENABLED.parent.mkdir(exist_ok=True)
        ENABLED.touch(mode=0o600)
        print("turbo の常駐を有効にしました。次の --turbo で起動します。")
        return
    handle = lock()
    if handle is None:
        if action in ("off", "restart"):
            raise RuntimeError("合成中です。終了後にもう一度試してください。")
        print("常駐合成器を使用中")
        return
    with handle:
        if action == "off":
            ENABLED.unlink(missing_ok=True)
        channel = connect()
        status = "停止中"
        if channel:
            with channel:
                if action in ("off", "restart"):
                    channel.sendall(b"Q")
                    channel.recv(1)
                else:
                    channel.sendall(b"?")
                    status = channel.recv(256).decode() or status
        if action == "restart":
            print("常駐ワーカーを停止しました。次の --turbo で起動し直します。")
            return
        print("turbo 自動常駐", "ON" if ENABLED.exists() else "OFF", status)


def cancel_and_drain(proc, timeout=0.5):
    """Reuse only after the single-lane worker has joined and acknowledged."""
    assert proc.stdin and proc.stdout
    request = b'\n{"type":"cancel","id":"bouyomi-stop"}\n'
    ack = b'{"type":"cancelled","id":"bouyomi-stop"}\n'
    deadline = monotonic() + timeout
    try:
        # The caller has closed both borrowed descriptors. A short write or
        # partial old line is never a reason to hand out an unsynced pipe.
        if not select.select([], [proc.stdin], [], 0)[1]:
            return False
        if os.write(proc.stdin.fileno(), request) != len(request):
            return False
        tail = b""
        while (remaining := deadline - monotonic()) > 0:
            if not select.select([proc.stdout], [], [], remaining)[0]:
                return False
            chunk = os.read(proc.stdout.fileno(), 65536)
            if not chunk:
                return False
            tail = (tail + chunk)[-len(ack) - 1 :]
            if tail in (ack, b"\n" + ack):
                return True
    except OSError:
        return False
    return False


def idle_seconds():
    value = os.getenv("BOUYOMI_RESIDENT_IDLE_SECONDS")
    if value is None:
        return None
    if not value.isascii() or not value.isdecimal() or len(value) > 9 or not int(value):
        raise ValueError(
            "BOUYOMI_RESIDENT_IDLE_SECONDS は9桁以内の正の整数で指定してください。"
        )
    return int(value)


def wait_for_client(listener, deadline):
    if deadline is None:
        return True
    remaining = max(0, deadline - monotonic())
    while not select.select([listener], [], [], remaining)[0]:
        # A caller takes the lock before connecting. Retire the socket only
        # when no request is between those two operations.
        handle = lock()
        if handle is not None:
            with handle:
                listener.close()
            return False
        remaining = 0.1
    return True


def serve(listener, key, command):
    sys.path.insert(0, str(ROOT / "build/irodori-cpu-0.2.1/skills/irodori-cpu/scripts"))
    from irodori_worker import Worker

    packed = command[command.index("--precision") + 1] == "int8"
    with listener, closing(Worker(command, pack_int8=packed)) as engine:
        proc = engine.process
        assert proc.stdin and proc.stdout
        timeout = idle_seconds()
        deadline = monotonic() + timeout if timeout is not None else None
        while wait_for_client(listener, deadline):
            client, _ = listener.accept()
            with client:
                op = client.recv(1)
                if op == b"Q":
                    proc.stdin.close()
                    proc.wait()
                    break
                if op == b"?":
                    if proc.poll() is None:
                        client.sendall(
                            f"PID {proc.pid} {Path(command[2]).stem} {command[command.index('--precision') + 1]}".encode()
                        )
                    continue
                if (
                    op != b"R"
                    or client.recv(32, socket.MSG_WAITALL) != key
                    or proc.poll() is not None
                ):
                    proc.stdin.close()
                    proc.wait()
                    break
                socket.send_fds(
                    client,
                    [engine.rate.to_bytes(4)],
                    [proc.stdin.fileno(), proc.stdout.fileno()],
                )
                try:
                    result = client.recv(1)
                except ConnectionResetError:
                    result = b""
                if timeout is not None:
                    deadline = monotonic() + timeout
                if result == b"C" and cancel_and_drain(proc):
                    continue
                if result != b"D":
                    # The abandoned client's pipe may be full. Closing stdin
                    # and waiting alone would leave the writer blocked.
                    proc.terminate()
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                    break
                client.sendall(b"K")


def launch(key, command):
    address = DIRECTORY / "turbo.sock"
    address.unlink(missing_ok=True)
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(address))
        listener.listen(1)
        fd = listener.fileno()
        subprocess.Popen(
            [
                sys.executable,
                "-I",
                __file__,
                str(fd),
                key.hex(),
                json.dumps(command),
            ],
            pass_fds=(fd,),
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=ROOT,
        )
        return connect()


def acquire(command):
    from irodori_worker import Worker

    idle_seconds()
    handle = lock()
    if handle is None:
        print(
            "常駐中の合成器が使用中のため、この音声は別プロセスで生成します。",
            file=sys.stderr,
        )
        # An overlapping request exits after this job. Keep the warm worker's
        # packed weights, but do not allocate a second persistent copy.
        return Worker(command, pack_int8=False)

    class Borrowed(Worker):
        def __init__(self, channel, rate, pipes):
            self.channel = channel
            self.rate = rate
            self.count = 0
            self.process = SimpleNamespace(
                stdin=os.fdopen(pipes[0], "w", encoding="utf-8", buffering=1),
                stdout=os.fdopen(pipes[1], "r", encoding="utf-8"),
            )

        def close(self):
            with handle, self.channel:
                assert self.process.stdin and self.process.stdout
                self.process.stdin.close()
                self.process.stdout.close()
                error = sys.exception()
                if isinstance(error, SystemExit) and error.code == 128 + signal.SIGTERM:
                    self.channel.sendall(b"C")
                elif error is None:
                    self.channel.sendall(b"D")
                    if self.channel.recv(1) != b"K":
                        raise RuntimeError("常駐プロセスが終了しました。")

    try:
        key = signature(command)
        channel = connect()
        for fresh in (False, True):
            if fresh:
                channel = launch(key, command)
            if channel is None:
                continue
            try:
                channel.sendall(b"R" + key)
                data, pipes, _, _ = socket.recv_fds(channel, 4, 2)
                if len(pipes) == 2 and len(data) == 4:
                    return Borrowed(channel, int.from_bytes(data), pipes)
                for fd in pipes:
                    os.close(fd)
            except BrokenPipeError, ConnectionResetError:
                pass
            channel.close()
        raise RuntimeError("常駐合成器を起動できません。")
    except BaseException:
        handle.close()
        raise


if __name__ == "__main__":
    os.umask(0o077)
    os.environ["BOUYOMI_RESIDENT_CANCEL"] = "1"
    sock = socket.socket(fileno=int(sys.argv[1]))
    DIRECTORY = Path(sock.getsockname()).parent
    serve(
        sock,
        bytes.fromhex(sys.argv[2]),
        json.loads(sys.argv[3]),
    )
