#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from argparse import ArgumentParser
from pathlib import Path
from sys import exit
from utils.ewf import EWFVerify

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
	inspector = EWFInspector(args.target, log=args.log, destination=args.destination)
	inspector.start_log()
	inspector.ewfverify()
	inspector.ewfinfo()
	inspector.close_log()
	exit(0)
