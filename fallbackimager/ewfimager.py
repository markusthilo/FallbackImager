#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from argparse import ArgumentParser
from pathlib import Path
from os import system
from termcolor import colored
from pyfiglet import Figlet
from time import sleep
from sys import exit
from getpass import getpass
from utils import CoreUtils, Size, DetectBlockDevs, Mount
from utils.interfaces import BlckD
from utils.config import Config
from utils.ewf import EWFImager

if __name__ == "__main__":
	arg_parser = ArgumentParser(description="CLI for EWFImager")
	arg_parser.add_argument("-B", "--bytes_to_acquire", type=Size,
		help="specify the number of bytes to acquire (default is all bytes)", metavar="BYTES"
	)
	arg_parser.add_argument("-c", "--config", type=Path, help="Path to config file", metavar="FILE")
	arg_parser.add_argument("-C", "--case_number", type=str, required=True, help="Case number (reqired)", metavar="STRING")
	arg_parser.add_argument("-d", "--destination", type=Path,
		help="Set the destination directory or mountable block device (e.g. partition /dev/sdb1).",
		metavar="DIRECTORY|BLOCKDEVICE"
	)
	arg_parser.add_argument("-D", "--description", type=str, required=True,
		help="Description (required, example: PC01 HD01)", metavar="STRING"
	)
	name_help = "Examiner name"
	name = CoreUtils.whoami()
	name = "" if name =="root" else name.upper()
	if name:
		name_help += f" (default is {name})"
	arg_parser.add_argument("-e", "--examiner_name", type=str, default=name, help=name_help, metavar="STRING")
	arg_parser.add_argument("-E", "--evidence_number", type=str, required=True, help="Evidence number", metavar="STRING")
	arg_parser.add_argument("--force_rw_mount", action="store_true",
		help="Force mount -rw if destination is a block device - CAUTION: sets target device and parent to rw!"
	)
	arg_parser.add_argument("-m", "--media_type", type=str, choices=("fixed", "removable", "optical", "memory"),
		help="Media type (default is fixed)", metavar="STRING"
	)
	arg_parser.add_argument("-M", "--media_flags", type=str, choices=("logical", "physical"),
		help="Specify the media flags, options: logical, physical (try to detect if not set)",
		metavar="STRING"
	)
	arg_parser.add_argument("-N", "--notes", type=str, default=EWFImager.DEFAULT_NOTES,
		help=f"Notes, e.g. used write blocker, default: {EWFImager.DEFAULT_NOTES}", metavar="STRING"
	)
	arg_parser.add_argument("-o", "--offset", type=Size,
		help="Specify the offset to start to acquire (default is 0)", metavar="BYTES"
	)
	arg_parser.add_argument("-R", "--resume", action="store_true",
		help="Resume acquiry at a safe point (if something went wrong before)"
	)
	arg_parser.add_argument("-S", "--segment_size", type=str, default=EWFImager.DEFAULT_SEGMENT_SIZE,
			help=f"Segment file size in MiB, GiB, TiB or /n*b (default is {EWFImager.DEFAULT_SEGMENT_SIZE})",
			metavar="BYTES|STRING"
		)
	arg_parser.add_argument("-T", "--toc", type=Path,
		help="Specify the file containing the table of contents (TOC) of an optical disc (CUE format)",
		metavar="FILE"
	)
	arg_parser.add_argument("-v", "--verify", action="store_true", help="Run ewfverify after ewfacquire has finished")
	arg_parser.add_argument("-2", "--secondary_target", type=Path,
		help="Specify the secondary target file (without extension) to write to", metavar="FILE"
	)
	arg_parser.add_argument("sources", nargs="*", type=Path,
			help="The source file(s), device, partition or anything else that works with ewfacquire",
			metavar="DEVICE|FILE"
		)
	args = arg_parser.parse_args()
	add_options = list()
	if args.bytes_to_acquire:
		add_options.extend(("-B", args.bytes_to_acquire))
	if args.offset:
		add_options.extend(("-o", args.offset))
	if args.resume:
		add_options.append("-R")
	if args.toc:
		add_options.extend(("-T", args.toc))
	if args.secondary_target:
		add_options.extend(("-2", args.secondary_target))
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
	if args.sources:
		sources = args.sources
	else:
		system("clear")
		warning = Figlet(font="big").renderText("Warning")
		blckd = BlckD(coreutils)
		if blckd.is_available():
			blckd.start()
		if blckd.is_alive():
			print()
			print(colored(warning, "cayan"))
			print(colored("All new block devices will be set to read only!", "cayan"))
			print()
		blockdevs = DetectBlockDevs()
		print("Attach source drive or press Ctrl+C to abort")
		try:
			while not any(blockdevs.get_new()):
				sleep(1)
			print()
			print(blockdevs)
			while True:
				source = Path("/dev", input("Source block device (e.g. sdb): /dev/"))
				if source in blockdevs.get_new():
					break
				print(colored("Invalid source device:", "red"), f"{source}")
				print(colored("Try again or press Ctrl+C to abort", "red"))
		except KeyboardInterrupt:
			raise SystemExit("\rAborted by user, no source was given or selected\n")
		sources = [source]
		if blckd.is_alive():
			blckd.stop()
			print()
			print(colored(warning, "red"))
			print(colored("Write block daemon has been disabled, already attached will remain ro!", "red"))
			print()
	destination = None
	mount = None
	if args.destination:
		destination = args.destination
	else:
		blockdevs = DetectBlockDevs()
		print("Attach destination drive or press Ctrl+C to abort")
		try:
			while not any(blockdevs.get_new()):
				sleep(1)
			print()
			print(colored(blockdevs), "yellow")
			while True:
				destination = Path("/dev", input("Destination block device (e.g. sdc1), Enter to abort: /dev/"))
				if destination in blockdevs.get_new():
					break
				print(colored("Invalid destination device:", "red"), f"{destination}")
				print(colored("Try again or press Ctrl+C to abort", "red"))
		except KeyboardInterrupt:
			raise SystemExit("\rAborted by user, no target was given or selected\n")
	if destination.is_block_device():
		if mountpoints := coreutils.get_mountpoints_of(destination):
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
	elif not destination.is_dir():
		raise ValueError(f"Destination '{args.destination}' is neither a directory nor a block device")
	imager = EWFImager(sources, destination,
		case_number = args.case_number,
		evidence_number = args.evidence_number,
		description = args.description,
		examiner_name = args.examiner_name,
		notes = args.notes,
		media_type = args.media_type,
		media_flags = args.media_flags,
		segment_size = args.segment_size,
		add_options = add_options,
		config = Config(args.config),
		coreutils = coreutils
	)
	imager.start_log()
	for line in imager.ewfacquire():
		print(line)
	if imager.sterr:
		raise ChildProcessError(imager.sterr)
	if args.verify:
		for line in imager.ewfverify():
			print(line)
		if imager.sterr:
			raise ChildProcessError(imager.sterr)
	imager.infos.write()
	imager.close_log()
	imager.chown_target()
	if mount:
		print(colored(f"Finished writing to {args.destination}", "green"))
		if input(f"Do you want to Unmount?  (yes/no): ").strip().lower() in ("y", "yes"):
			mount.umount()
	exit(0)
