"""Test support: a stand-in for the index worker's interpreter that holds each attempt until the
test lets it go.

`SubprocessIndexWorker(python=…)` is given a shim that runs this file with the real interpreter
(`install_held_worker` in `conftest.py`), so it starts in the repository's index folder, with
the worker's arguments and its small fixed environment. It writes its pid to `hold.pid` and makes
`hold.fifo` there (its path comes from its working folder, never from the environment), then
blocks reading the FIFO: a test that sees `<index folder>/hold.fifo` opens
it for writing and closes it to release the attempt, an event rather than a sleep. While held it
exits at stdin's end, as the real worker's watchdog does, so a killed engine leaves no process
behind. Released, it becomes the real interpreter with the worker's arguments (`os.execv`, so the
pid stays). Nothing in the engine switches for it.
"""

import os
import sys
import threading

HOLD = "hold.fifo"
PID = "hold.pid"


def _exit_at_stdin_eof() -> None:
    while os.read(0, 65536):
        pass
    os._exit(70)


def main() -> None:
    threading.Thread(target=_exit_at_stdin_eof, name="stdin watchdog", daemon=True).start()
    with open(PID, "w", encoding="utf-8") as pid:
        pid.write(str(os.getpid()))
    os.mkfifo(HOLD)
    with open(HOLD, "rb") as hold:
        hold.read()
    os.execv(sys.executable, [sys.executable, *sys.argv[1:]])


if __name__ == "__main__":
    main()
