#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from argparse import ArgumentParser
from pathlib import Path
from sys import exit
from getpass import getpass, getuser
from utils import CoreUtils, Size
from utils.interfaces import Installer
from utils.config import Config, Settings

__user__ = getuser()

if __name__ == "__main__":
	config = Config()
	settings = Settings(config)
	arg_parser = ArgumentParser(description="FALLBACKUP Installer GUI")
	arg_parser.add_argument("-b", "--buname", type=str, help=f"Name of the backup partition (default: {config.fallbackup.bu_name})", metavar="SIZE|PERCENTAGE")
	arg_parser.add_argument("-c", "--config", type=Path, help="Path to config file", metavar="FILE")
	arg_parser.add_argument("-d", "--drive", type=Path, help=f"Target block device of installation", metavar="DEVICE")
	default_name = settings.examiner_name if settings.examiner_name else config.default_settings.examiner_name if config.default_settings.examiner_name else __user__.upper()
	arg_parser.add_argument("-e", "--examiner", type=str, default=default_name, help=f"Examiner name (default: {default_name})", metavar="STRING")
	arg_parser.add_argument("--efisize", type=Size, help=f"Size of the EFI partition (default: {config.fallbackup.efi_size})", metavar="SIZE")
	arg_parser.add_argument("-f", "--fs", type=str, help=f"Filesystem for the backup partition (default: {config.fallbackup.bu_fs})", metavar="STRING")
	arg_parser.add_argument("-i", "--image", type=Path, help=f"Image file to store installation (leave emty to install to target only)", metavar="FILE")
	arg_parser.add_argument("-l", "--local", type=Path,
		help=f"Local directory to use as Debian base (default: {config.fallbackup.local_debootstrap})", metavar="DIRECTORY"
	)
	arg_parser.add_argument("-k", "--keymap", type=str, help=f"Initial keymap for the system (default: us)", metavar="STRING")
	arg_parser.add_argument("-n", "--name", type=str, help=f"Name of the system / root partition (default: {config.fallbackup.root_name})", metavar="STRING")
	arg_parser.add_argument("-o", "--rootsize", type=str, help=f"Size of the root partition (default: {config.fallbackup.root_size.replace("%", "%%")})", metavar="SIZE|PERCENTAGE")
	arg_parser.add_argument("-r", "--release", type=str, help=f"Release of Debian for debootstrap (default: {config.fallbackup.release})", metavar="STRING")
	arg_parser.add_argument("-s", "--size", type=Size, help=f"Size of the image file (leave empty to autodetect from target device)", metavar="SIZE")

	arg_parser.add_argument("-u", "--url", type=str, help=f"URL for debootstrap to download Debian (default: {config.fallbackup.url})", metavar="URL")
	arg_parser.add_argument("-v", "--verify", action="store_true", help="Verify after acquisition by default")
	arg_parser.add_argument("-w", "--download", action="store_true", help="Download Debian (set path with -l/--local)")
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
		bu_name = args.buname,
		bu_fs = args.fs,
		config = config,
		coreutils = coreutils
	)
	if args.image:
		print(f"Installing {installer.name} to {installer.init_image(args.image, image_size=args.size, disk=args.drive)}")
	elif args.drive:
		print(f"Installing {installer.name} to {installer.init_disk(args.drive)}")
	else:
		raise ValueError("Either image or drive must be provided")
	efi, root = installer.mount()
	if args.local:
		installer.debian_path = args.local
	print(f"Mounted root and EFI partitions to {root} and {efi}")
	if args.download:
		for line in installer.debootstrap(path=args.local if args.local else installer.root_mnt, release=args.release, url=args.url):
			print(line)
		if args.target and args.image:
			print(f"Copied debion base to {installer.cp_root()}")
	else:
		print(f"Copied debin base to {installer.cp_root()}")
	print(f"Generated fstab:\n{installer.gen_fstab()}\n")
	print(f"Generated bootloader in {installer.gen_boot()}")
	print(f"Generated autostart configuration in {installer.gen_autostart()}")
	opt_path, etc_path = installer.cp_fallbackimager(keymap = args.keymap, examiner = args.examiner)
	print(f"Copied fallbackimager to {opt_path} and settings to {etc_path}")
	### DEBUG ### installer.umount()
	if args.image and args.target:
		for line in installer.dd():
			print(line)
		print(f"Finished writing to {args.target}")
	print("All done.")
	exit(0)
