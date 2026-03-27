#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from argparse import ArgumentParser
from pathlib import Path
from sys import exit
from utils.ewf import EWFInspector
from utils.config import Config

if __name__ == "__main__":
	arg_parser = ArgumentParser(description="CLI for EWFInspector")
	arg_parser.add_argument("-c", "--config", type=Path, help="Path to config file", metavar="FILE")
	arg_parser.add_argument("-l", "--log", type=Path, help="Write infos to log file", metavar="FILE")
	arg_parser.add_argument("target", nargs=1, type=Path,
			help="First E01/EWF file of image",
			metavar="FILE"
		)
	args = arg_parser.parse_args()
	inspector = EWFInspector(args.target[0], config=Config(args.config), log=args.log)
	inspector.start_log()
	for line in inspector.ewfinfo():
		print(line)
	stderr = inspector.sterr
	for line in inspector.ewfverify():
		print(line)
	stderr += inspector.sterr
	if stderr:
		raise ChildProcessError(inspector.sterr)
	

	try:
		inspector.ewfinfo()
	except Exception as e:
		inspector.log(f"{type(e).__name__}: {e}")
	try:
		inspector.ewfverify()
	except Exception as e:
		inspector.log(f"{type(e).__name__}: {e}")
	inspector.close_log()
	exit(0)
