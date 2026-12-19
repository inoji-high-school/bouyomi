"""Download a pinned model into the installer's temporary directory."""

import subprocess
import time


def download(url, path):
    # curl --retry alone does not handle a truncated response (exit 18).
    # Each attempt starts at the original URL to obtain a fresh redirect.
    attempts = 4
    resume = False
    for attempt in range(1, attempts + 1):
        command = ["curl", "-fsSL", "--retry", "3", "--connect-timeout", "30"]
        if resume:
            command.extend(["--continue-at", "-"])
        try:
            subprocess.run([*command, "-o", path, url], check=True)
            return
        except subprocess.CalledProcessError as error:
            if attempt == attempts:
                raise
            if resume and error.returncode == 33:
                # The server ignored the Range request. A normal GET replaces
                # the partial file, and the installer verifies the final hash.
                resume = False
                print("途中から取得できないため、最初から取得します。", flush=True)
            elif error.returncode in (18, 28, 56, 92):
                size = path.stat().st_size if path.exists() else 0
                resume = size > 0
                print(
                    f"転送が中断しました。{size / 1_000_000:.1f} MB から"
                    f"再試行します（{attempt + 1}/{attempts}）。",
                    flush=True,
                )
            else:
                raise
        time.sleep(2 ** (attempt - 1))
