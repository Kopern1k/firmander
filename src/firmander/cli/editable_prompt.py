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
    if default is None:
        return typer.prompt(label)
    default = str(default)
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return typer.prompt(label, default=default)
    try:
        import readline
    except ImportError:  # pragma: no cover - platforms without readline
        return typer.prompt(label, default=default)

    def insert_default() -> None:
        readline.insert_text(default)
        readline.redisplay()

    # Do not leave readline hooks active for subsequent prompts. In particular
    # menu choices must never inherit the previous editable input value.
    readline.set_startup_hook(insert_default)
    try:
        return input(f"{label}: ")
    finally:
        readline.set_startup_hook(None)
