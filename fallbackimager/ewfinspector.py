#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from argparse import ArgumentParser
from pathlib import Path
from sys import exit
from utils.ewf import EWFInspector

if __name__ == "__main__":
	arg_parser = ArgumentParser(description="CLI for EWFInspector")
	arg_parser.add_argument("-l", "--log", type=Path,
		help="Write infos to log file", metavar="FILE"
	)
	arg_parser.add_argument("target", nargs=1, type=Path,
			help="First E01/EWF file of image",
			metavar="FILE"
		)
	args = arg_parser.parse_args()
	inspector = EWFInspector(args.target[0], log=args.log)
	inspector.start_log()
	try:
		inspector.ewfverify()
	except Exceptions as e:
		imager.log(f"{type(e).__name__}: {e}")
	else:
		try:
			inspector.ewfinfo()
		except Exceptions as e:
			imager.log(f"{type(e).__name__}: {e}")
	inspector.close_log()
	exit(0)
