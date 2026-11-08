"""Terminal-only company selector; does not depend on an external TUI package.

The curses interface is used only for interactive TTY sessions. A numbered
fallback is available with --simple and on terminals without curses support.
Company selection never modifies the registry itself: the caller commits it.
"""

from __future__ import annotations

import os
import sys
from typing import Sequence

import typer

from .i18n import tr

# Alias and user-visible company name.
CompanyChoice = tuple[str, str]


def _default_index(choices: Sequence[CompanyChoice], default: str | None) -> int:
    return next((i for i, (alias, _) in enumerate(choices) if alias == default), 0)


def _simple_select(choices: Sequence[CompanyChoice], default: str | None) -> str | None:
    """Fallback for dumb terminals, screen readers, and scripted CLI tests."""
    current = _default_index(choices, default)
    typer.echo(tr("Choose a default company (0 to cancel):"))
    for i, (alias, name) in enumerate(choices, start=1):
        marker = "*" if alias == default else " "
        typer.echo(f" {marker} {i}. {alias} — {name}")
    while True:
        response = typer.prompt(
            tr("Company number"), default=str(current + 1)
        ).strip().lower()
        if response in {"0", "q", "c", "cancel"}:
            return None
        if response.isascii() and response.isdecimal():
            index = int(response) - 1
            if 0 <= index < len(choices):
                return choices[index][0]
        typer.echo(tr("Invalid selection. Enter a number from the list."), err=True)


def _curses_select(choices: Sequence[CompanyChoice], default: str | None) -> str | None:
    """Use stdlib curses for Up/Down/Enter. Caller checks TTY and handles errors."""
    import curses

    def draw_and_read(screen):
        index = _default_index(choices, default)
        curses.curs_set(0)
        screen.keypad(True)
        if hasattr(curses, "set_escdelay"):
            curses.set_escdelay(100)  # make Escape responsive in remote terminals
        while True:
            screen.erase()
            height, width = screen.getmaxyx()
            if height < 4 or width < 18:
                raise curses.error("Terminal too small for selection menu")
            lines = [
                tr("Choose default company (↑/↓, Enter; Esc to cancel)"),
                tr("* indicates the saved default company"),
            ]
            for line_index, text in enumerate(lines):
                screen.addnstr(line_index, 0, text, width - 1)
            visible = height - 3
            offset = max(0, min(index - visible + 1, len(choices) - visible))
            for displayed, (alias, name) in enumerate(choices[offset:offset + visible]):
                actual = offset + displayed
                marker = "*" if alias == default else " "
                # Do not render untrusted escape/control codes from company names.
                safe_label = "".join(ch if ch.isprintable() else "?" for ch in f"{alias} — {name}")
                line = f"{'>' if actual == index else ' '} {marker} {safe_label}"
                attr = curses.A_REVERSE if actual == index else curses.A_NORMAL
                screen.addnstr(2 + displayed, 0, line, width - 1, attr)
            screen.addnstr(height - 1, 0, tr("Press Enter to select; q to cancel"), width - 1)
            screen.refresh()
            key = screen.getch()
            if key in (curses.KEY_UP, ord("k")):
                index = (index - 1) % len(choices)
            elif key in (curses.KEY_DOWN, ord("j")):
                index = (index + 1) % len(choices)
            elif key in (10, 13, curses.KEY_ENTER):
                return choices[index][0]
            elif key == 27:
                # In keypad mode, xterm normally sends ESC O A/B, recognized by
                # curses as KEY_UP/DOWN. Other terminals still send ESC [ A/B;
                # parse those variants instead of treating them as cancellation.
                screen.timeout(150)
                try:
                    prefix = screen.getch()
                    direction = screen.getch() if prefix in (ord("["), ord("O")) else -1
                finally:
                    screen.timeout(-1)
                if direction == ord("A"):
                    index = (index - 1) % len(choices)
                elif direction == ord("B"):
                    index = (index + 1) % len(choices)
                else:
                    return None
            elif key == ord("q"):
                return None

    return curses.wrapper(draw_and_read)


def select_company(
    choices: Sequence[CompanyChoice], default: str | None, *, simple: bool = False
) -> str | None:
    """Select alias without changing disk state; callers persist on confirmation."""
    if not choices:
        return None
    if len(choices) == 1:
        return choices[0][0]
    if (
        not simple
        and sys.stdin.isatty()
        and sys.stdout.isatty()
        and os.environ.get("TERM", "dumb").lower() not in {"", "dumb"}
    ):
        try:
            import curses
        except ImportError:
            pass  # curses is optional in minimal Python installations.
        else:
            try:
                return _curses_select(choices, default)
            except (curses.error, OSError):
                pass  # Invalid terminal, missing terminfo or unsupported screen.
    return _simple_select(choices, default)
