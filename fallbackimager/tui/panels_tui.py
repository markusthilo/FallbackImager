#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Compatibility wrapper. The Linux TUI is curses (tui.app), not Textual."""

from tui.app import run_tui as run


class PanelsScreen:
	def __init__(self, config=None, title=None):
		self._config = config
		self._title = title

	def run(self):
		return run(self._config, self._title)
