"""HTTP progress on stderr; the network stays on the main thread."""

import os
import sys
import threading


def format_bytes(value: int) -> str:
    if value < 1024:
        return f"{value} B"
    if value < 1048576:
        return f"{value / 1024:.1f} KiB"
    return f"{value / 1048576:.2f} MiB"


class HttpProgress:
    def __init__(self, usage, *, enabled=True, animate=True, stream=None, interval=0.1):
        self.usage = usage
        self.stream = stream if stream is not None else sys.stderr
        self.enabled = enabled
        try:
            terminal = self.stream.isatty()
        except (OSError, ValueError, AttributeError):
            terminal = False
        self.animate = enabled and animate and terminal and os.environ.get("TERM") != "dumb"
        self.interval = interval
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()

    def _write(self, text):
        try:
            self.stream.write(text)
            self.stream.flush()
        except (OSError, ValueError):
            self._stop.set()

    def _loop(self):
        frame = 0
        while not self._stop.wait(self.interval):
            with self._lock:
                row = self.usage.live()
                if row is not None:
                    frame_char = "|/-\\"[frame % 4]
                    line = (f"{frame_char} GET {row['path']} {row['elapsed_s']:.1f}s... "
                            f"IN ~{format_bytes(row['bytes_received'])} OUT ~{format_bytes(row['bytes_sent'])} "
                            f"[{row['phase']}]")
                    self._write("\r\033[2K" + line)
                    frame += 1

    def event(self, kind, metric):
        if not self.enabled:
            return
        if self.animate and self._thread is None:
            self._thread = threading.Thread(target=self._loop, daemon=True, name="vie-http-progress")
            self._thread.start()
        if kind == "finish":
            row = metric.public()
            result = str(row["status"] or "-") + (" " + row["error"] if row["error"] else "")
            family = row["ip_family"] + ("/proxy" if row["proxy"] else "")
            connection = "reuse" if row["connection_reused"] else "new"
            line = (f"GET {row['path']} {result} {row['elapsed_s']:.2f}s "
                    f"IN ~{format_bytes(row['bytes_received'])} OUT ~{format_bytes(row['bytes_sent'])} "
                    f"[{family}, {connection}, attempt {row['attempt']}]")
            with self._lock:
                self._write(("\r\033[2K" if self.animate else "") + line + "\n")

    def close(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1)
        data = self.usage.snapshot()
        if self.enabled and data["attempts"]:
            with self._lock:
                self._write(("\r\033[2K" if self.animate else "") +
                            f"HTTP: {data['logical_requests']} request, {data['attempts']} attempt | "
                            f"IN ~{format_bytes(data['bytes_received'])} OUT ~{format_bytes(data['bytes_sent'])} | "
                            f"{data['elapsed_s']:.2f}s (estimasi HTTP, tanpa overhead TLS/TCP/IP)\n")
