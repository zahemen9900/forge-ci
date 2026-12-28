"""Terminal look: banner, questions and progress. Falls back to plain text."""

import contextlib
import os
import shutil
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from types import TracebackType

from .ssh import Failure

with contextlib.suppress(ImportError):
    # Gives input() working arrow keys.
    import readline  # noqa: F401

# From cooling metal at the top to the hottest row at the bottom.
HEAT = (160, 196, 202, 208, 214)
ACCENT, GOOD, BAD, DIM, SPARK = 214, 114, 203, 245, 229
ANVIL = (
    "  ██████████████",
    "██████████████  ",
    "    ████████    ",
    "      ████      ",
    "    ████████    ",
)
LETTERS = {
    "F": ("████", "█   ", "███ ", "█   ", "█   "),
    "O": ("████", "█  █", "█  █", "█  █", "████"),
    "R": ("███ ", "█  █", "███ ", "█ █ ", "█  █"),
    "G": ("████", "█   ", "█ ██", "█  █", "████"),
    "E": ("████", "█   ", "███ ", "█   ", "████"),
}


def live() -> bool:
    """Someone is watching, so lines may be redrawn."""
    return sys.stdout.isatty() and os.environ.get("TERM") != "dumb"


def paint(text: str, color: int, bold: bool = False) -> str:
    if not live() or "NO_COLOR" in os.environ:
        return text
    return f"\033[{'1;' if bold else ''}38;5;{color}m{text}\033[0m"


def fits(text: str) -> bool:
    try:
        text.encode(sys.stdout.encoding or "ascii")
    except UnicodeEncodeError:
        return False
    return True


def glyph(symbol: str, plain: str) -> str:
    return symbol if fits(symbol) else plain


def banner() -> None:
    rows = [
        anvil + "    " + "  ".join("".join(c * 2 for c in LETTERS[x][n]) for x in "FORGE")
        for n, anvil in enumerate(ANVIL)
    ]
    print()
    if fits("▄·") and shutil.get_terminal_size().columns > len(rows[0]) + 4:
        print("  " + paint("    ·   *  · ", SPARK))
        for row, heat in zip(rows, HEAT, strict=True):
            # Half blocks leave a dark line between rows, like an old screen.
            print("  " + paint(row.replace("█", "▄").rstrip(), heat))
    else:
        print("  " + paint("FORGE CI", ACCENT, bold=True))
    print("\n  " + paint("Your GitHub Actions, on a VPS you already pay for.", DIM))


def title(text: str) -> None:
    print("\n" + paint(f"  {glyph('▌', '>')} {text}", ACCENT, bold=True))


def note(text: str) -> None:
    for line in text.splitlines():
        print("  " + paint(line, DIM))


def good(text: str) -> None:
    print("  " + paint(glyph("✓", "ok"), GOOD) + " " + text)


def bad(text: str) -> None:
    print("  " + paint(glyph("✗", "!!"), BAD) + " " + text.replace("\n", "\n    "))


def ask[T](question: str, parse: Callable[[str], T], default: str = "") -> T:
    """Repeat until the answer is usable."""
    while True:
        # No colour in a prompt: line editing would miscount its width.
        hint = f" [{default}]" if default else ""
        answer = input(f"  {question}{hint} {glyph('›', '>')} ").strip() or default
        if not answer:
            continue
        try:
            return parse(answer)
        except Failure as exc:
            bad(str(exc))


def yes(question: str, default: bool = True) -> bool:
    while True:
        hint = "[Y/n]" if default else "[y/N]"
        answer = input(f"  {question} {hint} {glyph('›', '>')} ").strip().lower()
        if not answer:
            return default
        if answer in ("y", "yes", "n", "no"):
            return answer[0] == "y"
        bad("Answer y or n.")


def choose(question: str, options: list[str]) -> int:
    def parse(answer: str) -> int:
        if not answer.isdecimal() or not 1 <= int(answer) <= len(options):
            raise Failure(f"Type a number from 1 to {len(options)}.")
        return int(answer) - 1

    for number, option in enumerate(options, 1):
        print(f"  {paint(f'{number:>2}', ACCENT)}  {option}")
    return ask(question, parse, "1")


class Progress:
    """Show the installer's sections instead of its full output."""

    def __init__(self) -> None:
        self.recent: deque[str] = deque(maxlen=15)
        self.seen: set[str] = set()
        self.section = ""
        self.started = time.monotonic()
        self.lock = threading.Lock()
        self.over = threading.Event()
        self.thread = threading.Thread(target=self.spin, daemon=True)

    def __enter__(self) -> "Progress":
        self.thread.start()
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        exc: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self.over.set()
        self.thread.join()
        with self.lock:
            self.finish(kind is None)
        if kind is not None and kind is not KeyboardInterrupt:
            note("\n".join(self.recent))

    def clock(self) -> str:
        passed = int(time.monotonic() - self.started)
        return f"{passed // 60}:{passed % 60:02}"

    def spin(self) -> None:
        frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏" if fits("⠋") else "|/-\\"
        n = 0
        while not self.over.wait(0.1):
            n += 1
            with self.lock:
                if self.section:
                    self.draw(paint(frames[n % len(frames)], ACCENT))

    def draw(self, mark: str) -> None:
        # Cut the text so a narrow terminal never wraps a redrawn line.
        room = max(10, shutil.get_terminal_size().columns - 14)
        print(f"\r\033[K  {mark} {self.section[:room]}  {paint(self.clock(), DIM)}", end="")
        sys.stdout.flush()

    def finish(self, success: bool) -> None:
        if self.section:
            self.draw(paint(glyph("✓", "ok"), GOOD) if success else paint(glyph("✗", "!!"), BAD))
            print()
        self.section = ""

    def line(self, text: str) -> None:
        text = text.rsplit("\r", 1)[-1]
        with self.lock:
            if not text.startswith("==> "):
                if text.strip():
                    self.recent.append(text)
                return
            section = text.removeprefix("==> ")
            # After a lost connection the installer repeats its last lines.
            if section in self.seen:
                return
            self.seen.add(section)
            self.finish(True)
            self.section, self.started = section, time.monotonic()
