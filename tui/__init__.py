"""Agenda TUI: a standalone Textual interface over the canonical Agenda CLI.

Optional dependency: textual. The Hermes plugin and every other agenda command run without it.
All reads and writes go through the CLI's structured JSON interface; nothing here touches the
task storage files directly.
"""
