#!/usr/bin/env python3
# -*- coding: utf-8 -*-

__author__ = "Markus Thilo"
__license__ = "GPL-3"
__email__ = "markus.thilo@proton.me"
__description__ = "TUI and tools around ewfacquire"

from argparse import ArgumentParser
from pathlib import Path
from __version__ import __version__
from utils.config import Config
from tui.panels_tui import PanelsScreen

if __name__ == "__main__":	# start here
	title = f"FallbackImager v{__version__}: {__description__}, {__license__}"
	arg_parser = ArgumentParser(description=title)
	arg_parser.add_argument('-c', '--config', type=Path,
			help='Path to config file', metavar='FILE'
	)
	args = arg_parser.parse_args()
	screen = PanelsScreen(Config(args.config), title=title)
	screen.run()
