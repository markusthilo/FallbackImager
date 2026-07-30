#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from argparse import ArgumentParser
from pathlib import Path
from termcolor import colored
from pyfiglet import Figlet
from time import sleep
from sys import exit
from getpass import getpass, getuser
from __version__ import __version__
from utils import CoreUtils, Size, DetectBlockDevs, Mount
from utils.interfaces import BlckD
from utils.config import Config, Settings
from utils.ewf import EWFImager

__user__ = getuser()

if __name__ == "__main__":
	config = Config()
	settings = Settings(config)
	arg_parser = ArgumentParser(description=f"CLI for EWFImager v{__version__}")
	arg_parser.add_argument("-B", "--bytes_to_acquire", type=Size,
		help="specify the number of bytes to acquire (default is all bytes)", metavar="BYTES"
	)
	arg_parser.add_argument("-c", "--compression", type=str, choices=("fast", "best", "none", "empty-block"),
		help=f"Compression method and level (none, empty-block, fast or best, default is {settings.compression})", metavar="STRING"
	)
	arg_parser.add_argument("--config", type=Path, help=f"Path to config file (default is {config.path})", metavar="FILE")
	arg_parser.add_argument("-C", "--case_number", type=str, required=True, help="Case number (required)", metavar="STRING")
	arg_parser.add_argument("-d", "--destination", type=Path,
		help="Set the destination directory or mountable block device (e.g. partition /dev/sdb1).",
		metavar="DIRECTORY|BLOCKDEVICE"
	)
	arg_parser.add_argument("-D", "--description", type=str, required=True,
		help="Description (required, example: PC01 HD01)", metavar="STRING"
	)
	default_name = settings.examiner_name if settings.examiner_name else config.default_settings.examiner_name if config.default_settings.examiner_name else __user__.upper()
	arg_parser.add_argument("-e", "--examiner_name", type=str, help=f"Examiner name (default: {default_name})", metavar="STRING")
	arg_parser.add_argument("-E", "--evidence_number", type=str, required=True, help="Evidence number (required)", metavar="STRING")
	arg_parser.add_argument("--force_rw_mount", action="store_true",
		help="Force mount -rw if destination is a block device - CAUTION: sets target device and parent to rw!"
	)
	arg_parser.add_argument("-j", "--jobs", type=str,
		help=f"Number of jobs/threads or CPU threads /q (CPU threads = {CoreUtils.nproc()}, default is {settings.jobs})", metavar="INTEGER|STRING"
	)
	arg_parser.add_argument("-m", "--media_type", type=str, choices=("fixed", "removable", "optical", "memory"),
		help="Media type (default is fixed)", metavar="STRING"
	)
	arg_parser.add_argument("-N", "--notes", type=str,
		help=f"Notes, e.g. used write blocker, default: {settings.notes}", metavar="STRING"
	)
	arg_parser.add_argument("-o", "--offset", type=Size,
		help="Specify the offset to start to acquire (default is 0)", metavar="BYTES"
	)
	arg_parser.add_argument("-q", "--quick", action="store_true",
		help="Do not run ewfverify after ewfacquire" + (" (default)" if  not settings.verify else "")
	)
	arg_parser.add_argument("-S", "--segment_size", type=str,
		help=f"Segment file size in MiB, GiB, TiB or /n:s (n = max. quantity, s = min. size, default is {settings.segment_size})",
		metavar="BYTES|STRING"
	)
	arg_parser.add_argument("-t", "--target", type=Path, help="Target file (without extension)", metavar="FILE")
	arg_parser.add_argument("-T", "--toc", type=Path, help="TOC file (table of contents of optical disc) in CUE format",
		metavar="FILE"
	)
	arg_parser.add_argument("-v", "--verify", action="store_true",
		help="Run ewfverify after ewfacquire" + (" (default)" if settings.verify else "")
	)
	arg_parser.add_argument("-2", "--second_target", type=Path,
		help="Specify a secondary target file (without extension) to write to", metavar="FILE"
	)
	arg_parser.add_argument("-3", "--dc3dd", action="store_true", help="Use acquire | ewfacquirestream instead of ewfacquire")
	arg_parser.add_argument("source", nargs="?", type=Path, help="The source device", metavar="BLOCKDEVICE")
	args = arg_parser.parse_args()
	add_options = list()
	if args.bytes_to_acquire:
		add_options.extend(("-B", args.bytes_to_acquire))
	if args.offset:
		add_options.extend(("-o", args.offset))
	if args.toc:
		add_options.extend(("-T", args.toc))
	if args.second_target:
		add_options.extend(("-2", args.second_target))
	try:
		coreutils = CoreUtils()
	except:
		coreutils = None
		for msg in ("Root privileges required, enter password", "Wrong password, try again", "Wrong again, last try"):
			print(msg)
			try:
				coreutils = CoreUtils(password=getpass())
			except:
				continue
			else:
				break
		if not coreutils:
			raise OSError("No valid password given")
	if args.config:
		config = Config(args.config)
		settings = Settings(config)
	if args.source:
		if not args.source.is_block_device():
			raise ValueError("Source is not a block device")
		source = args.source
	else:
		print()
		print(Figlet(font="cybermedium").renderText("SOURCE"))
		warning = Figlet(font="big").renderText("Warning")
		blckd = BlckD(coreutils)
		if blckd.is_available():
			blckd.start()
		if blckd.is_alive():
			print()
			print(colored(warning, "red"))
			print(colored("All new block devices will be set to read only!", "red"))
			print()
		blockdevs = DetectBlockDevs()
		print("Attach source drive or press Ctrl+C to abort")
		try:
			while True:
				if blockdevs.get_new():
					sleep(2)
					if new_devs := blockdevs.get_new():
						break
				sleep(1)
			max_dev_len = len(max((f"{dev}" for dev in new_devs), key=len))
			print()
			for dev, infos in new_devs.items():
				line = f"{dev}"
				line += " " * (max_dev_len - len(f"{dev}"))
				line += f" : {infos['type']}, {infos['size']}"
				for key in ("fstype", "label", "vendor", "model"):
					if infos[key]:
						line += f", {infos[key]}"
				print(line)
			print()
			while True:
				source = Path("/dev", input("Source block device (e.g. sdb): /dev/"))
				if source in blockdevs.get_new():
					break
				print(colored("Invalid source device:", "red"), f"{source}")
				print(colored("Try again or press Ctrl+C to abort", "red"))
		except KeyboardInterrupt:
			raise SystemExit("\rAborted by user, no source was given or selected\n")
		if blckd.is_alive():
			blckd.stop()
			print()
			print(colored(warning, "red"))
			print(colored("Write block daemon has been disabled, already attached will remain ro!", "red"))
			print()
	mount = None
	if args.destination:
		destination = args.destination.resolve()
	else:
		print()
		print(Figlet(font="cybermedium").renderText("DESTINATION"))
		blockdevs = DetectBlockDevs()
		print("Attach destination drive or press Ctrl+C to abort")
		try:
			while not any(blockdevs.get_new()):
				sleep(1)
			print()
			print(colored(blockdevs, "yellow"))
			while True:
				print("Select destination block device (e.g. sdc1) or press Ctrl+C to abort")
				destination = Path("/dev", input("/dev/").strip())
				if destination in blockdevs.get_new():
					break
				print(colored("Invalid destination device:", "red"), f"{destination}")
				print(colored("Try again or press Ctrl+C to abort", "red"))
		except KeyboardInterrupt:
			raise SystemExit("\rAborted by user, no target was given or selected\n")
	if destination.is_block_device():
		if mountpoints := tuple(coreutils.get_mountpoints_of(destination)):
			destination = mountpoints[0]
			mount = None
		else:
			if coreutils.is_ro(destination):
				if not args.force_rw_mount:
					print()
					print(colored(warning, "red"))
					print(colored("Device", "red"), f"{destination}", colored("is currently read-only", "red"))
					print()
					if input(f"Do you want to continue and mount with read-write access? (yes/no): ").strip().lower() == "yes":
						mount = Mount(destination, coreutils, rw="force")
					else:
						raise SystemExit("Operation cancelled by user.")
			else:
				mount = Mount(destination, coreutils, rw=True)
			destination = mount.mnt
	else:
		destination.mkdir(parents=True, exist_ok=True)
	imager = EWFImager(source,
		case_number = args.case_number,
		evidence_number = args.evidence_number,
		description = args.description,
		examiner_name = args.examiner_name,
		notes = args.notes,
		media_type = args.media_type,
		segment_size = args.segment_size,
		compression = args.compression,
		jobs = args.jobs,
		target_file = args.target,
		target_dir = destination,
		add_options = add_options,
		config = Config(args.config),
		coreutils = coreutils
	)
	imager.start_log()
	print()
	for line in imager.dc3acquire() if args.dc3dd else imager.ewfacquire():
		if line.startswith("... "):
			print(colored(line, "yellow"), end="\r")
		else:
			print(line)
	if imager.stderr:
		raise ChildProcessError(imager.stderr)
	if args.verify or (settings.verify and not args.quick):
		for line in imager.ewfverify():
			if line.startswith("... "):
				print(colored(line, "yellow"), end="\r")
			else:
				print(line)
		if imager.stderr:
			raise ChildProcessError(imager.stderr)
	imager.infos.write()
	imager.close_log()
	if mount:
		print(colored(f"Finished writing to {args.destination}", "green"))
		if input(f"Do you want to Unmount?  (yes/no): ").strip().lower() in ("y", "yes"):
			mount.umount()
	exit(0)
