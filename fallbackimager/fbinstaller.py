#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from argparse import ArgumentParser
from pathlib import Path
from termcolor import colored
from pyfiglet import Figlet
from sys import exit
from getpass import getpass, getuser
from utils import CoreUtils, Size, DetectBlockDevs
from utils.interfaces import Installer
from utils.config import Config, Settings

__user__ = getuser()

if __name__ == "__main__":
	config = Config()
	settings = Settings(config)
	arg_parser = ArgumentParser(description="FALLBACKUP Installer GUI")
	arg_parser.add_argument("-b", "--busize", type=str, help="Size of the BU (backup) partition (default: 0 = 0%% = no BU partition)", metavar="SIZE|PERCENTAGE")
	arg_parser.add_argument("-c", "--config", type=Path, help="Path to config file", metavar="FILE")
	arg_parser.add_argument("-d", "--download", action="store_true",
    	help=f"Download Debian, set path with -l/--local (default: {config.fallbackup.local_debootstrap})"
	)
	default_name = settings.examiner_name if settings.examiner_name else config.default_settings.examiner_name if config.default_settings.examiner_name else __user__.upper()
	arg_parser.add_argument("-e", "--examiner_name", type=str, default=default_name, help=f"Examiner name (default: {default_name})", metavar="STRING")
	arg_parser.add_argument("--efisize", type=Size, help=f"Size of the EFI partition (default: {config.fallbackup.efi_size})", metavar="SIZE")
	arg_parser.add_argument("-f", "--fs", type=str, help=f"Filesystem for the data partition (default: {config.fallbackup.bu_fs})", metavar="STRING")
	arg_parser.add_argument("-i", "--image", type=Path, help=f"Image file to store installation (leave emty to install to target only)", metavar="FILE")
	arg_parser.add_argument("-l", "--local", type=Path,
		help=f"Local directory to use as Debian base (default: {config.fallbackup.local_debootstrap})", metavar="DIRECTORY"
	)
	arg_parser.add_argument("-k", "--keymap", type=str, help=f"Initial keymap for the system (default: us)", metavar="STRING")
	arg_parser.add_argument("-n", "--name", type=str, help=f"Name of the system / root partition (default: {config.fallbackup.root_name})", metavar="STRING")
	arg_parser.add_argument("-r", "--release", type=str, help=f"Release of Debian for debootstrap (default: {config.fallbackup.release})", metavar="STRING")
	arg_parser.add_argument("--rootsize", type=Size, help=f"Size of the root partition (default: {config.fallbackup.root_size})", metavar="SIZE")
	arg_parser.add_argument("-t", "--target", type=Path, help=f"Target device of installation (default: next available loop device, e.g. loop0)", metavar="DEVICE")
	arg_parser.add_argument("-u", "--url", type=str, help=f"URL for debootstrap to download Debian (default: {config.fallbackup.url})", metavar="URL")
	arg_parser.add_argument("-v", "--verify", action="store_true", help="Verify after acquisition by default")
	args = arg_parser.parse_args()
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
	installer = Installer(
		name = args.name,
		efi_size = args.efisize,
		root_size = args.rootsize,
		bu_size = args.busize,
		bu_name = args.bu_name,
		bu_fs = args.fs,
		config = config,
		coreutils = coreutils
	)
	print(f"Installing {installer.name} to {installer.init_disk(disk=args.target, image_size=args.image_size)}")
	efi, root = installer.mount()
	print(f"Mounted root and EFI partitions to {root} and {efi}")
	if args.download:
		for line in installer.debootstrap(path=args.local if args.local else installer.root_mnt, release=args.release, url=args.url):
			print(line)
		if args.target and args.image:
			installer.cp_root()
	else:
		installer.cp_root()

	"""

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

	if args.sources:
		sources = args.sources
	else:
		coreutils.cls()
		warning = Figlet(font="big").renderText("Warning")
		blckd = BlckD(coreutils)
		if blckd.is_available():
			blckd.start()
		if blckd.is_alive():
			print()
			print(colored(warning, "cyan"))
			print(colored("All new block devices will be set to read only!", "cyan"))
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
				destination = Path("/dev", input("Destination block device (e.g. sdc1), Enter to abort: /dev/").strip())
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
    """
