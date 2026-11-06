#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Arrow-key menus for FallbackImager CLI and fallbackup.py. Stdlib only."""

from __future__ import annotations

import os
import select
import sys
import termios
import tty
from pathlib import Path


def _term_width() -> int:
	try:
		return os.get_terminal_size().columns
	except OSError:
		return 80


def _stdin_pending(fd: int, timeout: float = 0.05) -> bool:
	return bool(select.select([fd], [], [], timeout)[0])


def _read_key(fd: int) -> str:
	ch = os.read(fd, 1)
	if not ch:
		return "esc"
	if ch == b"\x03":
		raise KeyboardInterrupt
	if ch in (b"\r", b"\n"):
		return "enter"
	if ch == b" ":
		return "space"
	if ch != b"\x1b":
		return ch.decode("utf-8", "replace")
	if not _stdin_pending(fd):
		return "esc"
	n1 = os.read(fd, 1)
	if n1 == b"[":
		n2 = os.read(fd, 1)
		if n2 in b"ABCD":
			return {b"A": "up", b"B": "down", b"C": "right", b"D": "left"}[n2]
		while n2 and (n2.isdigit() or n2 in (b";", b"?")):
			if not _stdin_pending(fd, 0.01):
				break
			n2 = os.read(fd, 1)
		return "esc"
	if n1 == b"O":
		n2 = os.read(fd, 1)
		if n2 in b"AB":
			return "up" if n2 == b"A" else "down"
	return "esc"


def _clip(text: str, width: int) -> str:
	text = (text or "").replace("\n", " ").replace("\r", "")
	if width < 8 or len(text) <= width:
		return text
	return text[: max(0, width - 3)] + "..."


def _menu_lines(labels: list[str], cursor: int, checked: list[bool] | None) -> list[str]:
	width = _term_width()
	lines = []
	for i, label in enumerate(labels):
		mark = ">" if i == cursor else " "
		if checked is None:
			body = "%s %s" % (mark, label)
		else:
			box = "[x]" if checked[i] else "[ ]"
			body = "%s %s %s" % (mark, box, label)
		lines.append(_clip(body, width))
	return lines


def _draw_menu(lines: list[str], first: bool) -> None:
	if not first:
		sys.stdout.write("\x1b[%dA" % len(lines))
	for line in lines:
		sys.stdout.write("\r\x1b[2K%s\n" % line)
	sys.stdout.flush()


def _pick_prompt(labels: list[str], *, cursor: int = 0, checked: list[bool] | None = None) -> int | list[int]:
	for i, label in enumerate(labels):
		if checked is None:
			mark = "*" if i == cursor else " "
			print("  %s %d) %s" % (mark, i + 1, label))
		else:
			box = "[x]" if checked[i] else "[ ]"
			print("  %s %d) %s" % (box, i + 1, label))
	while True:
		if checked is None:
			raw = input("Number (Enter keeps %d): " % (cursor + 1)).strip()
			if not raw:
				return cursor
			try:
				idx = int(raw) - 1
			except ValueError:
				idx = next((i for i, label in enumerate(labels) if label == raw or label.startswith(raw + " ")), -1)
			if 0 <= idx < len(labels):
				return idx
			print("Invalid selection")
			continue
		raw = input("Numbers to toggle (comma), Enter to continue: ").strip()
		if not raw:
			chosen = [i for i, on in enumerate(checked) if on]
			if chosen:
				return chosen
			print("Select at least one")
			continue
		for part in raw.split(","):
			part = part.strip()
			try:
				idx = int(part) - 1
			except ValueError:
				idx = next((i for i, label in enumerate(labels) if label == part or Path(label.split()[0]).name == part), -1)
			if 0 <= idx < len(labels):
				checked[idx] = not checked[idx]
		print("Selected: %s" % " ".join(labels[i].split()[0] for i, on in enumerate(checked) if on))


def pick(
	labels: list[str],
	*,
	title: str | None = None,
	cursor: int = 0,
	checked: list[bool] | None = None,
	on_cursor=None,
) -> int | list[int]:
	"""Arrow-key menu. Single-select returns an index; multi-select returns checked indices.

	Up/Down move. Enter confirms. Space toggles in multi-select. Esc raises KeyboardInterrupt.
	"""
	if not labels:
		raise RuntimeError("empty menu")
	if title:
		print(title)
	cursor = max(0, min(cursor, len(labels) - 1))
	if checked is not None:
		checked = list(checked)
		if len(checked) != len(labels):
			raise RuntimeError("checked length")
	if not (sys.stdin.isatty() and sys.stdout.isatty()):
		result = _pick_prompt(labels, cursor=cursor, checked=checked)
		if on_cursor and checked is None:
			on_cursor(result)
		return result
	fd = sys.stdin.fileno()
	old = termios.tcgetattr(fd)
	sys.stdout.write("\x1b[?25l")
	sys.stdout.flush()
	try:
		tty.setcbreak(fd)
		first = True
		if on_cursor:
			on_cursor(cursor)
		while True:
			_draw_menu(_menu_lines(labels, cursor, checked), first)
			first = False
			key = _read_key(fd)
			if key == "up":
				cursor = (cursor - 1) % len(labels)
				if on_cursor:
					on_cursor(cursor)
			elif key == "down":
				cursor = (cursor + 1) % len(labels)
				if on_cursor:
					on_cursor(cursor)
			elif key == "space" and checked is not None:
				checked[cursor] = not checked[cursor]
			elif key == "enter":
				if checked is None:
					return cursor
				chosen = [i for i, on in enumerate(checked) if on]
				if chosen:
					return chosen
			elif key == "esc":
				raise KeyboardInterrupt
	finally:
		termios.tcsetattr(fd, termios.TCSADRAIN, old)
		sys.stdout.write("\x1b[?25h")
		sys.stdout.flush()


def pick_yes_no(title: str, default: bool = True) -> bool:
	"""Yes/No menu. Returns True for yes."""
	idx = pick(("Yes", "No"), title=title, cursor=0 if default else 1)
	return idx == 0
