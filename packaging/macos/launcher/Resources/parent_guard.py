import os
import runpy
import sys
import threading

# The launcher holds the write end of our stdin pipe; EOF means the launcher is gone.
threading.Thread(target=lambda: (sys.stdin.buffer.read(), os._exit(0)), daemon=True).start()
sys.path.insert(0, os.getcwd())  # `python -m` puts the working directory on the path; a script does not.
sys.argv = sys.argv[1:]  # <module> <args...>, as after `python -m`
if sys.argv[0].endswith(".py"):
    runpy.run_path(sys.argv[0], run_name="__main__")
else:
    runpy.run_module(sys.argv[0], run_name="__main__", alter_sys=True)
