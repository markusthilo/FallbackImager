#!/usr/bin/env python3
# -*- coding: utf-8 -*-

__author__ = "Markus Thilo"
__license__ = "MIT"
__email__ = "markus.thilo@proton.me"
__description__ = "Linux TUI for mkewf / chckewf / blckd"

import sys

if sys.version_info < (3, 11):
	raise SystemExit("FallbackImager needs Python 3.11 or newer (Debian stable: python3 / 3.13).")

from argparse import ArgumentParser
from pathlib import Path
from __version__ import __version__
from utils.config import Config
from tui.app import run_tui

if __name__ == "__main__":
	title = f"FallbackImager v{__version__}: {__description__}, {__license__}"
	arg_parser = ArgumentParser(
		description=title,
		epilog=(
			"Linux TUI for EnCase 6 EWF/E01. Uses mkewf, chckewf and blckd. "
			"Does not use libewf. Every acquire/verify writes the tool binary, "
			"C source and LICENSE into <target>.progs.zip. See README.md."
		),
	)
	arg_parser.add_argument("-c", "--config", type=Path, help="Path to config.toml (default: ~/.config/fallbackimager/config.toml)", metavar="FILE")
	args = arg_parser.parse_args()
	try:
		raise SystemExit(run_tui(Config(args.config), title=title))
	except KeyboardInterrupt:
		raise SystemExit(0)
