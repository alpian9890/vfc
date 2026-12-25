"""HTTP progress on stderr; the network stays on the main thread."""

import os
import math
import shutil
import sys
import threading
import time
import unicodedata


ANSI_CLEAR_LINE = "\r\033[2K"
ANSI_RESET = "\033[0m"
SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")


def is_terminal(stream):
    try:
        return bool(stream.isatty()) and os.environ.get("TERM", "").lower() != "dumb"
    except (OSError, ValueError, AttributeError):
        return False


def supports_color(stream):
    return is_terminal(stream) and "NO_COLOR" not in os.environ


def quality_color(elapsed, *, attempt=1, bright=False):
    # Same latency tiers as seofast: <2s green, 2–5s yellow, >=5s/retry red.
    color = 31 if attempt > 1 or elapsed >= 5 else 33 if elapsed >= 2 else 32
    return f"\033[{color + (60 if bright else 0)}m"


def terminal_columns(stream):
    try:
        return max(1, os.get_terminal_size(stream.fileno()).columns)
    except (OSError, ValueError, AttributeError):
        return max(1, shutil.get_terminal_size(fallback=(80, 24)).columns)


def fit_line(text, columns):
    """Reserve the last terminal cell to avoid automatic line wrapping."""
    cells, result = 0, []
    for char in text:
        if not char.isprintable():
            continue
        width = 0 if unicodedata.combining(char) else 2 if unicodedata.east_asian_width(char) in {"W", "F"} else 1
        if cells + width > max(0, columns - 1):
            break
        result.append(char)
        cells += width
    return "".join(result)


def format_bytes(value: int) -> str:
    if value < 1024:
        return f"{value} B"
    if value < 1048576:
        return f"{value / 1024:.1f} KiB"
    return f"{value / 1048576:.2f} MiB"


def format_network_usage(data, *, stream=None, indent=""):
    incoming, outgoing = data["bytes_received"], data["bytes_sent"]
    elapsed = f"{data['elapsed_s']:.1f}s"
    if stream is not None and supports_color(stream):
        elapsed = quality_color(data["elapsed_s"] / max(1, data["attempts"]), bright=True) + elapsed + ANSI_RESET
    return (f"{indent}[net] {data['attempts']} req | IN ~{format_bytes(incoming)} "
            f"OUT ~{format_bytes(outgoing)} | total ~{format_bytes(incoming + outgoing)} ({elapsed})")


class HttpProgress:
    def __init__(self, usage, *, enabled=True, animate=True, stream=None, interval=0.1):
        self.usage = usage
        self.stream = stream if stream is not None else sys.stderr
        self.enabled = enabled
        self.animate = enabled and animate and is_terminal(self.stream)
        self.color = supports_color(self.stream)
        self.interval = interval
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        self._frame = 0
        self._line_visible = False
        self._closed = False

    def _write(self, text):
        try:
            self.stream.write(text)
            self.stream.flush()
        except (OSError, ValueError):
            self._stop.set()

    def _clear(self):
        if self._line_visible:
            self._write(ANSI_CLEAR_LINE)
            self._line_visible = False

    def _paint(self):
        row = self.usage.live()
        if row is None:
            self._clear()
            return
        frame = SPINNER_FRAMES[self._frame % len(SPINNER_FRAMES)]
        suffix = f" ... {row['elapsed_s']:.1f}s"
        if row['phase'] == 'retry_wait':
            suffix += " (retry wait)"
        elif row['attempt'] > 1:
            suffix += f" (retry {row['attempt'] - 1})"
        columns = terminal_columns(self.stream)
        # Shorten the path first so the elapsed timer remains visible.
        label = fit_line(f"{row['method']} {row['path']}", max(1, columns - len(suffix) - 2))
        line = fit_line(f"{frame} {label}{suffix}", columns)
        if self.color:
            attempt = max(2, row['attempt']) if row['phase'] == 'retry_wait' else row['attempt']
            line = quality_color(row['elapsed_s'], attempt=attempt, bright=(self._frame // 3) % 2 == 1) + line + ANSI_RESET
        self._write(ANSI_CLEAR_LINE + line)
        self._line_visible = True
        self._frame += 1

    def _loop(self):
        while not self._stop.wait(self.interval):
            with self._lock:
                if self._stop.is_set():
                    return
                self._paint()

    def event(self, kind, metric):
        if not self.animate or self._closed:
            return
        with self._lock:
            if kind == "finish":
                self._clear()
            else:
                self._paint()
            if self._thread is None:
                self._thread = threading.Thread(target=self._loop, daemon=True, name="vie-http-progress")
                self._thread.start()

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1)
        data = self.usage.snapshot()
        with self._lock:
            self._clear()
            if self.enabled and data["attempts"]:
                self._write(format_network_usage(data, stream=self.stream) + "\n")


def format_progress_bar(elapsed, total, *, width=24, indent="      "):
    total = max(0.001, float(total))
    elapsed = max(0, min(float(elapsed), total))
    remaining = math.ceil(total - elapsed)
    ratio = elapsed / total
    units = min(width * 8, int(ratio * width * 8))
    filled, fraction = divmod(units, 8)
    partial = " ▏▎▍▌▋▊▉"[fraction] if fraction else ""
    bar = "█" * filled + partial + "░" * (width - filled - bool(partial))
    percent = 100 if elapsed >= total else min(99, int(ratio * 100))
    if remaining >= 60:
        minutes, seconds = divmod(remaining, 60)
        tail = f"{minutes:02d}:{seconds:02d}"
    else:
        tail = f"{remaining:3d}s"
    return f"{indent}{bar} {percent:3d}%  {tail}"


class TaskCountdown:
    """Monotonic task deadline with optional 40 FPS terminal rendering."""

    def __init__(self, seconds, *, indent="      ", stream=None, enabled=True, clock=time.monotonic, interval=0.025):
        self.total = max(0, float(seconds))
        self.indent = indent
        self.stream = stream if stream is not None else sys.stdout
        self.enabled = enabled
        self.tty = is_terminal(self.stream)
        self.clock, self.interval = clock, max(0.01, interval)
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

    def _render(self, elapsed):
        if not self.enabled:
            return
        if self.tty:
            columns = terminal_columns(self.stream)
            width = max(1, min(24, columns - len(self.indent) - 14))
            self._write(ANSI_CLEAR_LINE + fit_line(format_progress_bar(elapsed, self.total, width=width, indent=self.indent), columns))
        else:
            percent = 100 if elapsed >= self.total else min(99, int(elapsed / self.total * 100))
            if percent >= self._next_step:
                self._write(f"{self.indent}{percent}%\n")
                self._next_step = (percent // 25 + 1) * 25

    def wait(self, sleep):
        if self.total <= 0:
            return
        started = self.clock()
        stop = started + self.total
        self._render(0)
        while True:
            remaining = stop - self.clock()
            if remaining <= 0:
                break
            sleep(min(self.interval if self.enabled and self.tty else 1.0, remaining))
            self._render(min(self.total, max(0, self.clock() - started)))
        self._render(self.total)

    def __exit__(self, exc_type, exc, tb):
        if self.enabled and self.tty:
            self._write(ANSI_CLEAR_LINE)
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
