#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from argparse import ArgumentParser
from pathlib import Path
from sys import exit
from utils.ewf import EWFVerify

if __name__ == "__main__":
	arg_parser = ArgumentParser(description="CLI for EWFInspector")
	arg_parser.add_argument("-d", "--destination", type=Path, required=True,
		help="Set the destination directory, parent of the directory containing the target file(s)", metavar="DIRECTORY"
	)
	arg_parser.add_argument("target", nargs=1, type=Path,
			help="The source file(s), device, partition or anything else that works with ewfacquire",
			metavar="FILE"
		)
	args = arg_parser.parse_args()
	inspector = EWFInspector(args.target, destination=args.destination)
	inspector.start.log()
	inspector.ewfverify()
	inspector.close_log()
	inspector.write_json()
	exit(0)
