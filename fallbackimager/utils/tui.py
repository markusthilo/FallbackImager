#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Linux TUI for FallbackImager. Stdlib curses. Uses blckd, mkewf, chckewf."""

from __future__ import annotations

import atexit
import locale
import os
import signal
import sys
import time
from getpass import getuser
from pathlib import Path

try:
	import curses
except ImportError:  # Debian: apt install python3-curses
	curses = None

from . import CoreUtils, DetectBlockDevs, Mount
from .config import Config, Settings, case_from_target_dir, format_target_path
from .ewf import EWFImager, EWFInspector
from .interfaces import BlckD, stop_all_blckd
from .tools import find_tool

MIN_W, MIN_H = 80, 18
MIN_DISK_H = 3
NEXT_LABEL = "USE NEXT BLOCK DEVICE PLUGGED IN"
SCROLL_UP_LABEL = "Scroll up"
SCROLL_DOWN_LABEL = "Scroll down"
SCROLL_INNER = max(len(SCROLL_UP_LABEL), len(SCROLL_DOWN_LABEL))
SCROLL_KEYS = ("scroll_up", "scroll_down")

# libdeflate -c levels (mkewf 0..12). First token is the numeric -c value.
COMP_CHOICES = (
	"0 (none)",
	"1 (fastest)",
	"2 (fast)",
	"3 (fast)",
	"4 (fast)",
	"5 (fast)",
	"6 (default)",
	"7 (high)",
	"8 (high)",
	"9 (high)",
	"10 (ultra)",
	"11 (ultra)",
	"12 (slowest)",
)
JOBS_CHOICES = ("auto", "1", "2", "3", "4", "6", "8", "12", "16")
SEG_CHOICES = ("/40", "/20", "/10", "1GiB", "2GiB", "4GiB")
RETRY_CHOICES = ("0", "1", "2", "4", "8")
MEDIA_CHOICES = ("fixed", "removable", "optical", "memory")
SPC_CHOICES = ("0", "16", "32", "64", "128", "256", "512", "1024", "2048", "4096", "8192", "16384", "32768")
BPS_CHOICES = ("0", "512", "1024", "2048", "4096")

FOCUS_ORDER = (
	"disks", "refresh", "scroll_up", "scroll_down",
	"source", "target",
	"case", "evidence", "examiner", "desc", "notes",
	"compression", "jobs", "segment", "retries", "media", "spc", "bps",
	"acq", "acqver", "ver", "blk", "wb", "help", "quit",
)

TEXT_KEYS = ("source", "target", "case", "evidence", "examiner", "desc", "notes")
COMBO_KEYS = ("compression", "jobs", "segment", "retries", "media", "spc", "bps")

HELP_BODY = """\
FallbackImager Linux TUI writes and checks EnCase 6 EWF/E01
images with mkewf, chckewf and blckd from the same tree or
PATH. ./fallbackimager.sh with no -m/-k starts this screen.
It does not use libewf. Config is looked up in
~/.config/fallbackimager, /etc/fallbackimager, then
the source tree. Last settings are stored in
~/.config/fallbackimager/config.toml.

Disks and volumes
The first line is USE NEXT BLOCK DEVICE PLUGGED IN
and is selected by default. Make EWF with that source
closes this screen and waits for a newly attached drive,
then lists it so you can select the device or partition.
Refresh the list, then highlight a disk, volume or
partition to fill Source and media type.
The Access column shows RO or RW for each device.
If the list does not fit, [ Scroll up ] and
[ Scroll down ] page it. Click them, or focus with
arrows and Enter. The mouse wheel also scrolls.
A file path can be typed into Source. Tab completes
files and directories only when Source already has a
partial path. If Source is empty or the next-plugged
line, Tab moves to the next field. Make EWF
needs an existing file or block device (or the
next-plugged line). mkewf stores physical for disks,
partitions and optical drives, logical only for files.

Target
Starts as the current working directory. Tab completes
directory names when Target has a partial path; Tab on
the default directory moves to the next field. Enter on
an existing directory uses it as the parent: the folder
name is the case number, and
the image path is built from [definitions] target_path:
  %C = case    %E = evidence    %D = description
Slashes in target_path create extra directories under the
parent. Enter on a file (new or existing) uses that path
as the image target (without .E01). Make EWF does the
same if Target is still a directory. Arrow keys, Tab and
Shift+Tab move between fields and buttons. [definitions]
is not changed by the application.

Required for acquisition: case number, evidence number,
examiner name, description. Notes are optional. If Case
is empty, the target directory name is used. Examiner
defaults to the login name in uppercase.

Options
Arrow keys, Tab and Shift+Tab move between fields and
buttons. Left and Right move the cursor in a text field.
On Compression, Jobs, Segment, Retries, Media, Sectors at
once and Sector size, Left and Right cycle the value.
Tab jumps from field to field. In Source and Target it
completes a path only when a partial path is already
typed. After the last match, or if the field ends with a
space, Tab moves to the next field.
Type into a field when it is focused.
Dialogs use a _ and | frame, with the title on its own row.
Tab, Shift+Tab and arrow keys move inside them.
Enter also cycles Compression, Jobs, Segment, Retries,
Media, Sectors at once and Sector size.
Compression (-c): libdeflate level 0-12. Incompressible chunks
stay raw.
  0        No compression. Stores uncompressed data directly.
  1        Fastest. Maximum speed, lowest compression ratio.
  2-5      Fast. Balanced steps that scale up effort.
  6        Default. Standard trade-off of speed and file size.
  7-9      High. zlib's upper range; faster, often denser.
  10-12    Ultra / Slowest. Level 12 is near Zopfli density,
           but much faster.
Jobs (-j): worker threads. auto (0) uses max(3, CPUs/2).
Segment size (-S): a leading slash such as /40 splits the
image into that many segments. Retries (-r) on read errors.
Media type is stored in the EWF header (mkewf -m).
On the FallbackImager command line that value is
--media_type, because -m is --mkewf. mkewf stores
physical for disks and partitions, logical only
for files.
Sectors at once (-b): sectors per compressed chunk.
Sector size (-P): bytes per sector. 0 omits -P (mkewf
detects, then 512).
Write block
[definitions] start_writeblocker in config.toml selects whether
the TUI (and --mkewf) start with blckd on (true) or off (false).
The bottom switch [ Writeblocker off ] / [ Writeblocker on ]
starts or stops blckd for this session only. New disks and
partitions are set read-only while it is on. Turn it off to
handle devices as usual. Already attached devices stay as they
are. This is not a hardware write-blocker. Leaving the TUI
always stops blckd.

Blockdevs R/W
Opens a list of disks and partitions like the top of
the main screen. Access is RO or RW. Enter or double
click asks to confirm, then toggles access. Setting a
partition RW also sets its parent disk RW. If you are
not root, sudo is used. The password is asked at most
once.

Make EWF
Writes an EnCase 6 E01 image. MD5 is stored in the image.
SHA-256 is written to <target>.txt and, on success, .json.
Every mkewf run writes itself, mkewf.c and LICENSE into
<target>.progs.zip next to the E?? files.
That zip stays if the job fails.
Sudo is asked at start if start_writeblocker is true
and you are not root, so blckd can run. It is also
asked when you start Make EWF and you cannot read
the source, or when you open Blockdevs R/W. mkewf
then runs as root, and every file it wrote is
chowned to you with normal read/write access
before the TUI or Check EWF. All job files in
the target directory get that same owner and
mode.

Make and check EWF
Writes the image, then checks it with chckewf.
chckewf appends the verify log to <target>.txt and
<target>.json, or creates those files if missing.

Check EWF
Checks an existing image. Uses Target if it is an image
path. chckewf appends the verify log to <target>.txt and
<target>.json, or creates those files if missing.
Every chckewf run writes itself,
chckewf.c and LICENSE into <target>.progs.zip.
chckewf always runs as your user (never sudo).
chckewf checks structure and compression, recomputes
MD5 and SHA-256, and compares MD5 to the stored value.
SHA-256 is printed only (not stored in EnCase 6).

While a job runs, the screen shows the tool output.
[ Stop ] or Ctrl+C asks for confirmation, then aborts.
Esc asks to quit the TUI. .txt / .json reports from an
aborted acquire are not kept. After a successful acquire,
an aborted verify leaves the acquire log. <target>.progs.zip stays.

Mouse
In xterm, konsole and other graphical terminals you can click
disks, fields and buttons. The wheel scrolls the disk list.
A plain tty without a mouse still works with the keyboard.

Esc and Ctrl+C always ask to quit the TUI. A second Esc or
Ctrl+C confirms. During a job they abort the tool and leave.

Disclaimer
Stable release. Provided AS IS, without warranty of any kind.
Use at your own risk. No liability for data loss, evidence
issues, or other damages, except where United States or
European Union law does not allow that limit. You are
responsible for lawful use, validation, and chain of custody.
Software write-blocking is not a hardware write-blocker.
See DISCLAIMER and LICENSE.

See man fallbackimager, README.md, DISCLAIMER, or
fallbackimager -h.
"""


def plain(text: str) -> str:
	"""Keep printable UTF-8. Drop controls that break a tty or SSH session."""
	out = []
	for ch in text or "":
		o = ord(ch)
		if ch in "\t\r\n":
			out.append(" ")
		elif o < 32 or o == 127:
			out.append("?")
		else:
			out.append(ch)
	return "".join(out)


def line_limit(win, y: int) -> int:
	"""Last writable column + 1. Leave the bottom-right cell alone."""
	try:
		h, w = win.getmaxyx()
	except curses.error:
		return 0
	if y == h - 1:
		return max(0, w - 1)
	return w


def put(win, y: int, x: int, text: str, attr: int = 0) -> None:
	"""Write UTF-8 text with ASCII-safe fallback. Avoids ACS and the last-cell crash."""
	try:
		h, w = win.getmaxyx()
	except curses.error:
		return
	if y < 0 or y >= h or x < 0 or x >= w:
		return
	text = plain(text)
	if not text:
		return
	n = line_limit(win, y) - x
	if n <= 0:
		return
	try:
		win.addnstr(y, x, text, n, attr)
	except curses.error:
		try:
			win.addnstr(y, x, text.encode("ascii", "replace").decode("ascii"), n, attr)
		except curses.error:
			pass


def addclip(win, y: int, x: int, text: str, attr: int = 0) -> None:
	h, w = win.getmaxyx()
	if y < 0 or y >= h or x < 0:
		return
	if x >= line_limit(win, y):
		return
	put(win, y, x, text, attr)


def fill_row(win, y: int, ch: str = "_") -> None:
	"""Paint every column of row y. addnstr of a full-width string misses the right edge."""
	try:
		h, w = win.getmaxyx()
	except curses.error:
		return
	if y < 0 or y >= h or w <= 0:
		return
	code = ord(ch[:1] or "_")
	for x in range(w):
		try:
			win.addch(y, x, code)
		except curses.error:
			pass


BTN_L, BTN_R = "[ ", " ]"


def btn_inner(label: str, inner_w: int | None = None) -> str:
	return label if inner_w is None else label.ljust(inner_w)


def btn(label: str, inner_w: int | None = None) -> str:
	"""Framed button `[ text ]`. Always includes the brackets."""
	return BTN_L + btn_inner(label, inner_w) + BTN_R


def split_btn(framed: str) -> tuple[str, str, str]:
	if framed.startswith(BTN_L) and framed.endswith(BTN_R) and len(framed) >= len(BTN_L) + len(BTN_R):
		return BTN_L, framed[len(BTN_L) : -len(BTN_R)], BTN_R
	return BTN_L, framed, BTN_R


def put_btn(win, y: int, x: int, framed: str, focused: bool = False) -> int:
	"""Draw `[ text ]`. Invert only the inner text when focused, like a selected disk row."""
	left, inner, right = split_btn(framed)
	addclip(win, y, x, left)
	addclip(win, y, x + len(left), inner, mark(focused))
	addclip(win, y, x + len(left) + len(inner), right)
	return x + len(left) + len(inner) + len(right)


def pack_right(items: list[tuple[str, str]], right: int, gap: int = 1) -> list[tuple[int, str, str]]:
	"""Place buttons right-aligned so the last character is before `right`."""
	if not items:
		return []
	total = sum(len(lab) for _k, lab in items) + gap * max(0, len(items) - 1)
	x = max(0, right - total)
	out = []
	for key, lab in items:
		out.append((x, key, lab))
		x += len(lab) + gap
	return out


def pack_center(items: list[tuple[str, str]], left: int, width: int, gap: int = 1) -> list[tuple[int, str, str]]:
	"""Place buttons as one centered block in [left, left+width)."""
	if not items:
		return []
	total = sum(len(lab) for _k, lab in items) + gap * max(0, len(items) - 1)
	x = left + max(0, (width - total) // 2)
	out = []
	for key, lab in items:
		out.append((x, key, lab))
		x += len(lab) + gap
	return out


def mark(on: bool) -> int:
	"""Inverse video only. No color, bold, or dim (those become colors on many terms)."""
	if curses is None:
		return 0
	return curses.A_REVERSE if on else 0


class BoxFrame:
	"""Dialog chrome using only '_' (horizontal) and '|' (vertical)."""

	H = "_"
	V = "|"

	def __init__(self, win, h: int, w: int, title: str = "", active: bool = True) -> None:
		self.win = win
		self.h = h
		self.w = w
		self.title = plain(title)
		self.active = active

	def draw(self) -> None:
		h, w = self.h, self.w
		if h < 3 or w < 6:
			return
		put(self.win, 0, 0, self.H * w)
		for i in range(1, h - 1):
			put(self.win, i, 0, self.V)
			put(self.win, i, w - 1, self.V)
		put(self.win, h - 1, 0, self.V + (self.H * max(0, w - 2)) + self.V)
		inner = max(0, w - 2)
		label = (" " + self.title)[:inner]
		addclip(self.win, 1, 1, label.ljust(inner), mark(self.active))
		if h >= 5:
			put(self.win, 2, 1, self.H * inner)


def draw_box(win, y: int, x: int, h: int, w: int, title: str, active: bool) -> None:
	"""Frame with _ on horizontal edges and | on vertical edges. No other frame chars."""
	if y or x:
		sub = win.derwin(h, w, y, x)
		BoxFrame(sub, h, w, title, active).draw()
		return
	BoxFrame(win, h, w, title, active).draw()


class MessageBox:
	"""Centered modal. Title on its own row, '_' rule, padded body, centered buttons."""

	PAD_X = 3
	BTN_GAP = 3

	def __init__(self, stdscr, title: str) -> None:
		self.stdscr = stdscr
		self.title = title or ""
		self._btn_hits: list[tuple[int, int, object]] = []

	def geometry(self, bw: int, bh: int) -> tuple:
		h, w = self.stdscr.getmaxyx()
		bw = max(24, min(max(24, bw), max(24, w - 2)))
		bh = max(7, min(max(7, bh), max(7, h - 1)))
		y = max(0, (h - bh) // 2)
		x = max(0, (w - bw) // 2)
		try:
			win = self.stdscr.derwin(bh, bw, y, x)
		except curses.error:
			win = self.stdscr
			y, x = 0, 0
		return win, y, x, bh, bw

	def paint_frame(self, win, bh: int, bw: int) -> None:
		win.erase()
		BoxFrame(win, bh, bw, self.title, True).draw()

	def body_y(self, bh: int) -> int:
		return 4 if bh >= 8 else 3

	def button_y(self, bh: int) -> int:
		return bh - 2

	def inner_w(self, bw: int) -> int:
		return max(8, bw - 2 * self.PAD_X)

	@staticmethod
	def wrap(text: str, width: int) -> list[str]:
		width = max(8, width)
		out: list[str] = []
		for para in (text or "").split("\n"):
			para = para.rstrip()
			if not para:
				out.append("")
				continue
			if len(para) <= width:
				out.append(para)
				continue
			words = para.split() or [para]
			cur = words[0]
			for word in words[1:]:
				if len(cur) + 1 + len(word) <= width:
					cur += " " + word
				else:
					out.append(cur)
					cur = word
			out.append(cur)
		return out or [""]

	def draw_buttons(self, win, y: int, bw: int, items: list[tuple], sel) -> None:
		if not items:
			self._btn_hits = []
			return
		gap = self.BTN_GAP
		total = sum(len(lab) for _k, lab in items) + gap * max(0, len(items) - 1)
		x = max(self.PAD_X, (bw - total) // 2)
		hits = []
		for i, (key, lab) in enumerate(items):
			put_btn(win, y, x, lab, focused=(sel == i or sel == key))
			hits.append((x, x + len(lab), key))
			x += len(lab) + gap
		self._btn_hits = hits

	def hit_button(self, lx: int):
		for x0, x1, key in self._btn_hits:
			if x0 <= lx < x1:
				return key
		return None

	def handle_exit(self, ch, interrupt_as: str | None = None):
		if not is_exit_key(ch):
			return False
		if interrupt_as is not None:
			return interrupt_as
		if request_quit(self.stdscr):
			raise TuiQuit
		return True


class ChoiceBox(MessageBox):
	"""Yes/No (or more) prompt."""

	def __init__(
		self,
		stdscr,
		title: str,
		body: str,
		options: tuple[str, ...],
		interrupt_as: str | None = None,
	) -> None:
		super().__init__(stdscr, title)
		self.body = body
		self.options = options
		self.interrupt_as = interrupt_as
		self.sel = 0

	def run(self) -> str | None:
		options = self.options
		if not options:
			return None
		framed = [(opt, btn(opt)) for opt in options]
		while True:
			h, w = self.stdscr.getmaxyx()
			opt_w = sum(len(lab) for _k, lab in framed) + self.BTN_GAP * max(0, len(framed) - 1)
			bw = min(w - 2, max(len(self.title) + 8, opt_w + 2 * self.PAD_X, 44))
			lines = self.wrap(self.body, self.inner_w(bw))
			bw = min(w - 2, max(bw, max((len(x) for x in lines), default=8) + 2 * self.PAD_X))
			lines = self.wrap(self.body, self.inner_w(bw))
			bh = min(h - 1, 7 + len(lines))
			win, oy, ox, bh, bw = self.geometry(bw, bh)
			self.paint_frame(win, bh, bw)
			by = self.body_y(bh)
			room = max(1, self.button_y(bh) - by - 1)
			for i, line in enumerate(lines[:room]):
				addclip(win, by + i, self.PAD_X, line)
			self.draw_buttons(win, self.button_y(bh), bw, framed, self.sel)
			win.noutrefresh()
			curses.doupdate()
			ch = self.stdscr.getch()
			quit_val = self.handle_exit(ch, self.interrupt_as)
			if quit_val is True:
				continue
			if quit_val:
				return quit_val
			ev = mouse_event(ch)
			if ev:
				kind, my, mx, _step = ev
				if kind in ("click", "double"):
					ly, lx = my - oy, mx - ox
					if ly == self.button_y(bh):
						hit = self.hit_button(lx)
						if hit is not None:
							return str(hit)
				continue
			if ch == ord("q"):
				return None
			if is_shift_tab(ch) or ch in (curses.KEY_LEFT, curses.KEY_UP):
				self.sel = (self.sel - 1) % len(options)
			elif is_tab(ch) or ch in (curses.KEY_RIGHT, curses.KEY_DOWN):
				self.sel = (self.sel + 1) % len(options)
			elif ch in (10, 13, 32, curses.KEY_ENTER):
				return options[self.sel]


class TextBox(MessageBox):
	"""Single-line prompt with OK / Cancel."""

	def __init__(
		self,
		stdscr,
		title: str,
		prompt: str,
		initial: str = "",
		password: bool = False,
	) -> None:
		super().__init__(stdscr, title)
		self.prompt = prompt
		self.password = password
		self.buf = initial
		self.cur = len(initial)
		self.focus = "text"

	def run(self) -> str | None:
		order = ("text", "ok", "cancel")
		ok, cancel = btn("OK"), btn("Cancel")
		items = (("ok", ok), ("cancel", cancel))
		while True:
			h, w = self.stdscr.getmaxyx()
			bw = min(w - 2, max(52, len(self.prompt) + 10, len(self.title) + 8))
			bh = 10
			win, oy, ox, bh, bw = self.geometry(bw, bh)
			self.paint_frame(win, bh, bw)
			by = self.body_y(bh)
			inner = self.inner_w(bw)
			addclip(win, by, self.PAD_X, self.prompt)
			shown = ("*" * len(self.buf)) if self.password else self.buf
			if len(shown) > inner:
				start = max(0, self.cur - inner + 1)
				shown = shown[start: start + inner]
			track = (shown + (BoxFrame.H * inner))[:inner]
			addclip(win, by + 1, self.PAD_X, track, mark(self.focus == "text"))
			self.draw_buttons(win, self.button_y(bh), bw, list(items), self.focus)
			win.noutrefresh()
			curses.doupdate()
			try:
				ch = self.stdscr.get_wch() if hasattr(self.stdscr, "get_wch") else self.stdscr.getch()
			except curses.error:
				continue
			if self.handle_exit(ch) is True:
				continue
			if isinstance(ch, int):
				ev = mouse_event(ch)
				if ev:
					kind, my, mx, _step = ev
					if kind in ("click", "double"):
						ly, lx = my - oy, mx - ox
						if ly == by + 1:
							self.focus = "text"
						elif ly == self.button_y(bh):
							hit = self.hit_button(lx)
							if hit == "ok":
								return self.buf
							if hit == "cancel":
								return None
					continue
			if is_tab(ch) or is_shift_tab(ch) or ch in (
				curses.KEY_UP, curses.KEY_DOWN, curses.KEY_LEFT, curses.KEY_RIGHT,
			):
				if self.focus == "text" and ch in (curses.KEY_LEFT, curses.KEY_RIGHT):
					if ch == curses.KEY_LEFT:
						self.cur = max(0, self.cur - 1)
					else:
						self.cur = min(len(self.buf), self.cur + 1)
					continue
				step = -1 if is_shift_tab(ch) or ch in (curses.KEY_UP, curses.KEY_LEFT) else 1
				self.focus = order[(order.index(self.focus) + step) % len(order)]
				continue
			if ch in (10, 13, "\n", "\r", curses.KEY_ENTER) or (ch == 32 and self.focus != "text"):
				if self.focus == "cancel":
					return None
				return self.buf
			if self.focus != "text":
				continue
			if ch in (curses.KEY_BACKSPACE, 127, 8, "\x7f", "\x08"):
				if self.cur:
					self.buf = self.buf[: self.cur - 1] + self.buf[self.cur:]
					self.cur -= 1
			elif ch in (curses.KEY_HOME,):
				self.cur = 0
			elif ch in (curses.KEY_END,):
				self.cur = len(self.buf)
			elif isinstance(ch, str) and ch.isprintable() and ch not in "\t\n\r":
				self.buf = self.buf[: self.cur] + ch + self.buf[self.cur:]
				self.cur += 1
			elif isinstance(ch, int) and 32 <= ch <= 126:
				self.buf = self.buf[: self.cur] + chr(ch) + self.buf[self.cur:]
				self.cur += 1


class HelpBox(MessageBox):
	"""Scrollable help text."""

	def __init__(self, stdscr, title: str, body: str) -> None:
		super().__init__(stdscr, title)
		self.lines = body.split("\n")
		self.top = 0

	def run(self) -> None:
		quit_lab = btn("Quit")
		while True:
			h, w = self.stdscr.getmaxyx()
			bh = min(h - 1, max(12, h - 2))
			bw = min(w - 2, 78)
			win, oy, ox, bh, bw = self.geometry(bw, bh)
			self.paint_frame(win, bh, bw)
			by = self.body_y(bh)
			view = max(1, self.button_y(bh) - by - 1)
			if self.top > max(0, len(self.lines) - view):
				self.top = max(0, len(self.lines) - view)
			inner = self.inner_w(bw)
			for i, line in enumerate(self.lines[self.top: self.top + view]):
				addclip(win, by + i, self.PAD_X, line[:inner])
			fy = self.button_y(bh)
			hint = "Up/Down scroll"
			addclip(win, fy, self.PAD_X, hint)
			qx = max(self.PAD_X + len(hint) + 2, bw - self.PAD_X - len(quit_lab))
			put_btn(win, fy, qx, quit_lab, focused=True)
			self._btn_hits = [(qx, qx + len(quit_lab), "quit")]
			win.noutrefresh()
			curses.doupdate()
			ch = self.stdscr.getch()
			if self.handle_exit(ch) is True:
				continue
			ev = mouse_event(ch)
			if ev:
				kind, my, mx, step = ev
				if kind == "wheel":
					self.top = max(0, self.top + step)
					continue
				if kind in ("click", "double"):
					ly, lx = my - oy, mx - ox
					if ly == self.button_y(bh) and self.hit_button(lx) == "quit":
						return
				continue
			if ch in (10, 13, ord("q"), curses.KEY_ENTER) or is_tab(ch):
				return
			if ch in (curses.KEY_UP, ord("k")):
				self.top = max(0, self.top - 1)
			elif ch in (curses.KEY_DOWN, ord("j")):
				self.top += 1
			elif ch == curses.KEY_PPAGE:
				self.top = max(0, self.top - view)
			elif ch == curses.KEY_NPAGE:
				self.top += view


class WaitSourceBox(MessageBox):
	"""Wait for a newly attached block device."""

	def __init__(self, stdscr, title: str = "SOURCE", writeblock_on: bool = False) -> None:
		super().__init__(stdscr, title)
		self.writeblock_on = writeblock_on
		self.blockdevs = DetectBlockDevs()
		self.status = "Waiting..."

	def run(self) -> Path | None:
		cancel = btn("Cancel")
		body = "Attach source drive or press Esc/Ctrl+C to abort."
		if self.writeblock_on:
			body += "\n\nWriteblocker on: new block devices will be set read-only."
		while True:
			h, w = self.stdscr.getmaxyx()
			bw = min(w - 2, 64)
			lines = self.wrap(body + "\n\n" + self.status, self.inner_w(bw))
			bh = min(h - 1, 8 + len(lines))
			win, oy, ox, bh, bw = self.geometry(bw, bh)
			self.paint_frame(win, bh, bw)
			by = self.body_y(bh)
			room = max(1, self.button_y(bh) - by - 1)
			for i, line in enumerate(lines[:room]):
				addclip(win, by + i, self.PAD_X, line)
			self.draw_buttons(win, self.button_y(bh), bw, (("cancel", cancel),), "cancel")
			win.noutrefresh()
			curses.doupdate()
			self.stdscr.timeout(500)
			ch = self.stdscr.getch()
			self.stdscr.timeout(200)
			if self.handle_exit(ch) is True:
				continue
			ev = mouse_event(ch)
			if ev:
				kind, my, mx, _step = ev
				if kind in ("click", "double"):
					ly, lx = my - oy, mx - ox
					if ly == self.button_y(bh) and self.hit_button(lx) == "cancel":
						return None
				continue
			if ch == ord("q") or is_tab(ch) or ch in (10, 13, 32, curses.KEY_ENTER):
				return None
			if self.blockdevs.get_new():
				self.status = "Device detected, waiting for it to settle..."
				lines = self.wrap(body + "\n\n" + self.status, self.inner_w(bw))
				self.paint_frame(win, bh, bw)
				for i, line in enumerate(lines[:room]):
					addclip(win, by + i, self.PAD_X, line)
				self.draw_buttons(win, self.button_y(bh), bw, (("cancel", cancel),), "cancel")
				win.noutrefresh()
				curses.doupdate()
				time.sleep(2)
				if new := self.blockdevs.get_new():
					return PickDeviceBox(self.stdscr, "Select source", new).run()
				self.status = "Waiting..."


class PickDeviceBox(MessageBox):
	"""Choose one of the newly attached devices."""

	def __init__(self, stdscr, title: str, devs: dict) -> None:
		super().__init__(stdscr, title)
		self.devs = devs
		self.keys = list(devs.keys())
		self.sel = 0
		self.focus = "list"

	def run(self) -> Path | None:
		if not self.keys:
			return None
		cancel = btn("Cancel")
		while True:
			h, w = self.stdscr.getmaxyx()
			rows = [fmt_new_dev(dev, self.devs.get(dev) or {}) for dev in self.keys]
			bw = min(w - 2, max(56, max((len(r) for r in rows), default=8) + 2 * self.PAD_X))
			bh = min(h - 1, max(12, 8 + min(len(rows), max(3, h - 12))))
			win, oy, ox, bh, bw = self.geometry(bw, bh)
			self.paint_frame(win, bh, bw)
			by = self.body_y(bh)
			addclip(win, by, self.PAD_X, "Newly attached block devices:")
			list_y = by + 2
			view = max(1, self.button_y(bh) - list_y - 1)
			top = 0
			if self.sel < top:
				top = self.sel
			if self.sel >= top + view:
				top = max(0, self.sel - view + 1)
			inner = self.inner_w(bw)
			for i, line in enumerate(rows[top: top + view]):
				idx = top + i
				addclip(
					win, list_y + i, self.PAD_X, line[:inner],
					mark(idx == self.sel and self.focus == "list"),
				)
			self.draw_buttons(win, self.button_y(bh), bw, (("cancel", cancel),), self.focus)
			win.noutrefresh()
			curses.doupdate()
			ch = self.stdscr.getch()
			if self.handle_exit(ch) is True:
				continue
			ev = mouse_event(ch)
			if ev:
				kind, my, mx, step = ev
				if kind == "wheel":
					self.sel = max(0, min(len(self.keys) - 1, self.sel + step))
					self.focus = "list"
					continue
				if kind in ("click", "double"):
					ly, lx = my - oy, mx - ox
					row = ly - list_y + top
					if 0 <= row < len(self.keys):
						self.focus = "list"
						if kind == "double" or row == self.sel:
							return Path(self.keys[row])
						self.sel = row
					elif ly == self.button_y(bh) and self.hit_button(lx) == "cancel":
						return None
				continue
			if is_tab(ch) or is_shift_tab(ch):
				self.focus = "cancel" if self.focus == "list" else "list"
				continue
			if self.focus == "cancel":
				if ch in (curses.KEY_UP, curses.KEY_LEFT):
					self.focus = "list"
				elif ch in (curses.KEY_DOWN, curses.KEY_RIGHT):
					self.focus = "list"
				elif ch == ord("q") or ch in (10, 13, 32, curses.KEY_ENTER):
					return None
				continue
			if ch in (curses.KEY_UP,):
				self.sel = max(0, self.sel - 1)
			elif ch in (curses.KEY_DOWN,):
				if self.sel >= len(self.keys) - 1:
					self.focus = "cancel"
				else:
					self.sel = min(len(self.keys) - 1, self.sel + 1)
			elif ch in (curses.KEY_RIGHT,):
				self.focus = "cancel"
			elif ch == ord("q"):
				return None
			elif ch in (10, 13, curses.KEY_ENTER):
				return Path(self.keys[self.sel])


_MOUSE_LAST = None
_MOUSE_ON = False
_CTRL_C = False


def _on_sigint(_signum=None, _frame=None) -> None:
	global _CTRL_C
	_CTRL_C = True


def _on_sigterm(_signum=None, _frame=None) -> None:
	try:
		stop_all_blckd()
	except Exception:
		pass
	code = 129 if _signum == getattr(signal, "SIGHUP", None) else 143
	raise SystemExit(code)


def stop_blckd(app: App | None) -> None:
	"""Stop blckd when leaving, including a root daemon started via sudo."""
	try:
		if app and app.blckd:
			app.blckd.stop()
		elif app and app.cu:
			BlckD(app.cu).stop()
	except Exception:
		pass
	try:
		stop_all_blckd()
	except Exception:
		pass


def is_ctrl_c(ch=None) -> bool:
	"""True if the user hit Ctrl+C (key or SIGINT). Consumes the flag."""
	global _CTRL_C
	hit = _CTRL_C
	_CTRL_C = False
	if ch in (3, "\x03"):
		return True
	if curses is not None and hasattr(curses, "KEY_BREAK") and ch == curses.KEY_BREAK:
		return True
	return hit


def is_esc(ch=None) -> bool:
	return ch in (27, "\x1b")


def is_exit_key(ch=None) -> bool:
	"""Esc and Ctrl+C both leave the TUI (after the same Quit confirm)."""
	return is_ctrl_c(ch) or is_esc(ch)


def is_tab(ch=None) -> bool:
	return ch in (9, "\t")


def is_shift_tab(ch=None) -> bool:
	return ch == getattr(curses, "KEY_BTAB", -2)


class TuiQuit(Exception):
	"""User confirmed leaving the TUI."""


def request_quit(stdscr) -> bool:
	return modal_choice(stdscr, "FallbackImager", "Quit?", ("Yes", "No"), interrupt_as="Yes") == "Yes"


def exit_if_requested(stdscr, ch) -> bool:
	"""Handle Esc/Ctrl+C. Raises TuiQuit if the user confirms. True if consumed."""
	if not is_exit_key(ch):
		return False
	if request_quit(stdscr):
		raise TuiQuit
	return True


def mouse_enable(stdscr) -> bool:
	"""Turn on xterm/konsole mouse if the terminal supports it. No-op on a tty."""
	global _MOUSE_ON
	_MOUSE_ON = False
	if not hasattr(curses, "mousemask") or not hasattr(curses, "KEY_MOUSE"):
		return False
	mask = 0
	for name in (
		"BUTTON1_CLICKED", "BUTTON1_DOUBLE_CLICKED", "BUTTON1_PRESSED",
		"BUTTON4_PRESSED", "BUTTON5_PRESSED",
		"BUTTON4_CLICKED", "BUTTON5_CLICKED",
	):
		mask |= getattr(curses, name, 0)
	if not mask:
		return False
	try:
		avail, _old = curses.mousemask(mask)
	except curses.error:
		return False
	if not avail:
		return False
	try:
		curses.mouseinterval(160)
	except curses.error:
		pass
	_MOUSE_ON = True
	return True


def mouse_event(ch):
	"""Return ('click'|'double'|'wheel', y, x, step) or None."""
	global _MOUSE_LAST
	if not _MOUSE_ON or ch != getattr(curses, "KEY_MOUSE", -2):
		return None
	try:
		_id, x, y, _z, bstate = curses.getmouse()
	except curses.error:
		return None
	now = time.monotonic()
	wheel_up = getattr(curses, "BUTTON4_PRESSED", 0) | getattr(curses, "BUTTON4_CLICKED", 0)
	wheel_dn = getattr(curses, "BUTTON5_PRESSED", 0) | getattr(curses, "BUTTON5_CLICKED", 0)
	if wheel_up and bstate & wheel_up:
		return ("wheel", y, x, -1)
	if wheel_dn and bstate & wheel_dn:
		return ("wheel", y, x, 1)
	dbl = getattr(curses, "BUTTON1_DOUBLE_CLICKED", 0)
	if dbl and bstate & dbl:
		_MOUSE_LAST = (y, x, now, "double")
		return ("double", y, x, 0)
	clicked = getattr(curses, "BUTTON1_CLICKED", 0)
	pressed = getattr(curses, "BUTTON1_PRESSED", 0)
	if (clicked and bstate & clicked) or (pressed and bstate & pressed):
		last = _MOUSE_LAST
		if last and last[0] == y and last[1] == x and now - last[2] < 0.14 and last[3] == "click":
			return None
		_MOUSE_LAST = (y, x, now, "click")
		return ("click", y, x, 0)
	return None


def cycle_value(cur: str, choices: tuple[str, ...], step: int) -> str:
	try:
		i = choices.index(cur)
	except ValueError:
		i = 0
	return choices[(i + step) % len(choices)]


def jobs_display(raw: str | int | None) -> str:
	s = "auto" if raw in (None, "", "0", 0, "auto") else str(raw)
	return s


def _combo_or_default(raw, choices: tuple[str, ...], default: str) -> str:
	s = default if raw in (None, "") else str(raw)
	return s if s in choices else default


def compression_choice(raw) -> str:
	"""Map config/CLI -c to a COMP_CHOICES libdeflate label."""
	n = EWFImager.compression_level(raw)
	for c in COMP_CHOICES:
		if c.split(None, 1)[0] == n:
			return c
	return "6 (default)"


def compression_arg(disp: str | int | None) -> str:
	"""Numeric libdeflate level 0..12 for mkewf -c and config.toml."""
	if disp is None or disp == "":
		return "6"
	token = str(disp).strip().split(None, 1)[0]
	return EWFImager.compression_level(token)


def jobs_store(disp: str) -> str:
	s = (disp or "").strip().lower()
	return "0" if s in ("", "auto", "0") else disp.strip()


def looks_like_e01(path: Path | str) -> bool:
	p = Path(path)
	if p.suffix.lower() in (".e01", ".e02", ".ex01"):
		return True
	if p.with_suffix(".E01").is_file() or p.with_suffix(".e01").is_file():
		return True
	return False


def cwd_target() -> str:
	return os.getcwd() + os.sep


def path_completions(path_str: str, dirs_only: bool = True) -> list[str]:
	"""Paths that match the last component of path_str. Directories end with /."""
	raw = os.path.expanduser((path_str or "").strip())
	if raw.endswith("/") or raw.endswith(os.sep):
		parent = Path(raw) if raw else Path(".")
		prefix = ""
	elif not raw or raw in (".", os.curdir):
		parent = Path(".")
		prefix = ""
	else:
		p = Path(raw)
		parent = p.parent
		prefix = p.name
		if str(parent) == "":
			parent = Path(".")
	try:
		parent = parent.expanduser()
		if not parent.is_dir():
			return []
	except OSError:
		return []
	out = []
	try:
		ents = sorted(parent.iterdir(), key=lambda e: e.name.lower())
	except OSError:
		return []
	for ent in ents:
		try:
			is_dir = ent.is_dir()
		except OSError:
			is_dir = False
		if dirs_only and not is_dir:
			continue
		if prefix and not ent.name.lower().startswith(prefix.lower()):
			continue
		s = str(ent)
		if is_dir and not s.endswith(os.sep):
			s += os.sep
		out.append(s)
	return out


def is_next_source(source: str | None) -> bool:
	s = (source or "").strip()
	return s == NEXT_LABEL or s.upper() == "NEXT"


def next_disk_row() -> dict:
	return {
		"path": NEXT_LABEL,
		"type": "",
		"size": "",
		"fstype": "",
		"label_model": "",
		"mount": "",
		"ro": False,
		"parent": "",
		"indent": False,
		"next": True,
	}


def fmt_new_dev(dev, info: dict) -> str:
	size = info.get("size")
	size_s = size.string() if hasattr(size, "string") else str(size or "")
	line = f"{dev} : {info.get('type') or ''}, {size_s}".rstrip(" ,")
	for key in ("fstype", "label", "vendor", "model"):
		if info.get(key):
			line += f", {info[key]}"
	return line


def list_blockdevs() -> list[dict]:
	try:
		raw = CoreUtils.lsblk(no_zram=True, no_loop=True, no_zero_size=True)
	except Exception:
		return []
	rows = []
	for path, info in raw.items():
		parent = info.get("parent") or ""
		label = info.get("label") or ""
		vendor = info.get("vendor") or ""
		model = info.get("model") or ""
		name = " ".join(x for x in (vendor, model) if x)
		if label and name:
			label_model = "%s / %s" % (label, name)
		else:
			label_model = label or name
		mps = info.get("mountpoints") or ()
		mount = str(mps[0]) if mps else ""
		size = info.get("size")
		size_s = size.string() if hasattr(size, "string") else str(size or "")
		rows.append({
			"path": path,
			"type": info.get("type") or "",
			"size": size_s,
			"fstype": info.get("fstype") or "",
			"label_model": label_model,
			"mount": mount,
			"ro": bool(info.get("ro")),
			"parent": parent,
			"indent": bool(parent),
		})
	return rows


def modal_text(stdscr, title: str, prompt: str, initial: str = "", password: bool = False) -> str | None:
	return TextBox(stdscr, title, prompt, initial, password).run()


def modal_choice(stdscr, title: str, body: str, options: tuple[str, ...], interrupt_as: str | None = None) -> str | None:
	return ChoiceBox(stdscr, title, body, options, interrupt_as).run()


def modal_help(stdscr, title: str, body: str) -> None:
	HelpBox(stdscr, title, body).run()


def wait_source_device(stdscr, title: str = "SOURCE", writeblock_on: bool = False) -> Path | None:
	return WaitSourceBox(stdscr, title, writeblock_on).run()


def pick_device(stdscr, title: str, devs: dict) -> Path | None:
	return PickDeviceBox(stdscr, title, devs).run()


def modal_blockdevs_rw(stdscr, app: App) -> None:
	"""Full-screen list of block devices. Enter or double click toggles RO/RW."""
	rows: list[dict] = []
	sel = 0
	top = 0
	focus = "list"
	msg = "Enter or double click toggles access. q closes."
	msg_err = False
	clipped = False
	view_rows = 1

	def reload_rows() -> None:
		nonlocal rows, sel
		old = None
		if rows and 0 <= sel < len(rows):
			old = rows[sel].get("path")
		rows = list_blockdevs()
		sel = 0
		if old:
			for i, row in enumerate(rows):
				if row.get("path") == old:
					sel = i
					break
		if sel >= len(rows):
			sel = max(0, len(rows) - 1)

	def hit_at(hits, y: int, x: int):
		for y0, x0, y1, x1, key in reversed(hits):
			if y0 <= y <= y1 and x0 <= x <= x1:
				return key
		return None

	def toggle(idx: int) -> None:
		nonlocal msg, msg_err, sel
		if not (0 <= idx < len(rows)):
			return
		sel = idx
		row = rows[idx]
		path = row["path"]
		want_rw = bool(row.get("ro"))
		if want_rw:
			body = "Set %s to read-write (RW)?" % path
			if row.get("parent"):
				body += "\nThe parent %s will also be set RW." % row["parent"]
		else:
			body = "Set %s to read-only (RO)?" % path
		if modal_choice(stdscr, "Block devices R/W", body, ("Yes", "No")) != "Yes":
			return
		if app.cu is None:
			app.cu = CoreUtils(sudo=False)
		if not CoreUtils.i_am_root() and not app.cu.has_sudo():
			msg = "Need sudo to change access"
			msg_err = True
			return
		try:
			if want_rw:
				app.cu.set_rw(path)
				msg = "%s RW" % path
				if row.get("parent"):
					msg = "%s and %s RW" % (row["parent"], path)
			else:
				_stdout, stderr = app.cu.run(
					["blockdev", "--setro", f"{path}"], as_root=True,
				)
				if stderr:
					raise ChildProcessError(stderr.strip() or stderr)
				msg = "%s RO" % path
			msg_err = False
		except Exception as e:
			msg = str(e)
			msg_err = True
			return
		reload_rows()

	reload_rows()
	while True:
		h, w = stdscr.getmaxyx()
		if w < MIN_W or h < MIN_H:
			stdscr.erase()
			addclip(stdscr, 0, 1, "Terminal too small (need %dx%d). Esc/Ctrl+C quits." % (MIN_W, MIN_H))
			stdscr.noutrefresh()
			curses.doupdate()
			ch = stdscr.getch()
			if exit_if_requested(stdscr, ch):
				continue
			if ch == ord("q"):
				return
			continue
		stdscr.erase()
		hits: list[tuple] = []
		inner_w = max(8, w - 2)
		cols = app._disk_cols(inner_w, access=True)
		inner = max(1, h - 3)
		clipped = len(rows) > inner and inner >= 2
		view_rows = max(1, inner - 1) if clipped else inner
		if focus in SCROLL_KEYS and not clipped:
			focus = "list"
		if sel < top:
			top = sel
		if sel >= top + view_rows:
			top = max(0, sel - view_rows + 1)
		addclip(stdscr, 0, 1, "Block devices R/W", mark(focus == "list"))
		ref = btn("Refresh")
		ref_x = max(20, line_limit(stdscr, 0) - len(ref))
		put_btn(stdscr, 0, ref_x, ref, focused=focus == "refresh")
		hits.append((0, ref_x, 0, ref_x + len(ref) - 1, "refresh"))
		hdr = app._fmt_disk_row(
			{"path": Path("Device"), "size": "Size", "type": "Type",
			 "fstype": "FS", "label_model": "Label / model", "mount": "Mount",
			 "indent": False, "ro": False},
			cols, header=True,
		)
		addclip(stdscr, 1, 1, hdr)
		for i, row in enumerate(rows[top: top + view_rows]):
			idx = top + i
			yy = 2 + i
			line = app._fmt_disk_row(row, cols)
			on = idx == sel and focus == "list"
			addclip(stdscr, yy, 1, line, mark(on))
			hits.append((yy, 1, yy, max(1, inner_w), ("row", idx)))
		if clipped:
			items = (
				("scroll_up", btn(SCROLL_UP_LABEL, SCROLL_INNER)),
				("scroll_down", btn(SCROLL_DOWN_LABEL, SCROLL_INNER)),
			)
			for xx, bkey, lab in pack_center(list(items), 1, inner_w, gap=1):
				put_btn(stdscr, h - 2, xx, lab, focused=focus == bkey)
				hits.append((h - 2, xx, h - 2, xx + len(lab) - 1, bkey))
		close = btn("Close")
		cx = max(1, line_limit(stdscr, h - 1) - len(close))
		put_btn(stdscr, h - 1, cx, close, focused=focus == "close")
		hits.append((h - 1, cx, h - 1, cx + len(close) - 1, "close"))
		gap = 2
		if cx - gap > 1:
			addclip(stdscr, h - 1, 1, (msg or "")[: cx - gap - 1], mark(msg_err))
		stdscr.noutrefresh()
		curses.doupdate()
		ch = stdscr.getch()
		if ch in (curses.ERR, curses.KEY_RESIZE):
			continue
		if exit_if_requested(stdscr, ch):
			continue
		ev = mouse_event(ch)
		if ev:
			kind, my, mx, step = ev
			if kind == "wheel":
				if rows:
					sel = max(0, min(len(rows) - 1, sel + step))
					focus = "list"
				continue
			if kind in ("click", "double"):
				key = hit_at(hits, my, mx)
				if key is None:
					continue
				if key == "close":
					return
				if key == "refresh":
					reload_rows()
					msg = "Disk list refreshed"
					msg_err = False
					focus = "refresh"
				elif key in SCROLL_KEYS:
					focus = key
					delta = -view_rows if key == "scroll_up" else view_rows
					if rows:
						sel = max(0, min(len(rows) - 1, sel + delta))
				elif isinstance(key, tuple) and key[0] == "row":
					focus = "list"
					sel = key[1]
					if kind == "double":
						toggle(sel)
			continue
		if ch in (ord("q"),):
			return
		if ch in (ord("r"),):
			reload_rows()
			msg = "Disk list refreshed"
			msg_err = False
			continue
		order = ["refresh", "list"]
		if clipped:
			order.extend(["scroll_up", "scroll_down"])
		order.append("close")
		if is_tab(ch) or is_shift_tab(ch):
			try:
				i = order.index(focus)
			except ValueError:
				i = 0
			focus = order[(i + (-1 if is_shift_tab(ch) else 1)) % len(order)]
			continue
		if ch in (10, 13, curses.KEY_ENTER) or (ch == 32 and focus != "list"):
			if focus == "close":
				return
			if focus == "refresh":
				reload_rows()
				msg = "Disk list refreshed"
				msg_err = False
			elif focus == "scroll_up":
				if rows:
					sel = max(0, sel - view_rows)
			elif focus == "scroll_down":
				if rows:
					sel = min(len(rows) - 1, sel + view_rows)
			elif focus == "list" and rows:
				toggle(sel)
			continue
		last = max(0, len(rows) - 1)
		if focus == "list":
			if ch in (curses.KEY_UP, ord("k")):
				if sel <= 0:
					focus = "refresh"
				else:
					sel -= 1
			elif ch in (curses.KEY_DOWN, ord("j")):
				if not rows or sel >= last:
					focus = "scroll_up" if clipped else "close"
				else:
					sel += 1
			elif ch == curses.KEY_PPAGE:
				sel = max(0, sel - view_rows)
			elif ch == curses.KEY_NPAGE:
				sel = min(last, sel + view_rows)
			elif ch in (curses.KEY_RIGHT,):
				focus = "close" if not clipped else "scroll_down"
			elif ch in (curses.KEY_LEFT,):
				focus = "refresh"
			continue
		if focus in SCROLL_KEYS:
			if ch in (curses.KEY_UP, ord("k")):
				focus = "scroll_up" if focus == "scroll_down" else "list"
			elif ch in (curses.KEY_DOWN, ord("j")):
				focus = "scroll_down" if focus == "scroll_up" else "close"
			elif ch in (curses.KEY_LEFT,):
				focus = "scroll_up" if focus == "scroll_down" else "refresh"
			elif ch in (curses.KEY_RIGHT,):
				focus = "scroll_down" if focus == "scroll_up" else "close"
			elif ch == curses.KEY_PPAGE and rows:
				sel = max(0, sel - view_rows)
			elif ch == curses.KEY_NPAGE and rows:
				sel = min(last, sel + view_rows)
			continue
		if focus == "refresh":
			if ch in (curses.KEY_DOWN, curses.KEY_LEFT, ord("j")):
				focus = "list"
			elif ch in (curses.KEY_RIGHT, curses.KEY_UP):
				focus = "close"
			continue
		if focus == "close":
			if ch in (curses.KEY_UP, ord("k")):
				focus = "scroll_down" if clipped else "list"
			elif ch in (curses.KEY_LEFT,):
				focus = "refresh"
			elif ch in (curses.KEY_DOWN, curses.KEY_RIGHT):
				focus = "refresh"
			continue


def run_lines(
	stdscr, title: str, lines_iter, proc_holder, abort_label: str,
	auto_continue: bool = False,
) -> int:
	out: list[str] = []
	finished = False
	user_abort = False
	rc = 0
	stop_lab = btn("Stop")
	close_lab = btn("Close")
	stdscr.nodelay(True)

	def kill_job() -> None:
		proc = getattr(proc_holder, "ewf_proc", None)
		if proc and proc.poll() is None:
			try:
				proc.send_signal(signal.SIGINT)
				proc.wait(timeout=2)
			except Exception:
				try:
					proc.kill()
				except Exception:
					pass

	def confirm_stop() -> bool:
		return modal_choice(
			stdscr, "FallbackImager", abort_label, ("Yes", "No"), interrupt_as="Yes",
		) == "Yes"

	try:
		it = iter(lines_iter)
		while True:
			h, w = stdscr.getmaxyx()
			stdscr.erase()
			addclip(stdscr, 0, 1, title, mark(True))
			view = max(3, h - 3)
			shown = out[-view:]
			for i, line in enumerate(shown):
				addclip(stdscr, 2 + i, 1, line)
			bar = close_lab if finished else stop_lab
			put_btn(stdscr, h - 1, 1, bar, focused=True)
			hint = "Enter" if finished else "or  Ctrl+C"
			addclip(stdscr, h - 1, 1 + len(bar) + 2, hint)
			stdscr.noutrefresh()
			curses.doupdate()
			if not finished:
				try:
					line = next(it)
					if line.startswith("..."):
						if out and out[-1].startswith("..."):
							out[-1] = line
						else:
							out.append(line)
					else:
						if out and out[-1].startswith("..."):
							out.pop()
						out.append(line)
				except KeyboardInterrupt:
					_on_sigint()
				except StopIteration:
					if out and out[-1].startswith("..."):
						out.pop()
					finished = True
					proc = getattr(proc_holder, "ewf_proc", None)
					if proc is not None and proc.returncode is not None:
						rc = proc.returncode
					if user_abort:
						title = "Stopped"
					elif rc:
						title = "ERROR - exit %d" % rc
					else:
						title = "SUCCESS"
					if auto_continue and not user_abort and not rc:
						break
			ch = stdscr.getch()
			ctrl = is_ctrl_c(None if ch in (curses.ERR, curses.KEY_MOUSE) else ch)
			esc = is_esc(ch)
			if ch == curses.ERR and not ctrl and not esc:
				continue
			if esc:
				if request_quit(stdscr):
					if not finished:
						user_abort = True
						kill_job()
					raise TuiQuit
				continue
			if not finished and ctrl:
				if confirm_stop():
					user_abort = True
					kill_job()
					finished = True
					title = "Stopped"
					rc = 130
				continue
			if finished and ctrl:
				if request_quit(stdscr):
					raise TuiQuit
				continue
			ev = mouse_event(ch)
			if ev:
				kind, my, mx, _step = ev
				if kind in ("click", "double") and my == h - 1 and 1 <= mx < 1 + len(bar):
					if finished:
						break
					if confirm_stop():
						user_abort = True
						kill_job()
						finished = True
						title = "Stopped"
						rc = 130
				continue
			if finished and (ch in (10, 13, ord("q"), curses.KEY_ENTER) or is_tab(ch)):
				break
			if (not finished) and (ch in (10, 13, curses.KEY_ENTER) or is_tab(ch)):
				if confirm_stop():
					user_abort = True
					kill_job()
					finished = True
					title = "Stopped"
					rc = 130
	finally:
		stdscr.nodelay(False)
	return rc


class App:
	def __init__(self, config: Config, title: str | None) -> None:
		self.config = config
		self.settings = Settings(config)
		self.title = title or "FallbackImager"
		self.cu: CoreUtils | None = None
		self.blckd: BlckD | None = None
		self.mount: Mount | None = None
		self.disks: list[dict] = []
		self.sel = 0
		self.top = 0
		self.focus = "disks"
		self.msg = ""
		self.msg_err = False
		self.hits: list[tuple] = []
		self.disk_rect = (0, 0, 0, 0)
		self._disk_clipped = False
		self._disk_view_rows = 1
		self.cur = 0
		self._tab_matches: list[str] = []
		self._tab_i = 0
		self._field_geom: dict[str, tuple[int, int, int]] = {}
		self._cursor: tuple[int, int] | None = None
		self.fields = {
			"source": "",
			"target": cwd_target(),
			"case": "",
			"evidence": "",
			"examiner": str(getattr(self.settings, "examiner_name", "") or getuser().upper()),
			"desc": "",
			"notes": str(getattr(self.settings, "notes", "") or ""),
			"compression": compression_choice(getattr(self.settings, "compression", None)),
			"jobs": jobs_display(getattr(self.settings, "jobs", None)),
			"segment": EWFImager.segment_arg(getattr(self.settings, "segment_size", None)),
			"retries": str(getattr(self.settings, "read_error_retries", 2) if getattr(self.settings, "read_error_retries", None) is not None else 2),
			"media": str(getattr(self.settings, "media", None) or "fixed"),
			"spc": _combo_or_default(getattr(self.settings, "sectors_per_chunk", 64), SPC_CHOICES, "64"),
			"bps": _combo_or_default(getattr(self.settings, "bytes_per_sector", 512), BPS_CHOICES, "512"),
		}
		self.refresh_disks()

	def set_msg(self, text: str, err: bool = False) -> None:
		self.msg = text
		self.msg_err = err

	def add_hit(self, y: int, x: int, h: int, w: int, key) -> None:
		if h <= 0 or w <= 0:
			return
		self.hits.append((y, x, y + h - 1, x + w - 1, key))

	def hit_at(self, y: int, x: int):
		for y0, x0, y1, x1, key in reversed(self.hits):
			if y0 <= y <= y1 and x0 <= x <= x1:
				return key
		return None

	def handle_wheel(self, y: int, x: int, step: int) -> None:
		y0, x0, h, w = self.disk_rect
		if h and y0 <= y < y0 + h and x0 <= x < x0 + w:
			self.move_disks(step)
			return
		if self.focus == "disks":
			self.move_disks(step)

	def handle_click(self, stdscr, y: int, x: int) -> bool:
		key = self.hit_at(y, x)
		if key is None:
			return False
		if isinstance(key, tuple) and key[0] == "disk":
			self.sel = key[1]
			self.focus = "disks"
			self.apply_disk_to_source()
			self.set_msg("Source %s" % self.fields["source"])
			return False
		if key == "disks":
			self.focus = "disks"
			return False
		self.focus = key
		if key in TEXT_KEYS:
			val = self.fields.get(key) or ""
			y0, x0, w0 = self._field_geom.get(key, (0, 0, 0))
			self.cur = max(0, min(len(val), x - x0))
			self._tab_matches = []
			return False
		return self.activate(stdscr)

	def refresh_disks(self, msg: bool | str = True) -> None:
		old = None
		old_next = False
		if self.disks and 0 <= self.sel < len(self.disks):
			old_next = bool(self.disks[self.sel].get("next"))
			old = self.disks[self.sel]["path"]
		self.disks = [next_disk_row()] + list_blockdevs()
		self.sel = 0
		if old_next:
			self.sel = 0
		elif old:
			for i, row in enumerate(self.disks):
				if not row.get("next") and row["path"] == old:
					self.sel = i
					break
		self.apply_disk_to_source()
		if msg:
			self.set_msg(msg if isinstance(msg, str) else "Disk list refreshed")

	def apply_disk_to_source(self) -> None:
		if not self.disks or not (0 <= self.sel < len(self.disks)):
			return
		row = self.disks[self.sel]
		if row.get("next"):
			self.fields["source"] = NEXT_LABEL
			self.fields["media"] = "fixed"
			return
		self.fields["source"] = str(row["path"])
		kind = row["type"]
		if kind == "rom":
			self.fields["media"] = "optical"
		elif kind in ("disk", "part"):
			self.fields["media"] = "fixed"

	def apply_path_to_source(self, path: Path | str) -> None:
		src = Path(path)
		self.fields["source"] = str(src)
		info = {}
		try:
			info = CoreUtils.lsblk(src, no_zram=True, no_loop=True).get(src) or {}
		except Exception:
			info = {}
		kind = str(info.get("type") or "")
		if kind == "rom":
			self.fields["media"] = "optical"
		else:
			self.fields["media"] = "fixed"

	def apply_cli_args(self, args) -> None:
		"""Prefill TUI fields from command-line options (no --mkewf / -k)."""
		if getattr(args, "source", None):
			src = Path(args.source).expanduser()
			self.apply_path_to_source(src)
			for i, row in enumerate(self.disks):
				if not row.get("next") and Path(row["path"]) == src:
					self.sel = i
					break
		if getattr(args, "target", None):
			self.fields["target"] = str(Path(args.target).expanduser())
		if getattr(args, "case_number", None):
			self.fields["case"] = str(args.case_number)
		if getattr(args, "evidence_number", None):
			self.fields["evidence"] = str(args.evidence_number)
		if getattr(args, "examiner_name", None):
			self.fields["examiner"] = str(args.examiner_name)
		if getattr(args, "description", None):
			self.fields["desc"] = str(args.description)
		if getattr(args, "notes", None):
			self.fields["notes"] = str(args.notes)
		if getattr(args, "compression", None) is not None:
			self.fields["compression"] = compression_choice(args.compression)
		if getattr(args, "jobs", None) is not None:
			self.fields["jobs"] = jobs_display(args.jobs)
		if getattr(args, "segment_size", None):
			self.fields["segment"] = EWFImager.segment_arg(args.segment_size)
		if getattr(args, "retries", None) is not None:
			self.fields["retries"] = str(int(args.retries))
		if getattr(args, "media_type", None):
			self.fields["media"] = str(args.media_type)
		if getattr(args, "sectors_at_once", None) is not None:
			self.fields["spc"] = _combo_or_default(args.sectors_at_once, SPC_CHOICES, "64")
		if getattr(args, "sector_size", None) is not None:
			self.fields["bps"] = _combo_or_default(args.sector_size, BPS_CHOICES, "512")

	def persist_settings(self) -> None:
		self.settings.examiner_name = self.fields["examiner"]
		self.settings.notes = self.fields["notes"]
		self.settings.compression = compression_arg(self.fields["compression"])
		self.settings.jobs = jobs_store(self.fields["jobs"])
		self.settings.segment_size = self.fields["segment"]
		try:
			self.settings.read_error_retries = int(self.fields["retries"] or 0)
		except (TypeError, ValueError):
			self.settings.read_error_retries = 2
		self.settings.media = self.fields["media"]
		try:
			self.settings.sectors_per_chunk = int(self.fields["spc"] or 0)
		except (TypeError, ValueError):
			self.settings.sectors_per_chunk = 64
		try:
			self.settings.bytes_per_sector = int(self.fields["bps"] or 0)
		except (TypeError, ValueError):
			self.settings.bytes_per_sector = 512
		self.settings.save()

	def ensure_cu(self, stdscr, sudo: bool = False) -> bool:
		"""Create CoreUtils. Prompt for a sudo password only when sudo=True."""
		if self.cu is None:
			self.cu = CoreUtils(sudo=False)
		if not sudo or self.cu.has_sudo():
			return True
		if CoreUtils.i_am_root():
			return True
		if CoreUtils.no_pw_sudo():
			try:
				self.cu.set_sudo()
				return True
			except OSError:
				pass
		pw = modal_text(stdscr, "sudo", "sudo password:", password=True)
		if pw is None:
			return False
		try:
			self.cu.set_sudo(password=pw)
			return True
		except OSError:
			self.set_msg("sudo failed", True)
			return False

	def ensure_source_access(self, stdscr, source: str) -> bool:
		"""Ask for sudo only when the current user cannot read the source."""
		if CoreUtils.i_am_root() or CoreUtils.are_readable([source]):
			if self.cu is None:
				self.cu = CoreUtils(sudo=False)
			return True
		if not self.ensure_cu(stdscr, sudo=True):
			self.set_msg("Need sudo to read the source", True)
			return False
		return True

	def _warn_blckd(self, stdscr, detail: str) -> None:
		"""Blocking warning when blckd does not start. The status line keeps the text."""
		self.set_msg(detail, True)
		if stdscr is None:
			return
		modal_choice(
			stdscr,
			"WARNING",
			"%s\nNew disks will not be set read-only." % detail,
			("OK",),
		)

	def init_blckd(self, stdscr) -> None:
		if self.cu is None:
			self.cu = CoreUtils(sudo=False)
		self.blckd = BlckD(self.cu)
		if not self.blckd.is_available():
			self._warn_blckd(stdscr, "blckd not found; write block unavailable")
			return
		want = self.config.start_writeblocker()
		if want and not CoreUtils.i_am_root():
			if not self.ensure_cu(stdscr, sudo=True):
				self._warn_blckd(stdscr, "Need sudo to start writeblocker")
				return
		elif not CoreUtils.i_am_root() and CoreUtils.no_pw_sudo():
			try:
				self.cu.set_sudo()
			except OSError:
				pass
		try:
			self.blckd.stop()
		except Exception:
			pass
		if not want:
			return
		if self.blckd.start():
			self.set_msg("Writeblocker on: new block devices are read-only")
		else:
			self._warn_blckd(stdscr, "blckd failed to start")

	def toggle_blckd(self, stdscr=None) -> None:
		if not self.blckd or not self.blckd.is_available():
			self._warn_blckd(stdscr, "blckd not found")
			return
		if self.blckd.is_alive():
			self.blckd.stop()
			self.set_msg("Writeblocker: off: new devices are handled as usual")
			return
		if not CoreUtils.i_am_root():
			if stdscr is None or not self.ensure_cu(stdscr, sudo=True):
				self._warn_blckd(stdscr, "Need sudo to start writeblocker")
				return
		if self.blckd.start():
			self.set_msg("Writeblocker on: new block devices are read-only")
		else:
			self._warn_blckd(stdscr, "blckd failed to start")

	def complete_path_field(self, key: str, dirs_only: bool) -> bool:
		"""Apply the next path completion. True if Tab should stay in the field."""
		val = self.fields.get(key) or ""
		what = "directory" if dirs_only else "path"
		if self._tab_matches:
			nxt = self._tab_i + 1
			if nxt < len(self._tab_matches):
				self._tab_i = nxt
				self.fields[key] = self._tab_matches[self._tab_i]
				self.cur = len(self.fields[key])
				if len(self._tab_matches) == 1:
					self.set_msg("%s %s" % (key.capitalize(), self.fields[key]))
				else:
					self.set_msg("%d/%d %s" % (
						self._tab_i + 1, len(self._tab_matches), self._tab_matches[self._tab_i],
					))
				return True
			if len(self._tab_matches) != 1:
				return False
			inner = path_completions(self.fields.get(key) or "", dirs_only=dirs_only)
			if not inner or inner == self._tab_matches:
				return False
			self._tab_matches = []
			self._tab_i = 0
			val = self.fields.get(key) or ""
		matches = path_completions(val, dirs_only=dirs_only)
		if not matches:
			self.set_msg("No matching %s" % what, True)
			return False
		self._tab_matches = matches
		common = os.path.commonprefix(matches)
		if len(matches) > 1 and len(common) > len(val):
			self.fields[key] = common
			self.cur = len(common)
			self._tab_i = -1
			self.set_msg("%d %ss" % (len(matches), what))
			return True
		self._tab_i = 0
		self.fields[key] = matches[0]
		self.cur = len(self.fields[key])
		if len(matches) == 1:
			self.set_msg("%s %s" % (key.capitalize(), self.fields[key]))
		else:
			self.set_msg("%d/%d %s" % (1, len(matches), matches[0]))
		return True

	def complete_target_dir(self) -> bool:
		return self.complete_path_field("target", dirs_only=True)

	def complete_source_path(self) -> bool:
		src = (self.fields.get("source") or "").strip()
		if not src or is_next_source(src):
			self._tab_matches = []
			return False
		return self.complete_path_field("source", dirs_only=False)

	def target_wants_complete(self) -> bool:
		"""True when Target has a partial path that Tab should complete."""
		if self._tab_matches:
			return True
		val = (self.fields.get("target") or "").strip()
		if not val:
			return False
		if val == cwd_target() or val == os.getcwd():
			return False
		return True

	def handle_tab(self) -> bool:
		"""Tab: complete a partial Source/Target path. True if the field kept focus."""
		if self.focus in ("source", "target"):
			val = self.fields.get(self.focus) or ""
			if val.endswith(" "):
				self.fields[self.focus] = val.rstrip(" ")
				self.cur = len(self.fields[self.focus])
				self._tab_matches = []
				return False
			if self.focus == "target":
				if not self.target_wants_complete():
					self._tab_matches = []
					return False
				return self.complete_target_dir()
			return self.complete_source_path()
		return False

	def apply_parent_dir(self, stdscr, parent: Path) -> bool:
		parent = parent.expanduser()
		if not parent.is_dir():
			return False
		try:
			parent = parent.resolve()
		except OSError:
			pass
		case = parent.name
		if not case:
			self.set_msg("Cannot use / as parent", True)
			return False
		ev = self.fields["evidence"].strip()
		desc = self.fields["desc"].strip()
		if not ev or not desc:
			ev_in = modal_text(stdscr, "Evidence and description", "Evidence number (-E):", ev)
			if ev_in is None:
				return False
			desc_in = modal_text(stdscr, "Evidence and description", "Description (-D):", desc)
			if desc_in is None:
				return False
			ev, desc = ev_in.strip(), desc_in.strip()
			if not ev:
				self.set_msg("Evidence number required", True)
				return False
			if not desc:
				self.set_msg("Description required", True)
				return False
		exam = self.fields["examiner"]
		if not exam.strip():
			exam_in = modal_text(stdscr, "Examiner", "Examiner name (-e):", getuser().upper())
			if exam_in is None or not exam_in.strip():
				self.set_msg("Examiner required", True)
				return False
			exam = exam_in
		self.fields["case"] = case
		self.fields["evidence"] = ev
		self.fields["desc"] = desc
		self.fields["examiner"] = exam
		tmpl = self.config.target_path_template()
		rel = format_target_path(tmpl, case, ev, desc, exam)
		self.fields["target"] = str(parent / rel)
		self.cur = len(self.fields["target"])
		self._tab_matches = []
		self.set_msg("Target %s" % self.fields["target"])
		return True

	def commit_target(self, stdscr) -> bool:
		raw = (self.fields.get("target") or "").strip()
		if not raw:
			self.fields["target"] = cwd_target()
			self.cur = len(self.fields["target"])
			return False
		p = Path(raw).expanduser()
		try:
			if p.is_dir():
				return self.apply_parent_dir(stdscr, p)
		except OSError:
			pass
		if looks_like_e01(p):
			p = p.with_suffix("")
		self.fields["target"] = str(p)
		self.cur = len(self.fields["target"])
		self._tab_matches = []
		self.set_msg("Target %s" % self.fields["target"])
		return True

	def resolve_target(self, stdscr) -> bool:
		raw = (self.fields.get("target") or "").strip()
		if not raw:
			self.fields["target"] = cwd_target()
			raw = self.fields["target"]
		p = Path(raw).expanduser()
		try:
			if p.is_dir():
				return self.apply_parent_dir(stdscr, p)
		except OSError:
			pass
		if looks_like_e01(p):
			p = p.with_suffix("")
			self.fields["target"] = str(p)
		return True

	def handle_text_key(self, stdscr, ch) -> bool:
		if self.focus not in TEXT_KEYS:
			return False
		key = self.focus
		val = self.fields.get(key) or ""
		cur = max(0, min(len(val), getattr(self, "cur", len(val))))
		self.cur = cur
		if ch in (curses.KEY_LEFT,):
			self.cur = max(0, cur - 1)
			return True
		if ch in (curses.KEY_RIGHT,):
			self.cur = min(len(val), cur + 1)
			return True
		if ch in (curses.KEY_HOME,):
			self.cur = 0
			return True
		if ch in (curses.KEY_END,):
			self.cur = len(val)
			return True
		if ch in (curses.KEY_BACKSPACE, 127, 8):
			if cur:
				self.fields[key] = val[: cur - 1] + val[cur:]
				self.cur = cur - 1
				self._tab_matches = []
			return True
		if ch == getattr(curses, "KEY_DC", -3):
			if cur < len(val):
				self.fields[key] = val[:cur] + val[cur + 1:]
				self._tab_matches = []
			return True
		if ch in (10, 13, curses.KEY_ENTER):
			if key == "target":
				self.commit_target(stdscr)
			return True
		chs = None
		if isinstance(ch, str) and len(ch) == 1 and ch.isprintable() and ch not in "\t\n\r":
			chs = ch
		elif isinstance(ch, int) and 32 <= ch <= 126:
			chs = chr(ch)
		if chs:
			self.fields[key] = val[:cur] + chs + val[cur:]
			self.cur = cur + 1
			self._tab_matches = []
			return True
		return False

	def draw(self, stdscr) -> None:
		h, w = stdscr.getmaxyx()
		self.hits = []
		stdscr.erase()
		addclip(stdscr, 0, 1, self.title)
		avail = max(MIN_DISK_H + 1, h - 3)
		need_bot = self._options_height()
		bot_h = min(need_bot, max(1, avail - MIN_DISK_H))
		top_h = max(MIN_DISK_H, avail - bot_h)
		self._cursor = None
		self._draw_disks(stdscr, 1, 0, top_h, w)
		fill_row(stdscr, 1 + top_h, "_")
		self._draw_options(stdscr, 2 + top_h, 0, bot_h, w)
		self._draw_bottom(stdscr, h - 1, w)
		if self.focus in TEXT_KEYS and self._cursor:
			try:
				curses.curs_set(1)
				stdscr.move(self._cursor[0], self._cursor[1])
			except curses.error:
				try:
					curses.curs_set(0)
				except curses.error:
					pass
		else:
			try:
				curses.curs_set(0)
			except curses.error:
				pass
		stdscr.noutrefresh()
		curses.doupdate()

	def _put_btn(self, stdscr, y: int, x: int, key: str, lab: str) -> int:
		put_btn(stdscr, y, x, lab, focused=self.focus == key)
		self.add_hit(y, x, 1, len(lab), key)
		return x + len(lab)

	def _put_field(self, stdscr, y: int, x: int, width: int, key: str, value: str) -> int:
		"""Draw an entry field from x to end of line. Inverse when focused."""
		width = max(1, width)
		value = value or ""
		cur = max(0, min(len(value), getattr(self, "cur", len(value))))
		if len(value) <= width:
			start = 0
			shown = value.ljust(width)
			vis_cur = cur
		else:
			start = max(0, cur - width + 1)
			if cur < width:
				start = 0
			shown = value[start: start + width]
			if len(shown) < width:
				shown = shown.ljust(width)
			vis_cur = cur - start
		addclip(stdscr, y, x, shown, mark(self.focus == key))
		self.add_hit(y, x, 1, width, key)
		self._field_geom[key] = (y, x, width)
		if self.focus == key:
			self._cursor = (y, min(x + vis_cur, x + width - 1))
		return x + width

	def _label_width(self) -> int:
		labels = (
			"Source", "Target", "Case * (-C)", "Evidence * (-E)",
			"Examiner * (-e)", "Description * (-D)", "Notes (-N)",
			"Compression (-c)", "Jobs (-j)", "Segment (-S)", "Retries (-r)",
			"Media (-m)", "Sectors at once (-b)", "Sector size (-P)",
		)
		return max(len(s) for s in labels)

	def _draw_bottom(self, stdscr, y: int, width: int) -> None:
		on = bool(self.blckd and self.blckd.is_alive())
		items = (
			("wb", btn("Writeblocker on" if on else "Writeblocker off")),
			("help", btn("Help")),
			("quit", btn("Quit")),
		)
		right = line_limit(stdscr, y)
		placed = pack_right(list(items), right, gap=1)
		left = placed[0][0] if placed else right
		hint = self.msg or "Arrows  Tab  Shift+Tab  Enter  a acquire  v verify  b blckd  r refresh"
		gap = 2
		if left - gap > 1:
			addclip(stdscr, y, 1, hint[: left - gap - 1], mark(self.msg_err))
		for x, key, lab in placed:
			self._put_btn(stdscr, y, x, key, lab)

	def _disk_layout(self, height: int) -> tuple[bool, int]:
		"""Rows for the disk list. When clipped, the last inner row is the scroll buttons."""
		inner = max(1, height - 2)
		clipped = len(self.disks) > inner and inner >= 2
		view = max(1, inner - 1) if clipped else inner
		return clipped, view

	def scroll_disks(self, step: int) -> None:
		"""Page the disk list. Selection stays in the visible window."""
		view = max(1, getattr(self, "_disk_view_rows", 1))
		if step == 0:
			step = view
		prev = self.sel
		self.move_disks(step)
		n = max(0, len(self.disks) - 1)
		if self.sel == prev and step < 0 and self.sel == 0:
			self.set_msg("Top of disk list")
		elif self.sel == prev and step > 0 and self.sel >= n:
			self.set_msg("End of disk list")

	def _draw_disks(self, stdscr, y: int, x: int, height: int, width: int) -> None:
		self.disk_rect = (y, x, height, width)
		clipped, view = self._disk_layout(height)
		self._disk_clipped = clipped
		self._disk_view_rows = view
		if self.focus in SCROLL_KEYS and not clipped:
			self.focus = "disks"
		self.add_hit(y, x, height, width, "disks")
		addclip(stdscr, y, x + 1, "Disks and volumes", mark(self.focus == "disks"))
		ref = btn("Refresh")
		ref_x = max(x + 20, line_limit(stdscr, y) - len(ref))
		self._put_btn(stdscr, y, ref_x, "refresh", ref)
		inner_w = max(8, width - 2)
		cols = self._disk_cols(inner_w, access=True)
		hdr = self._fmt_disk_row(
			{"path": Path("Device"), "size": "Size", "type": "Type",
			 "fstype": "FS", "label_model": "Label / model", "mount": "Mount",
			 "indent": False},
			cols, header=True,
		)
		addclip(stdscr, y + 1, x + 1, hdr)
		if self.sel < self.top:
			self.top = self.sel
		if self.sel >= self.top + view:
			self.top = max(0, self.sel - view + 1)
		for i, row in enumerate(self.disks[self.top: self.top + view]):
			idx = self.top + i
			if row.get("next"):
				line = NEXT_LABEL
			else:
				line = self._fmt_disk_row(row, cols)
			addclip(stdscr, y + 2 + i, x + 1, line, mark(idx == self.sel and self.focus == "disks"))
			self.add_hit(y + 2 + i, x + 1, 1, max(1, width - 2), ("disk", idx))
		if clipped:
			items = (
				("scroll_up", btn(SCROLL_UP_LABEL, SCROLL_INNER)),
				("scroll_down", btn(SCROLL_DOWN_LABEL, SCROLL_INNER)),
			)
			for xx, bkey, blab in pack_center(list(items), x + 1, inner_w, gap=1):
				self._put_btn(stdscr, y + height - 1, xx, bkey, blab)

	def _disk_cols(self, inner_w: int, access: bool = False) -> dict[str, int]:
		w_size, w_type, w_fs = 10, 6, 7
		w_acc = 6 if access else 0
		extra = (w_acc + 1) if w_acc else 0
		rest = max(20, inner_w - w_size - w_type - w_fs - extra - 4)
		w_dev = max(12, rest * 28 // 100)
		w_lab = max(10, rest * 42 // 100)
		w_mnt = max(6, rest - w_dev - w_lab)
		cols = {"dev": w_dev, "size": w_size, "type": w_type, "fs": w_fs, "lab": w_lab, "mnt": w_mnt}
		if w_acc:
			cols["acc"] = w_acc
		return cols

	def _fmt_disk_row(self, row: dict, cols: dict[str, int], header: bool = False) -> str:
		dev = "Device" if header else str(row["path"])
		if not header and row.get("indent"):
			dev = "  " + Path(row["path"]).name
		parts = (
			dev[: cols["dev"]].ljust(cols["dev"]),
			str(row.get("size") or "")[: cols["size"]].ljust(cols["size"]),
			str(row.get("type") or "")[: cols["type"]].ljust(cols["type"]),
			str(row.get("fstype") or "")[: cols["fs"]].ljust(cols["fs"]),
			str(row.get("label_model") or "")[: cols["lab"]].ljust(cols["lab"]),
			str(row.get("mount") or "")[: cols["mnt"]].ljust(cols["mnt"]),
		)
		if cols.get("acc"):
			acc = "Access" if header else ("RO" if row.get("ro") else "RW")
			parts = parts + (acc[: cols["acc"]].ljust(cols["acc"]),)
		return " ".join(parts)

	def _draw_options(self, stdscr, y: int, x: int, height: int, width: int) -> None:
		inner_x = x + 1
		inner_w = max(8, width - 2)
		lab_w = self._label_width()
		x_val = inner_x + lab_w + 2
		rows = self._option_rows()
		view_h = max(1, height)
		focus_y = 0
		for ry, kind, key, label, _b, _c in rows:
			if key == self.focus:
				focus_y = ry
				break
			if kind == "btns" and any(k == self.focus for k, _lab in (label or ())):
				focus_y = ry
				break
		off = 0
		if focus_y >= view_h:
			off = focus_y - view_h + 1
		for ry, kind, key, label, value, extra in rows:
			yy = y + ry - off
			if yy < y or yy >= y + height:
				continue
			if kind == "field":
				addclip(stdscr, yy, inner_x, label.ljust(lab_w))
				self.add_hit(yy, inner_x, 1, lab_w, key)
				addclip(stdscr, yy, inner_x + lab_w, ": ")
				val_w = max(1, line_limit(stdscr, yy) - x_val)
				self._put_field(stdscr, yy, x_val, val_w, key, value)
			elif kind == "btns":
				for xx, bkey, blab in pack_center(list(label), inner_x, inner_w, gap=1):
					self._put_btn(stdscr, yy, xx, bkey, blab)

	def _options_height(self) -> int:
		rows = self._option_rows()
		return max((ry for ry, *_ in rows), default=0) + 1

	def _option_rows(self) -> list[tuple]:
		f = self.fields
		return [
			(0, "field", "source", "Source", f["source"], None),
			(1, "field", "target", "Target", f["target"], None),
			(2, "field", "case", "Case * (-C)", f["case"], None),
			(3, "field", "evidence", "Evidence * (-E)", f["evidence"], None),
			(4, "field", "examiner", "Examiner * (-e)", f["examiner"], None),
			(5, "field", "desc", "Description * (-D)", f["desc"], None),
			(6, "field", "notes", "Notes (-N)", f["notes"], None),
			(7, "field", "compression", "Compression (-c)", f["compression"], None),
			(8, "field", "jobs", "Jobs (-j)", f["jobs"], None),
			(9, "field", "segment", "Segment (-S)", f["segment"], None),
			(10, "field", "retries", "Retries (-r)", f["retries"], None),
			(11, "field", "media", "Media (-m)", f["media"], None),
			(12, "field", "spc", "Sectors at once (-b)", f["spc"], None),
			(13, "field", "bps", "Sector size (-P)", f["bps"], None),
			(14, "blank", "", None, None, None),
			(15, "btns", "acq", (
				("acq", btn("Make EWF")),
				("acqver", btn("Make and check EWF")),
				("ver", btn("Check EWF")),
				("blk", btn("Blockdevs R/W")),
			), None, None),
			(16, "blank", "", None, None, None),
		]

	def _focus_keys(self) -> list[str]:
		skip = set()
		if not getattr(self, "_disk_clipped", False):
			skip.update(SCROLL_KEYS)
		return [k for k in FOCUS_ORDER if k not in skip]

	def cycle_focus(self, step: int) -> None:
		keys = self._focus_keys()
		try:
			i = keys.index(self.focus)
		except ValueError:
			i = 0
		self.focus = keys[(i + step) % len(keys)]
		self._on_focus()

	def focus_item(self, key: str) -> None:
		keys = self._focus_keys()
		if key not in keys:
			key = "source" if key in SCROLL_KEYS else key
			if key not in keys:
				key = keys[0] if keys else "source"
		self.focus = key
		self._on_focus()

	def _on_focus(self) -> None:
		if self.focus in TEXT_KEYS:
			self.cur = len(self.fields.get(self.focus) or "")
			self._tab_matches = []

	def move_disks(self, step: int) -> None:
		if not self.disks:
			return
		self.sel = max(0, min(len(self.disks) - 1, self.sel + step))
		self.apply_disk_to_source()

	def combo_step(self, step: int) -> bool:
		key = self.focus
		table = {
			"compression": COMP_CHOICES,
			"jobs": JOBS_CHOICES,
			"segment": SEG_CHOICES,
			"retries": RETRY_CHOICES,
			"media": MEDIA_CHOICES,
			"spc": SPC_CHOICES,
			"bps": BPS_CHOICES,
		}
		if key not in table:
			return False
		cur = self.fields[key]
		if key == "compression":
			cur = compression_choice(cur)
		self.fields[key] = cycle_value(cur, table[key], step)
		return True

	def activate(self, stdscr) -> bool:
		f = self.focus
		if f == "disks":
			self.apply_disk_to_source()
			self.set_msg("Source %s" % self.fields["source"])
			return False
		if f == "refresh":
			self.refresh_disks()
		elif f == "scroll_up":
			self.scroll_disks(-max(1, self._disk_view_rows))
		elif f == "scroll_down":
			self.scroll_disks(max(1, self._disk_view_rows))
		elif f in TEXT_KEYS:
			if f == "target":
				self.commit_target(stdscr)
		elif f in COMBO_KEYS:
			self.combo_step(1)
		elif f == "wb":
			self.toggle_blckd(stdscr)
		elif f == "acq":
			self.do_acquire(stdscr, verify_after=False)
		elif f == "acqver":
			self.do_acquire(stdscr, verify_after=True)
		elif f == "ver":
			self.do_verify(stdscr)
		elif f == "blk":
			if not CoreUtils.i_am_root():
				if not self.ensure_cu(stdscr, sudo=True):
					self.set_msg("Need sudo to toggle block device access", True)
					return False
			elif self.cu is None:
				self.cu = CoreUtils(sudo=False)
			modal_blockdevs_rw(stdscr, self)
			self.refresh_disks(msg=False)
		elif f == "help":
			modal_help(stdscr, "Help", HELP_BODY)
		elif f == "quit":
			return True
		return False

	def require_source(self, stdscr) -> str:
		source = (self.fields["source"] or "").strip()
		if is_next_source(source):
			return source
		if not source:
			self.set_msg("Select a source file or block device", True)
			self.focus = "source"
			self.cur = 0
			return ""
		p = Path(source).expanduser()
		try:
			ok = p.is_block_device() or (p.is_file() and not p.is_dir())
		except OSError:
			ok = False
		if not ok:
			self.set_msg("Source must be an existing file or block device", True)
			self.focus = "source"
			self.cur = len(source)
			return ""
		return str(p)

	def wait_next_source(self, stdscr) -> str:
		wb = bool(self.blckd and self.blckd.is_alive())
		picked = wait_source_device(stdscr, title="SOURCE", writeblock_on=wb)
		if not picked:
			self.set_msg("No source selected")
			return ""
		self.apply_path_to_source(picked)
		self.set_msg("Source %s" % picked)
		return str(picked)

	def require_acquire_fields(self) -> bool:
		if not self.fields["case"].strip():
			self.fields["case"] = case_from_target_dir(
				self.fields.get("target") or cwd_target()
			)
		if not self.fields["case"].strip():
			self.set_msg("Case number required (-C or target directory name)", True)
			self.focus = "case"
			return False
		if not self.fields["evidence"].strip():
			self.set_msg("Evidence number required", True)
			self.focus = "evidence"
			return False
		if not self.fields["examiner"].strip():
			self.set_msg("Examiner required", True)
			self.focus = "examiner"
			return False
		if not self.fields["desc"].strip():
			self.set_msg("Description required", True)
			self.focus = "desc"
			return False
		if not self.fields["target"].strip():
			self.set_msg("Target required", True)
			self.focus = "target"
			return False
		return True

	def do_acquire(self, stdscr, verify_after: bool) -> None:
		if self.cu is None:
			self.cu = CoreUtils(sudo=False)
		if not find_tool("mkewf"):
			self.set_msg("mkewf not found", True)
			return
		next_src = is_next_source(self.fields.get("source"))
		if not next_src:
			source = self.require_source(stdscr)
			if not source:
				return
		if not self.resolve_target(stdscr):
			return
		if not self.require_acquire_fields():
			return
		if next_src:
			source = self.wait_next_source(stdscr)
			if not source:
				return
		if not self.ensure_source_access(stdscr, source):
			return
		dest = Path(self.fields["target"]).expanduser()
		self.persist_settings()
		self.mount = None
		dest_path = dest
		if dest_path.exists() and dest_path.is_dir():
			target_dir, target_file = dest_path, None
		elif dest_path.exists() and dest_path.is_block_device():
			mps = tuple(self.cu.get_mountpoints_of(dest_path))
			if mps:
				target_dir, target_file = mps[0], None
			else:
				if not CoreUtils.i_am_root():
					if not self.ensure_cu(stdscr, sudo=True):
						self.set_msg("Need sudo to mount the destination", True)
						return
				if self.cu.is_ro(dest_path):
					if modal_choice(
						stdscr, "Read-only",
						f"{dest_path} is read-only.\nMount read-write? This may set the parent rw.",
						("Yes", "No"),
					) != "Yes":
						return
					rw = "force"
				else:
					rw = True
				try:
					self.mount = Mount(dest_path, self.cu, rw=rw)
					target_dir, target_file = self.mount.mnt, None
				except Exception as e:
					self.set_msg(str(e), True)
					return
		else:
			if dest_path.suffix.lower() in (".e01", ".e02", ".ex01"):
				dest_path = dest_path.with_suffix("")
			parent = dest_path.parent
			if not EWFImager.check_destination(parent if parent != Path(".") else dest_path):
				self.set_msg("Refusing that destination path", True)
				return
			try:
				parent.mkdir(parents=True, exist_ok=True)
			except Exception as e:
				self.set_msg(str(e), True)
				return
			target_dir, target_file = None, dest_path
		try:
			imager = EWFImager(
				source,
				case_number=self.fields["case"].strip(),
				evidence_number=self.fields["evidence"].strip(),
				description=self.fields["desc"].strip(),
				examiner_name=self.fields["examiner"].strip(),
				notes=self.fields["notes"].strip(),
				media_type=self.fields["media"],
				segment_size=self.fields["segment"],
				compression=compression_arg(self.fields["compression"]),
				jobs=jobs_store(self.fields["jobs"]),
				target_file=target_file,
				target_dir=target_dir,
				config=self.config,
				coreutils=self.cu,
			)
			imager.start_log()
			acq_rc = run_lines(
				stdscr, "Acquiring (mkewf)...", imager.acquire(), imager,
				"Are you sure you want to abort the acquisition?",
				auto_continue=bool(verify_after),
			)
			if verify_after and acq_rc == 0 and find_tool("chckewf"):
				imager.close_log()
				run_lines(
					stdscr, "Verifying (chckewf)...", imager.verify(write_report=True), imager,
					"Are you sure you want to abort the verification?",
				)
			try:
				imager.write_infos()
			finally:
				imager.close_log()
				imager.own_output()
			self.fields["target"] = str(imager.target_file)
		except TuiQuit:
			raise
		except Exception as e:
			self.set_msg(str(e), True)
			return
		if self.mount:
			if modal_choice(stdscr, "Unmount", f"Unmount {self.mount.dev}?", ("Yes", "No")) == "Yes":
				try:
					self.mount.umount()
					self.mount = None
				except Exception as e:
					self.set_msg(str(e), True)
		self.set_msg("Acquisition finished")

	def do_verify(self, stdscr) -> None:
		if self.cu is None:
			self.cu = CoreUtils(sudo=False)
		if not find_tool("chckewf"):
			self.set_msg("chckewf not found", True)
			return
		target = (self.fields["target"] or "").strip()
		p = Path(target).expanduser() if target else None
		if target and looks_like_e01(target):
			pass
		elif p is not None and p.is_file():
			pass
		else:
			self.set_msg("Type an image path in Target", True)
			self.focus = "target"
			self.cur = len(self.fields.get("target") or "")
			return
		try:
			insp = EWFInspector(
				target,
				write_report=True,
				jobs=jobs_store(self.fields["jobs"]),
				config=self.config,
				coreutils=self.cu,
			)
			insp.start_log()
			run_lines(
				stdscr, "Verifying (chckewf)...", insp.verify(), insp,
				"Are you sure you want to abort the verification?",
			)
			insp.close_log()
			insp.own_output()
		except TuiQuit:
			raise
		except Exception as e:
			self.set_msg(str(e), True)
			return
		self.set_msg("Verification finished")


def main_loop(stdscr, app: App) -> None:
	curses.curs_set(0)
	try:
		curses.raw()
	except curses.error:
		pass
	try:
		if hasattr(stdscr, "encoding"):
			stdscr.encoding = "utf-8"
	except (AttributeError, TypeError, curses.error):
		pass
	stdscr.keypad(True)
	stdscr.timeout(200)
	mouse_enable(stdscr)
	old_int = signal.signal(signal.SIGINT, _on_sigint)
	try:
		old_term = signal.signal(signal.SIGTERM, _on_sigterm)
	except Exception:
		old_term = None
	old_hup = None
	if hasattr(signal, "SIGHUP"):
		try:
			old_hup = signal.signal(signal.SIGHUP, _on_sigterm)
		except Exception:
			old_hup = None
	try:
		app.ensure_cu(stdscr, sudo=False)
		app.init_blckd(stdscr)
		_main_keys(stdscr, app)
	except (KeyboardInterrupt, TuiQuit):
		pass
	finally:
		try:
			app.persist_settings()
		except Exception:
			pass
		stop_blckd(app)
		try:
			signal.signal(signal.SIGINT, old_int)
		except Exception:
			pass
		if old_term is not None:
			try:
				signal.signal(signal.SIGTERM, old_term)
			except Exception:
				pass
		if old_hup is not None:
			try:
				signal.signal(signal.SIGHUP, old_hup)
			except Exception:
				pass


def _main_keys(stdscr, app: App) -> None:
	try:
		_main_keys_loop(stdscr, app)
	except TuiQuit:
		return


def _main_keys_loop(stdscr, app: App) -> None:
	while True:
		h, w = stdscr.getmaxyx()
		if w < MIN_W or h < MIN_H:
			stdscr.erase()
			addclip(stdscr, 0, 1, "Terminal too small (need %dx%d). Esc/Ctrl+C quits." % (MIN_W, MIN_H))
			stdscr.noutrefresh()
			curses.doupdate()
			ch = stdscr.getch()
			if ch == ord("q") or is_exit_key(ch):
				if ch == ord("q") or request_quit(stdscr):
					break
			continue
		app.draw(stdscr)
		ch = stdscr.getch()
		leaving = is_exit_key(None if ch in (curses.ERR, curses.KEY_RESIZE) else ch)
		if ch in (curses.ERR, curses.KEY_RESIZE) and not leaving:
			continue
		if leaving:
			if request_quit(stdscr):
				raise TuiQuit
			continue
		ev = mouse_event(ch)
		if ev:
			kind, my, mx, step = ev
			if kind == "wheel":
				app.handle_wheel(my, mx, step)
			elif kind in ("click", "double"):
				if app.handle_click(stdscr, my, mx):
					if modal_choice(stdscr, "FallbackImager", "Quit?", ("Yes", "No"), interrupt_as="Yes") == "Yes":
						break
			continue
		if ch == 9:
			if not app.handle_tab():
				app.cycle_focus(1)
			continue
		if ch == getattr(curses, "KEY_BTAB", -2):
			app.cycle_focus(-1)
			continue
		if app.handle_text_key(stdscr, ch):
			continue
		if app.focus in COMBO_KEYS and ch in (curses.KEY_LEFT, curses.KEY_RIGHT):
			app.combo_step(-1 if ch == curses.KEY_LEFT else 1)
			continue
		if ch in (ord("q"),):
			if modal_choice(stdscr, "FallbackImager", "Quit?", ("Yes", "No"), interrupt_as="Yes") == "Yes":
				break
			continue
		if ch in (ord("h"),):
			modal_help(stdscr, "Help", HELP_BODY)
			continue
		if ch in (10, 13, curses.KEY_ENTER):
			if app.activate(stdscr):
				if modal_choice(stdscr, "FallbackImager", "Quit?", ("Yes", "No"), interrupt_as="Yes") == "Yes":
					break
			continue
		if ch == ord("a"):
			app.do_acquire(stdscr, verify_after=False)
			continue
		if ch == ord("v"):
			app.do_verify(stdscr)
			continue
		if ch == ord("b"):
			app.toggle_blckd(stdscr)
			continue
		if ch == ord("r"):
			app.refresh_disks()
			continue
		if app.focus == "disks":
			last = max(0, len(app.disks) - 1)
			if ch in (curses.KEY_UP, ord("k")):
				if app.sel <= 0:
					app.cycle_focus(-1)
				else:
					app.move_disks(-1)
			elif ch in (curses.KEY_DOWN, ord("j")):
				if not app.disks or app.sel >= last:
					if app._disk_clipped:
						app.focus_item("scroll_up")
					else:
						app.focus_item("source")
				else:
					app.move_disks(1)
			elif ch == curses.KEY_PPAGE:
				if app.sel <= 0:
					app.cycle_focus(-1)
				else:
					app.scroll_disks(-max(1, app._disk_view_rows))
			elif ch == curses.KEY_NPAGE:
				if not app.disks or app.sel >= last:
					if app._disk_clipped:
						app.focus_item("scroll_down")
					else:
						app.focus_item("source")
				else:
					app.scroll_disks(max(1, app._disk_view_rows))
			elif ch == curses.KEY_RIGHT:
				app.focus_item("source")
			elif ch == curses.KEY_LEFT:
				app.cycle_focus(-1)
			continue
		if app.focus in SCROLL_KEYS:
			if ch in (curses.KEY_UP, ord("k")):
				if app.focus == "scroll_down":
					app.focus_item("scroll_up")
				else:
					app.focus_item("disks")
			elif ch in (curses.KEY_DOWN, ord("j")):
				if app.focus == "scroll_up":
					app.focus_item("scroll_down")
				else:
					app.focus_item("source")
			elif ch in (curses.KEY_LEFT,):
				if app.focus == "scroll_down":
					app.focus_item("scroll_up")
				else:
					app.focus_item("refresh")
			elif ch in (curses.KEY_RIGHT,):
				if app.focus == "scroll_up":
					app.focus_item("scroll_down")
				else:
					app.focus_item("source")
			elif ch == curses.KEY_PPAGE:
				app.scroll_disks(-max(1, app._disk_view_rows))
			elif ch == curses.KEY_NPAGE:
				app.scroll_disks(max(1, app._disk_view_rows))
			continue
		if ch in (curses.KEY_LEFT, curses.KEY_UP):
			app.cycle_focus(-1)
		elif ch in (curses.KEY_RIGHT, curses.KEY_DOWN):
			app.cycle_focus(1)


def _ensure_term() -> None:
	if os.environ.get("TERM"):
		return
	display = os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")
	try:
		tty = os.ttyname(sys.stdin.fileno())
	except OSError:
		tty = ""
	if not display and tty.startswith("/dev/tty"):
		os.environ["TERM"] = "linux"
	else:
		os.environ["TERM"] = "xterm"


def _ensure_utf8_locale() -> None:
	if not any(os.environ.get(k) for k in ("LC_ALL", "LC_CTYPE", "LANG")):
		os.environ["LC_CTYPE"] = "C.UTF-8"
	for loc in ("", "C.UTF-8", "en_US.UTF-8"):
		try:
			locale.setlocale(locale.LC_ALL, loc)
		except locale.Error:
			continue
		enc = (locale.getpreferredencoding(False) or "").lower()
		if loc == "" and enc not in ("utf-8", "utf8"):
			continue
		return
	try:
		locale.setlocale(locale.LC_ALL, "C")
	except locale.Error:
		pass


def run_tui(config: Config | None = None, title: str | None = None, args=None) -> int:
	if curses is None:
		print(
			"Need the curses module. On Debian stable: sudo apt install python3 python3-curses",
			file=sys.stderr,
		)
		return 1
	_ensure_term()
	_ensure_utf8_locale()
	if not sys.stdin.isatty() or not sys.stdout.isatty():
		print("FallbackImager TUI needs a terminal (local, SSH, or a tty).", file=sys.stderr)
		return 1
	app = App(config or Config(), title)
	if args is not None:
		app.apply_cli_args(args)
	atexit.register(stop_blckd, app)
	try:
		curses.wrapper(lambda stdscr: main_loop(stdscr, app))
	except KeyboardInterrupt:
		pass
	except SystemExit:
		stop_blckd(app)
		raise
	except curses.error as e:
		print("TUI failed (%s). Check TERM and that the session is a tty." % e, file=sys.stderr)
		return 1
	finally:
		stop_blckd(app)
	return 0
