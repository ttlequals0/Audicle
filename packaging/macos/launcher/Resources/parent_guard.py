import os
import runpy
import select
import sys
import threading


def _exit_when_launcher_is_gone() -> None:
    # Raw reads: a buffered read would hold the stdin lock and abort a normal interpreter exit.
    while os.getppid() == _LAUNCHER_PID:
        try:
            # The timeout re-checks: macOS can miss the wakeup when the last writer closes.
            if not select.select([0], [], [], 1.0)[0]:
                continue
            if not os.read(0, 4096):
                break
        except BlockingIOError:  # an event loop may have made stdin non-blocking
            continue
        except OSError:
            break
    os._exit(0)


_LAUNCHER_PID = os.getppid()
# The launcher holds the write end of our stdin pipe; EOF or a new parent means the launcher is gone.
threading.Thread(target=_exit_when_launcher_is_gone, daemon=True).start()
sys.path.insert(0, os.getcwd())  # `python -m` puts the working directory on the path; a script does not.
sys.argv = sys.argv[1:]  # <module> <args...>, as after `python -m`
if sys.argv[0].endswith(".py"):
    runpy.run_path(sys.argv[0], run_name="__main__")
else:
    runpy.run_module(sys.argv[0], run_name="__main__", alter_sys=True)
