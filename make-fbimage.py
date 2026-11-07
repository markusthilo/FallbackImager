#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build a bootable FallbackImager image for a portable drive.

Debian stable. GPT: EFI, system, optional data partition for mkewf.
Defaults: make-fbimage.config.toml
"""

from argparse import ArgumentParser, RawDescriptionHelpFormatter
from getpass import getpass, getuser
from pathlib import Path
from sys import path as sys_path
from sys import exit as sys_exit
from sys import version_info

if version_info < (3, 13):
	raise SystemExit("FallbackImager needs Python 3.13 or newer (Debian stable).")

HERE = Path(__file__).resolve().parent
if (HERE / "utils" / "config.py").is_file():
	sys_path.insert(0, str(HERE))
elif (HERE / "fallbackimager" / "utils" / "config.py").is_file():
	sys_path.insert(0, str(HERE / "fallbackimager"))
else:
	sys_path.insert(0, "/usr/lib/fallbackimager")

from __version__ import __version__
from utils import CoreUtils, Size
from utils.config import MakeFbimageConfig
from utils.interfaces import Installer
from utils.paths import repo_root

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
	pre = ArgumentParser(add_help=False)
	pre.add_argument("-c", "--config", type=Path)
	pre_args, _ = pre.parse_known_args()
	config_path = MakeFbimageConfig.resolve_path(pre_args.config)
	fb = MakeFbimageConfig.load(config_path)
	default_name = fb.mk("examiner_name") or __user__.upper()
	root_size_help = fb.inst("root_size") or "8GiB"
	if isinstance(root_size_help, str) and "%" in root_size_help:
		root_size_help = root_size_help.replace("%", "%%")
	arg_parser = ArgumentParser(
		description=f"FallbackImager boot image builder v{__version__}",
		formatter_class=RawDescriptionHelpFormatter,
		epilog=(
			"Creates a bootable Debian stable image for a USB / portable drive.\n"
			"Config is looked up in ~/.config/fallbackimager,\n"
			"/etc/fallbackimager, then the project directory. CLI flags are\n"
			"written back to the user file, or to the project file when that\n"
			"is the copy that was loaded.\n"
			"Layout is GPT: EFI, then the system partition. --data or\n"
			"defaults.bu_size adds a third partition for mkewf. Need -i/--image\n"
			"and/or -t/--target. If only -t is given, the image is built in\n"
			"defaults.image (/tmp/fbimage.raw). -i and -t are not stored.\n"
			"With -t, image size is the device (override with -s/--size).\n"
			"With -i only, defaults.image_size (or -s).\n"
			"On boot: blockdevsro, then fallbackup.py.\n"
			"See man make-fbimage and README.md.\n"
		),
	)
	arg_parser.add_argument(
		"-a", "--data",
		action="store_true",
		help="Add a data partition after the system partition (mkewf target)",
	)
	arg_parser.add_argument(
		"-b", "--buname",
		type=str,
		help=f"Label of the data partition (default: {fb.inst('bu_name') or 'DATA'})",
		metavar="STRING",
	)
	arg_parser.add_argument(
		"-c", "--config",
		type=Path,
		help=(
			"Path to make-fbimage.config.toml (default: "
			f"{MakeFbimageConfig.resolve_path()})"
		),
		metavar="FILE",
	)
	arg_parser.add_argument(
		"-d", "--download",
		action="store_true",
		help="Download Debian with debootstrap (set cache dir with -l/--local)",
	)
	arg_parser.add_argument(
		"-e", "--examiner",
		type=str,
		help=f"Examiner name stored on the image (default: {default_name})",
		metavar="STRING",
	)
	arg_parser.add_argument(
		"-f", "--fs",
		type=str,
		help=f"Filesystem for the data partition (default: {fb.inst('bu_fs') or 'ntfs'})",
		metavar="STRING",
	)
	arg_parser.add_argument(
		"-i", "--image",
		type=Path,
		help=f"Image file to write (required unless -t; default with -t: {fb.inst('image') or '/tmp/fbimage.raw'}; not stored)",
		metavar="FILE",
	)
	arg_parser.add_argument(
		"-l", "--local",
		type=Path,
		help=f"Debootstrap cache directory (default: {fb.inst('local_debootstrap') or '/var/cache/debootstrap'})",
		metavar="DIRECTORY",
	)
	arg_parser.add_argument(
		"-k", "--keymap",
		type=str,
		help=f"Initial keymap (default: {fb.inst('keymap') or 'us'})",
		metavar="STRING",
	)
	arg_parser.add_argument(
		"-n", "--name",
		type=str,
		help=f"Name of the system partition (default: {fb.inst('root_name') or 'FALLBACKIMAGER'})",
		metavar="STRING",
	)
	arg_parser.add_argument(
		"-o", "--rootsize",
		type=str,
		help=f"Size of the system partition when a data partition is set (default: {root_size_help})",
		metavar="SIZE",
	)
	arg_parser.add_argument(
		"-r", "--release",
		type=str,
		help=f"Debian release for debootstrap (default: {fb.inst('release') or 'stable'})",
		metavar="STRING",
	)
	arg_parser.add_argument(
		"-s", "--size",
		type=Size,
		help=(
			"Size of the image file (with -t: size of the device; "
			f"with -i only: {fb.inst('image_size') or 'defaults.image_size'})"
		),
		metavar="SIZE",
	)
	arg_parser.add_argument(
		"-t", "--target",
		type=Path,
		help="Block device to copy the image onto (CLI only, not stored)",
		metavar="DEVICE",
	)
	arg_parser.add_argument(
		"-u", "--url",
		type=str,
		help=f"Debian mirror (default: {fb.inst('url') or 'http://deb.debian.org/debian'})",
		metavar="URL",
	)
	arg_parser.add_argument(
		"-z", "--efisize",
		type=Size,
		help=f"Size of the EFI partition (default: {fb.inst('efi_size') or fb.inst('ewf_size') or '1GiB'})",
		metavar="SIZE",
	)
	args = arg_parser.parse_args()
	if args.config:
		fb = MakeFbimageConfig.load(args.config)
	if not args.image and not args.target:
		raise SystemExit("Need -i/--image and/or -t/--target")
	fb.apply_cli(args)
	if args.image:
		image = args.image.expanduser()
	else:
		image = Path(fb.inst("image") or "/tmp/fbimage.raw").expanduser()
		if not image.is_absolute():
			root = repo_root()
			image = (root / image) if root else image
	target = args.target.expanduser() if args.target else None
	if image and target and image.expanduser().resolve() == target.expanduser().resolve():
		# Same path as -i: not a copy destination. dd if=of= would wipe the image.
		target = None
	if args.size is not None:
		try:
			image_size = Size(args.size)
		except Exception:
			raise SystemExit("Invalid image size: %s" % args.size)
	elif target is not None:
		image_size = None
		if not (target.exists() and target.is_block_device()):
			raise SystemExit("Need -s/--size, or a block device as -t/--target")
	else:
		image_size = fb.inst("image_size")
		if image_size is not None:
			try:
				image_size = Size(image_size)
			except Exception:
				raise SystemExit("Invalid image size: %s" % image_size)
		if image_size is None:
			raise SystemExit("Need -s/--size or defaults.image_size")
	with_data = args.data or MakeFbimageConfig.has_data_partition(fb.inst("bu_size"))
	if with_data:
		rs = args.rootsize or fb.inst("root_size") or "8GiB"
		if str(rs).strip() in ("", "100%"):
			raise SystemExit("--data / defaults.bu_size needs -o/--rootsize (or defaults.root_size) less than 100%")
	saved = fb.save()
	print("Wrote %s" % saved)

	coreutils = _sudo()
	installer = Installer(
		name=args.name,
		efi_size=args.efisize,
		root_size=args.rootsize,
		bu_name=args.buname,
		bu_fs=args.fs,
		with_data=with_data,
		config=fb,
		coreutils=coreutils,
	)
	if args.local:
		installer.debian_path = args.local
	for line in installer.prepare_debian(
		path=args.local or fb.inst("local_debootstrap"),
		release=args.release,
		url=args.url,
		force=args.download,
	):
		print(line)
	if image:
		disk = target if target and target.exists() and target.is_block_device() else None
		print("Installing %s to %s" % (
			installer.name,
			installer.init_image(image, image_size=image_size, disk=disk),
		))
	else:
		print("Installing %s to %s" % (installer.name, installer.init_disk(target)))
	efi, root = installer.mount()
	print("Mounted system and EFI partitions to %s and %s" % (root, efi))
	print("Copied Debian base to %s" % installer.cp_root(path=args.local))
	print("Generated fstab:\n%s" % installer.gen_fstab())
	print("Generated bootloader in %s" % installer.gen_boot())
	installer.gen_autostart()
	print("Generated autostart (blockdevsro, then acquire dialog)")
	print("Copied fallbackup.py to %s" % installer.cp_fallbackimager())
	print("Generated settings in %s" % installer.gen_settings(keymap=args.keymap, examiner=args.examiner))
	installer.umount()
	if image and target:
		for line in installer.dd():
			print(line)
		print("Finished writing to %s" % target)
	print("All done.")
	sys_exit(0)
