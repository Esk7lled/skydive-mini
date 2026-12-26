"""Benchmark: cold-start time of the Skydive-mini exe.

Launches the exe detached, polls for the main window to appear, and reports
the wall-clock time from process start to first visible window. Run several
times and average. Usage:

    python bench_startup.py [path-to-exe] [runs]
"""
import ctypes
import subprocess
import sys
import time
from pathlib import Path

user32 = ctypes.windll.user32


def find_window(title_substr: str):
    """Return the HWND of the first visible top-level window whose title
    contains title_substr, else None."""
    found = [None]

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_ssize_t)
    def cb(hwnd, lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        if title_substr.lower() in buf.value.lower():
            found[0] = hwnd
            return False  # stop enumeration
        return True

    user32.EnumWindows(cb, 0)
    return found[0]


def measure_cold_start(exe_path: str, timeout: float = 60.0) -> float:
    """Return seconds from process launch to first visible window."""
    t0 = time.perf_counter()
    # launch detached so it survives; use the exe directly
    subprocess.Popen([exe_path], cwd=str(Path(exe_path).parent))
    deadline = t0 + timeout
    while time.perf_counter() < deadline:
        if find_window("Skydive-mini") is not None:
            return time.perf_counter() - t0
        time.sleep(0.02)
    return float("inf")


def main() -> None:
    exe = sys.argv[1] if len(sys.argv) > 1 else "../dist/skydive-mini.exe"
    runs = int(sys.argv[2]) if len(sys.argv) > 2 else 3
    exe = str(Path(exe).resolve())
    print(f"benchmarking cold start of: {exe}")
    times = []
    for i in range(runs):
        # ensure no stale instance is running
        subprocess.run(["taskkill", "/F", "/IM", Path(exe).name],
                       capture_output=True)
        time.sleep(1.0)
        dt = measure_cold_start(exe)
        times.append(dt)
        print(f"  run {i + 1}: {dt:.2f}s to first window")
        # give the app a moment to fully init, then kill for next run
        time.sleep(2.0)
        subprocess.run(["taskkill", "/F", "/IM", Path(exe).name],
                       capture_output=True)
        time.sleep(1.0)
    finite = [t for t in times if t != float("inf")]
    if finite:
        print(f"  average: {sum(finite) / len(finite):.2f}s  "
              f"min: {min(finite):.2f}s  max: {max(finite):.2f}s")
    else:
        print("  all runs timed out")


if __name__ == "__main__":
    main()