"""Send CTRL_C_EVENT to the console that process <pid> is attached to."""

import ctypes
import sys

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
pid = int(sys.argv[1])
k32.FreeConsole()
ok = k32.AttachConsole(pid)
k32.SetConsoleCtrlHandler(None, True)  # this helper ignores the event itself
sent = k32.GenerateConsoleCtrlEvent(0, 0) if ok else 0
with open(sys.argv[2], "w") as f:
    f.write(f"attach={bool(ok)} sent={bool(sent)}\n")
