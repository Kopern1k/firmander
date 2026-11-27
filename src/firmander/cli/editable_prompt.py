"""Terminal text entry with an editable initial value.

Click/Typer's ``default=...`` is a suggestion shown in brackets, not an
editable input buffer.  In an interactive terminal use GNU readline so
left/right arrows, Home/End and deletion can change the *existing* value.
For redirected input and Click's CliRunner, keep Typer's existing semantics.
"""

from __future__ import annotations

import sys

import typer


def editable_prompt(label: str, default: str | None = None) -> str:
    """Ask for text, preloading ``default`` into the interactive input line.

    This helper is only appropriate for free-form text/number/date fields,
    not single-character menu selections.  Terminal interruptions propagate
    to the CLI's central Ctrl+C/Ctrl+D handler.
    """
    # Typer/Click's prompt reads terminal input itself. On some supported
    # backends that means the escape sequence for Left (ESC [ D) is echoed
    # literally instead of moving the cursor. Use the terminal's normal
    # readline-backed input() *even when no default is provided*.
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return typer.prompt(label, default=default) if default is not None else typer.prompt(label)
    if default is not None:
        default = str(default)
    try:
        import readline
    except ImportError:  # pragma: no cover - platforms without readline
        return typer.prompt(label, default=default) if default is not None else typer.prompt(label)

    def insert_default() -> None:
        if default is not None:
            # Readline redraws the prompt and prefilled buffer automatically.
            # Calling redisplay() here prints the label a second time.
            readline.insert_text(default)

    # Never leak a startup hook into another question (especially menu items).
    readline.set_startup_hook(insert_default if default is not None else None)
    try:
        return input(f"{label}: ")
    finally:
        readline.set_startup_hook(None)
