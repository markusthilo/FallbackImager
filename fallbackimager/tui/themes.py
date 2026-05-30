#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from textual.app import App
from textual.theme import BUILTIN_THEMES

DEFAULT_THEME = "textual-dark"

# Legacy / config names mapped to Textual 8 built-in theme ids
THEME_ALIASES = {
	"textual-ansi": "ansi-dark",
}


def resolve_theme(name: str) -> str | None:
	"""Return a built-in theme id, or None if unknown."""
	if not name:
		return None
	resolved = THEME_ALIASES.get(name, name)
	return resolved if resolved in BUILTIN_THEMES else None


def setup_themes(app: App, configured: list[str], current: str) -> tuple[list[str], str]:
	"""Register themes on the app; return (available ids, active theme id)."""
	available: list[str] = []
	for name in configured:
		resolved = resolve_theme(name)
		if resolved and resolved not in available:
			app.register_theme(BUILTIN_THEMES[resolved])
			available.append(resolved)
	if not available:
		app.register_theme(BUILTIN_THEMES[DEFAULT_THEME])
		available = [DEFAULT_THEME]
	active = resolve_theme(current) or available[0]
	if active not in available:
		active = available[0]
	return available, active
