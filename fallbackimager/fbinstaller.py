#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from argparse import ArgumentParser
from pathlib import Path
from sys import exit
from getpass import getpass, getuser
from __version__ import __version__
from utils import CoreUtils, Size
from utils.interfaces import Installer
from utils.config import Config, Settings

__user__ = getuser()

if __name__ == "__main__":
	config = Config()
	arg_parser = ArgumentParser(description=f"FALLBACKUP Installer GUI v{__version__}")
	arg_parser.add_argument("-a", "--arch", type=str, help=f"Architecture for debootstrap (default: {config.fallbackup.arch})", metavar="STRING")
	arg_parser.add_argument("-b", "--buname", type=str, help=f"Name of the backup partition (default: {config.fallbackup.bu_name})", metavar="SIZE|PERCENTAGE")
	arg_parser.add_argument("-c", "--config", type=Path, help="Path to config file", metavar="FILE")
	arg_parser.add_argument("-d", "--download", action="store_true", help="Download Debian (set path with -l/--local)")
	default_name = config.fallbackup_settings.examiner_name if config.fallbackup_settings.examiner_name else __user__.upper()
	arg_parser.add_argument("-e", "--examiner", type=str, default=default_name, help=f"Examiner name (default: {default_name})", metavar="STRING")
	arg_parser.add_argument("-f", "--fs", type=str, help=f"Filesystem for the backup partition (default: {config.fallbackup.bu_fs})", metavar="STRING")
	arg_parser.add_argument("-i", "--image", type=Path, help=f"Image file to store installation (leave emty to install to target only)", metavar="FILE")
	arg_parser.add_argument("-l", "--local", type=Path,
		help=f"Local directory to use as Debian base (default: {config.fallbackup.local_debootstrap})", metavar="DIRECTORY"
	)
	arg_parser.add_argument("-k", "--keymap", type=str, help=f"Initial keymap for the system (default: {config.fallbackup_settings.keymap})", metavar="STRING")
	arg_parser.add_argument("-n", "--name", type=str, help=f"Name of the system / root partition (default: {config.fallbackup.root_name})", metavar="STRING")
	arg_parser.add_argument("-o", "--rootsize", type=str, help=f"Size of the root partition (default: {config.fallbackup.root_size.replace("%", "%%")})", metavar="SIZE|PERCENTAGE")
	arg_parser.add_argument("-r", "--release", type=str, help=f"Release of Debian for debootstrap (default: {config.fallbackup.release})", metavar="STRING")
	arg_parser.add_argument("-s", "--size", type=Size, help=f"Size of the image file (leave empty to autodetect from target device)", metavar="SIZE")
	arg_parser.add_argument("-t", "--target", type=Path, help=f"Target block device of installation (defaut is image file only)", metavar="DEVICE")
	arg_parser.add_argument("-u", "--url", type=str, help=f"URL for debootstrap to download Debian (default: {config.fallbackup.url})", metavar="URL")
	arg_parser.add_argument("-v", "--verify", action="store_true", help="Verify after acquisition by default")
	arg_parser.add_argument("-z", "--efisize", type=Size, help=f"Size of the EFI partition (default: {config.fallbackup.efi_size})", metavar="SIZE")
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
	installer = Installer(
		name = args.name,
		efi_size = args.efisize,
		root_size = args.rootsize,
		bu_name = args.buname,
		bu_fs = args.fs,
		config = config,
		coreutils = coreutils
	)
	if args.download:
		for line in installer.debootstrap(path=args.local, arch=args.arch, release=args.release, url=args.url):
			print(line)


	exit(0)

	if args.image:
		print(f"Installing {installer.name} to {installer.init_image(args.image, image_size=args.size, disk=args.target)}")
	elif args.target:
		print(f"Installing {installer.name} to {installer.init_disk(args.target)}")
	else:
		exit(0)
	efi, root = installer.mount()
	if args.local:
		installer.debian_path = args.local
	print(f"Mounted root and EFI partitions to {root} and {efi}")
	print(f"Copied debian base to {installer.cp_root(path=args.local)}")
	print(f"Generated fstab:\n{installer.gen_fstab()}\n")
	print(f"Generated bootloader in {installer.gen_boot()}")
	installer.gen_autostart()
	print("Generated autostart configuration")
	print(f"Copied fallbackimager to {installer.cp_fallbackimager()}")
	print(f'Generated settings in {installer.gen_settings(keymap=args.keymap, examiner=args.examiner)}')
	installer.umount()
	if args.image and args.target:
		for line in installer.dd():
			print(line)
		print(f"Finished writing to {args.target}")
	print("All done.")
	exit(0)
