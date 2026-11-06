#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build a bootable FallbackImager image for a portable drive.

Debian stable. GPT: EFI, system, optional data partition for mkewf.
"""

from argparse import ArgumentParser, RawDescriptionHelpFormatter
from getpass import getpass, getuser
from pathlib import Path
from sys import path as sys_path
from sys import exit as sys_exit

ROOT = Path(__file__).resolve().parent.parent
sys_path.insert(0, str(ROOT / "fallbackimager"))

from __version__ import __version__
from utils import CoreUtils, Size
from utils.config import Config
from utils.interfaces import Installer

__user__ = getuser()


def _sudo() -> CoreUtils:
	try:
		return CoreUtils()
	except OSError:
		pass
	coreutils = None
	for msg in ("Root privileges required, enter password", "Wrong password, try again", "Wrong again, last try"):
		print(msg)
		try:
			coreutils = CoreUtils(password=getpass())
			break
		except OSError:
			continue
	if not coreutils:
		raise SystemExit("No valid password given")
	return coreutils


if __name__ == "__main__":
	config = Config()
	fb = getattr(config, "fallbackup", None)
	fbs = getattr(config, "fallbackup_settings", None)
	default_name = (
		(getattr(fbs, "examiner_name", None) if fbs else None)
		or __user__.upper()
	)
	root_size_help = getattr(fb, "root_size", None) or "8GiB"
	if isinstance(root_size_help, str) and "%" in root_size_help:
		root_size_help = root_size_help.replace("%", "%%")
	arg_parser = ArgumentParser(
		description=f"FallbackImager boot image builder v{__version__}",
		formatter_class=RawDescriptionHelpFormatter,
		epilog=(
			"Creates a bootable Debian stable image for a USB / portable drive.\n"
			"Layout is always GPT: EFI, then the system partition. --data adds\n"
			"a third partition that mkewf can use as the acquire target.\n"
			"Give -i/--image and/or -t/--target. Image size is -s/--size, or\n"
			"the size of -t if -s is omitted. On boot the media runs\n"
			"blockdevsro (boot disk stays writable) and then the acquire\n"
			"dialog for every other disk.\n"
		),
	)
	arg_parser.add_argument(
		"--data",
		action="store_true",
		help="Add a data partition after the system partition (mkewf target)",
	)
	arg_parser.add_argument(
		"-b", "--buname",
		type=str,
		help=f"Label of the data partition (default: {getattr(fb, 'bu_name', None) or 'DATA'})",
		metavar="STRING",
	)
	arg_parser.add_argument("-c", "--config", type=Path, help="Path to config.toml", metavar="FILE")
	arg_parser.add_argument(
		"-d", "--download",
		action="store_true",
		help="Download Debian with debootstrap (set cache dir with -l/--local)",
	)
	arg_parser.add_argument(
		"-e", "--examiner",
		type=str,
		default=default_name,
		help=f"Examiner name stored on the image (default: {default_name})",
		metavar="STRING",
	)
	arg_parser.add_argument(
		"-f", "--fs",
		type=str,
		help=f"Filesystem for the data partition (default: {getattr(fb, 'bu_fs', None) or 'ntfs'})",
		metavar="STRING",
	)
	arg_parser.add_argument(
		"-i", "--image",
		type=Path,
		help="Image file to write (omit to install to -t only)",
		metavar="FILE",
	)
	arg_parser.add_argument(
		"-l", "--local",
		type=Path,
		help=f"Debootstrap cache directory (default: {getattr(fb, 'local_debootstrap', None) or '/var/cache/debootstrap'})",
		metavar="DIRECTORY",
	)
	arg_parser.add_argument(
		"-k", "--keymap",
		type=str,
		help=f"Initial keymap (default: {getattr(fbs, 'keymap', None) or 'us'})",
		metavar="STRING",
	)
	arg_parser.add_argument(
		"-n", "--name",
		type=str,
		help=f"Name of the system partition (default: {getattr(fb, 'root_name', None) or 'FALLBACKIMAGER'})",
		metavar="STRING",
	)
	arg_parser.add_argument(
		"-o", "--rootsize",
		type=str,
		help=f"Size of the system partition when --data is set (default: {root_size_help})",
		metavar="SIZE",
	)
	arg_parser.add_argument(
		"-r", "--release",
		type=str,
		help=f"Debian release for debootstrap (default: {getattr(fb, 'release', None) or 'stable'})",
		metavar="STRING",
	)
	arg_parser.add_argument(
		"-s", "--size",
		type=Size,
		help="Size of the image file (default: size of -t/--target)",
		metavar="SIZE",
	)
	arg_parser.add_argument(
		"-t", "--target",
		type=Path,
		help="Target block device (size is taken from here if -s is omitted)",
		metavar="DEVICE",
	)
	arg_parser.add_argument(
		"-u", "--url",
		type=str,
		help=f"Debian mirror (default: {getattr(fb, 'url', None) or 'http://deb.debian.org/debian'})",
		metavar="URL",
	)
	arg_parser.add_argument(
		"-z", "--efisize",
		type=Size,
		help=f"Size of the EFI partition (default: {getattr(fb, 'efi_size', None) or '1GiB'})",
		metavar="SIZE",
	)
	args = arg_parser.parse_args()
	if args.config:
		config = Config(args.config)
	if not args.image and not args.target:
		raise SystemExit("Need -i/--image and/or -t/--target")
	if args.image and args.size is None and args.target is None:
		raise SystemExit("Need -s/--size or -t/--target to set the image size")
	if args.data:
		rs = args.rootsize or getattr(getattr(config, "fallbackup", None), "root_size", None) or "8GiB"
		if str(rs).strip() in ("", "100%"):
			raise SystemExit("--data needs -o/--rootsize less than 100% (system partition size)")

	coreutils = _sudo()
	installer = Installer(
		name=args.name,
		efi_size=args.efisize,
		root_size=args.rootsize,
		bu_name=args.buname,
		bu_fs=args.fs,
		with_data=args.data,
		config=config,
		coreutils=coreutils,
	)
	if args.local:
		installer.debian_path = args.local
	for line in installer.prepare_debian(
		path=args.local,
		release=args.release,
		url=args.url,
		force=args.download,
	):
		print(line)
	if args.image:
		print("Installing %s to %s" % (
			installer.name,
			installer.init_image(args.image, image_size=args.size, disk=args.target),
		))
	else:
		print("Installing %s to %s" % (installer.name, installer.init_disk(args.target)))
	efi, root = installer.mount()
	print("Mounted system and EFI partitions to %s and %s" % (root, efi))
	print("Copied Debian base to %s" % installer.cp_root(path=args.local))
	print("Generated fstab:\n%s" % installer.gen_fstab())
	print("Generated bootloader in %s" % installer.gen_boot())
	installer.gen_autostart()
	print("Generated autostart (blockdevsro, then acquire dialog)")
	print("Copied FallbackImager to %s" % installer.cp_fallbackimager())
	print("Generated settings in %s" % installer.gen_settings(keymap=args.keymap, examiner=args.examiner))
	installer.umount()
	if args.image and args.target:
		for line in installer.dd():
			print(line)
		print("Finished writing to %s" % args.target)
	print("All done.")
	sys_exit(0)
