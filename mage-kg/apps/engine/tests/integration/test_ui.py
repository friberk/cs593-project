"""`mage ui` with no engine running starts one in the foreground and opens the browser."""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

TOKEN = "integration-ui-token-0123456789-abcdefghijk"
DEADLINE_S = 30.0


def test_ui_without_an_engine_starts_one_and_opens_the_browser(tmp_path: Path) -> None:
    opened = tmp_path / "opened-url"
    browser = tmp_path / "record-browser"
    # webbrowser runs $BROWSER with the URL as its argument.
    browser.write_text(f'#!/bin/sh\nprintf "%s" "$1" > "{opened}"\n')
    browser.chmod(0o700)
    env = {name: value for name, value in os.environ.items() if not name.startswith("MAGE_")}
    env.update(MAGE_ENGINE_TOKEN=TOKEN, BROWSER=str(browser))
    data_dir = tmp_path / "data"
    stdout_path = tmp_path / "ui.stdout"

    with stdout_path.open("wb") as stdout:
        process = subprocess.Popen(
            [sys.executable, "-m", "mage_engine", "ui", "--data-dir", str(data_dir)],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=subprocess.STDOUT,
            cwd=tmp_path,
        )
        try:
            deadline = time.monotonic() + DEADLINE_S
            while not (opened.exists() and opened.read_text()):
                assert process.poll() is None, stdout_path.read_text()
                assert time.monotonic() < deadline, "the browser was never opened"
                time.sleep(0.05)
            url = opened.read_text()

            process.send_signal(signal.SIGINT)
            exit_code = process.wait(timeout=DEADLINE_S)
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()

    output = stdout_path.read_text()
    assert exit_code == 0, output
    assert url.startswith("http://127.0.0.1:")
    assert url.endswith(f"/?token={TOKEN}")
    engine_url = url.removesuffix(f"/?token={TOKEN}")
    assert f"Opened MAGE at {engine_url}" in output
    assert TOKEN not in output
    assert not (data_dir / "engine.json").exists()
