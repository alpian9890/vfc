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
                    line = (f"{frame_char} {row['method']} {row['path']} {row['elapsed_s']:.1f}s... "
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
            line = (f"{row['method']} {row['path']} {result} {row['elapsed_s']:.2f}s "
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


def format_progress_bar(elapsed, total, *, width=24, indent="      "):
    total = max(1, int(total))
    elapsed = max(0, min(int(elapsed), total))
    remaining = max(0, total - elapsed)
    filled = min(width, max(0, round(elapsed / total * width)))
    bar = "\u2588" * filled + "\u2591" * (width - filled)
    percent = min(100, max(0, int(round(elapsed / total * 100))))
    if remaining >= 60:
        minutes, seconds = divmod(remaining, 60)
        tail = f"{minutes:02d}:{seconds:02d}"
    else:
        tail = f"{remaining:3d}s"
    return f"{indent}{bar} {percent:3d}%  {tail}"


class TaskCountdown:
    """One-second task timer rendered as a progress bar; no network involved."""

    def __init__(self, seconds, *, indent="      ", stream=None, enabled=True):
        self.total = max(0, int(seconds))
        self.indent = indent
        self.stream = stream if stream is not None else sys.stdout
        self.enabled = enabled
        try:
            self.tty = self.stream.isatty()
        except (OSError, ValueError, AttributeError):
            self.tty = False
        self._next_step = 0

    def _write(self, text):
        try:
            self.stream.write(text)
            self.stream.flush()
        except (OSError, ValueError):
            self.enabled = False

    def __enter__(self):
        if self.enabled and not self.tty:
            self._next_step = 25
        return self

    def wait(self, sleep):
        if not self.enabled or self.total <= 0:
            return
        for elapsed in range(1, self.total + 1):
            sleep(1)
            if self.tty:
                self._write("\r\033[2K" + format_progress_bar(elapsed, self.total, indent=self.indent))
            else:
                percent = int(round(elapsed / self.total * 100))
                if percent >= self._next_step:
                    self._write(f"{self.indent}{percent}%\n")
                    self._next_step += 25
        if self.tty:
            self._write("\r\033[2K")

    def __exit__(self, exc_type, exc, tb):
        if exc_type is KeyboardInterrupt and self.tty:
            self._write("\n")
        return False


def format_summary(summary):
    lines = ["=== Ringkasan ===",
             f"  berhasil : {summary.get('ok', 0)}",
             f"  gagal    : {summary.get('failed', 0)}",
             f"  total    : {summary.get('total', 0)}"]
    earned = summary.get("earned")
    if earned is not None:
        lines.append(f"  earned   : +{earned:.1f} tokens (Aviso)")
    before, after = summary.get("balance_before"), summary.get("balance_after")
    if before is not None and after is not None:
        try:
            delta = float(after) - float(before)
            lines.append(f"  saldo    : {before} -> {after} ({delta:+.1f})")
        except (TypeError, ValueError):
            lines.append(f"  saldo    : {before} -> {after}")
    elif before is not None:
        lines.append(f"  saldo    : {before}")
    if summary.get("duration_s") is not None:
        seconds = int(summary["duration_s"])
        lines.append(f"  durasi   : {seconds // 60}m {seconds % 60}s")
    if summary.get("requests") is not None:
        lines.append(f"  data     : {summary['requests']} request | "
                     f"IN ~{format_bytes(summary.get('bytes_in', 0))} OUT ~{format_bytes(summary.get('bytes_out', 0))}")
    return "\n".join(lines)
