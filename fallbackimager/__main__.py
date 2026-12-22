#!/usr/bin/env python3
# -*- coding: utf-8 -*-

__author__ = "Markus Thilo"
__license__ = "MIT"
__email__ = "markus.thilo@proton.me"
__description__ = "Frontend for mkewf, chckewf and blckd"

import sys

if sys.version_info < (3, 13):
	raise SystemExit("FallbackImager needs Python 3.13 or newer (Debian stable).")

from argparse import ArgumentParser, RawDescriptionHelpFormatter
from pathlib import Path
from __version__ import __version__
from utils.config import Config
from utils.cli import CliJob, coerce_imaging_args
from utils.interfaces import install_blckd_cleanup, stop_all_blckd
from utils.tui import run_tui

if __name__ == "__main__":
	banner = (
		" _____     _ _ _                _    ___\n"
		"|  ___|_ _| | | |__   __ _  ___| | _|_ _|_ __ ___   __ _  __ _  ___ _ __\n"
		"| |_ / _` | | | '_ \\ / _` |/ __| |/ /| || '_ ` _ \\ / _` |/ _` |/ _ \\ '__|\n"
		"|  _| (_| | | | |_) | (_| | (__|   < | || | | | | | (_| | (_| |  __/ |\n"
		"|_|  \\__,_|_|_|_.__/ \\__,_|\\___|_|\\_\\___|_| |_| |_|\\__,_|\\__, |\\___|_|\n"
		"                                                         |___/"
	)
	title = f"{banner}\nv{__version__}: {__description__}"
	tui_title = f"FallbackImager v{__version__}: {__description__}"
	arg_parser = ArgumentParser(
		description=title,
		formatter_class=RawDescriptionHelpFormatter,
		epilog=(
			"Without -m/--mkewf or -k/--chckewf the Linux TUI starts. Other\n"
			"flags prefill the main screen.\n"
			"\n"
			"-m / --mkewf runs mkewf without the TUI. -k / --chckewf runs\n"
			"chckewf without the TUI. Both together run mkewf first, then\n"
			"chckewf. --mkewf needs -D / --description and -E /\n"
			"--evidence_number. -C / --case_number is the case number; if\n"
			"omitted, the target directory name is used. If neither yields\n"
			"a name, mkewf is not started. -e / --examiner_name defaults to\n"
			"the login name in uppercase. Notes (-N) are optional.\n"
			"\n"
			"-t / --target is the TUI Target field: a directory, a file path\n"
			"without .E01, or a destination block device. If omitted, the\n"
			"current directory is used. If -t does not exist and -C is\n"
			"omitted, that path is created as the case directory.\n"
			"SOURCE is the last positional argument. If it is omitted, blckd\n"
			"starts, you plug in a source drive, then select it from the\n"
			"list (Up/Down, Enter). If SOURCE is given, it is a block device\n"
			"or a file.\n"
			"\n"
			"Media type is --media_type (short -m is --mkewf). Config is\n"
			"--config only (not -c). -c is compression.\n"
			"\n"
			"Linux TUI for EnCase 6 EWF/E01. Uses mkewf, chckewf and blckd.\n"
			"Does not use libewf. mkewf writes <target>.txt and, on success,\n"
			"<target>.json. chckewf appends the verify log to those files, or\n"
			"creates them if missing. Every acquire/verify writes the tool binary,\n"
			"C source and LICENSE into <target>.progs.zip. See man\n"
			"fallbackimager, README.md, DISCLAIMER and LICENSE.\n"
			"\n"
			"Disclaimer:\n"
			"Stable release. Provided AS IS, without warranty of any kind.\n"
			"Use at your own risk. No liability for data loss, evidence issues,\n"
			"or other damages, except where United States or European Union law\n"
			"does not allow that limit. You are responsible for lawful use,\n"
			"validation, and chain of custody. Software write-blocking is not a\n"
			"hardware write-blocker.\n"
			"\n"
			"Copyright (c) 2026 Markus Thilo\n"
			"MIT License"
		),
	)
	arg_parser.add_argument(
		"-m", "--mkewf",
		action="store_true",
		help="Run mkewf without the TUI",
	)
	arg_parser.add_argument(
		"-k", "--chckewf",
		action="store_true",
		help="Run chckewf without the TUI",
	)
	arg_parser.add_argument(
		"--config",
		type=Path,
		help="Path to config.toml (default: ~/.config/fallbackimager, then /etc/fallbackimager, then the source tree)",
		metavar="FILE",
	)
	arg_parser.add_argument(
		"-C", "--case_number",
		type=str,
		help="Case number (default: name of the target directory; required if that name is empty)",
		metavar="STRING",
	)
	arg_parser.add_argument(
		"-E", "--evidence_number",
		type=str,
		help="Evidence number (required for --mkewf)",
		metavar="STRING",
	)
	arg_parser.add_argument(
		"-e", "--examiner_name",
		type=str,
		help="Examiner name in the EWF header (default: login name in uppercase)",
		metavar="STRING",
	)
	arg_parser.add_argument(
		"-D", "--description",
		type=str,
		help="Description in the EWF header (required for --mkewf)",
		metavar="STRING",
	)
	arg_parser.add_argument(
		"-N", "--notes",
		type=str,
		help="Notes in the EWF header",
		metavar="STRING",
	)
	arg_parser.add_argument(
		"-c", "--compression",
		type=str,
		help="libdeflate 0-12: 0=none, 1=fastest, 2-5=fast, 6=default, 7-9=high, 10-12=ultra/slowest",
		metavar="LEVEL",
	)
	arg_parser.add_argument(
		"-j", "--jobs",
		type=str,
		help="Worker threads: N, auto/0, or /n (CPU threads / n)",
		metavar="JOBS",
	)
	arg_parser.add_argument(
		"-S", "--segment_size", "--segement_size",
		type=str,
		help="E01 segment size: /n, 1GiB, 2GiB, 4GiB, ...",
		metavar="SIZE",
	)
	arg_parser.add_argument(
		"-r", "--retries",
		type=str,
		help="Read retries after a source error (default from config)",
		metavar="N",
	)
	arg_parser.add_argument(
		"--media_type",
		type=str,
		choices=("fixed", "removable", "optical", "memory"),
		help="Media type in the EWF header (mkewf -m). Default: fixed. Short -m is --mkewf.",
		metavar="TYPE",
	)
	arg_parser.add_argument(
		"-t", "--target",
		type=Path,
		help="Target: directory, file path without .E01, or destination block device (default: current directory)",
		metavar="PATH",
	)
	arg_parser.add_argument(
		"-P", "--sector_size",
		type=str,
		help="Bytes per sector (0, 512, 1024, 2048, 4096). 0 omits -P",
		metavar="BYTES",
	)
	arg_parser.add_argument(
		"-b", "--sectors_at_once",
		type=str,
		help="Sectors per compressed chunk (16..32768, powers of two)",
		metavar="N",
	)
	arg_parser.add_argument(
		"source",
		nargs="?",
		type=Path,
		help="Source block device or file. If omitted, wait for a newly plugged source drive",
		metavar="SOURCE",
	)
	args = arg_parser.parse_args()
	install_blckd_cleanup()
	try:
		if args.mkewf or args.chckewf:
			print(title, flush=True)
			print(flush=True)
		coerce_imaging_args(args)
		config = Config(args.config)
		if args.mkewf or args.chckewf:
			raise SystemExit(CliJob(config, args).run())
		raise SystemExit(run_tui(config, title=tui_title, args=args))
	except KeyboardInterrupt:
		raise SystemExit(0)
	finally:
		stop_all_blckd()
