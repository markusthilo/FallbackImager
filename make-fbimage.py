#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build a bootable FallbackImager image for a portable drive.

Debian stable. GPT: EFI, system, optional data partition for mkewf.
Defaults: make-fbimage.config.toml
"""

from argparse import ArgumentParser, RawDescriptionHelpFormatter
from contextlib import contextmanager
from getpass import getuser
from pathlib import Path
from sys import path as sys_path
from sys import exit as sys_exit
from sys import stdout
from sys import version_info
from threading import Event, Thread
from time import monotonic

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
from utils.pick import pick_yes_no

__user__ = getuser()


def _coreutils() -> CoreUtils:
	"""Already-root runs as root (no sudo). Otherwise sudo; password at most once."""
	try:
		return CoreUtils.with_root()
	except OSError:
		raise SystemExit("Root privileges required")


def _drive_desc(dev: Path) -> str:
	"""Short lsblk summary for the confirmation prompt."""
	bits = [str(dev)]
	try:
		key = dev.expanduser().resolve()
		info = {}
		for path, row in CoreUtils.lsblk(key).items():
			if path == key or path.resolve() == key:
				info = row
				break
		if info.get("size"):
			bits.append(Size(info["size"]).string(precision=1))
		name = " ".join(x for x in (info.get("vendor"), info.get("model")) if x)
		if name:
			bits.append(name)
		if info.get("serial"):
			bits.append("S/N %s" % info["serial"])
		if info.get("type"):
			bits.append(info["type"])
	except Exception:
		pass
	return ", ".join(bits)


def _confirm_drive(dev: Path) -> None:
	"""Refuse to write a partition table unless the user confirms with Enter."""
	print("This will overwrite %s." % _drive_desc(dev))
	print("The partition table and all data on that drive will be destroyed.")
	try:
		ok = pick_yes_no("Overwrite this drive? (Up/Down, Enter)", default=False)
	except (KeyboardInterrupt, EOFError):
		raise SystemExit("Aborted")
	if not ok:
		raise SystemExit("Aborted")


def _offer_data() -> bool:
	"""Ask whether to add a data partition on a whole disk. Default yes."""
	try:
		return pick_yes_no(
			"Add a data partition for the image(s) (rest of the drive)? (Up/Down, Enter)",
			default=True,
		)
	except (KeyboardInterrupt, EOFError):
		raise SystemExit("Aborted")


def _require_drive(dev: Path) -> None:
	"""Refuse a partition; TARGET must be the whole disk (for example /dev/sdb, not /dev/sdb1)."""
	parent = CoreUtils.get_rootdev_of(dev)
	try:
		same = parent is not None and parent.resolve() == dev.resolve()
	except OSError:
		same = parent is not None and parent == dev
	if CoreUtils.is_partition(dev) or (parent and not same):
		msg = "TARGET is a partition: %s" % dev
		if parent and not same:
			msg += " (use the drive %s)" % parent
		raise SystemExit(msg)


@contextmanager
def _spinner(msg: str):
	"""Rotate | / - \\ on one line, flushed every second, until the block returns."""
	if not stdout.isatty():
		print("%s ..." % msg, flush=True)
		yield
		return
	stop = Event()
	marks = "|/-\\"

	def run() -> None:
		i = 0
		stdout.write("%s %s" % (msg, marks[0]))
		stdout.flush()
		nxt = monotonic() + 1.0
		while not stop.wait(0.1):
			now = monotonic()
			if now < nxt:
				continue
			i += 1
			nxt = now + 1.0
			stdout.write("\r%s %s" % (msg, marks[i % 4]))
			stdout.flush()

	th = Thread(target=run, daemon=True)
	th.start()
	try:
		yield
	finally:
		stop.set()
		th.join()
		stdout.write("\r\033[K")
		stdout.flush()


def _part_size(value, name: str) -> Size:
	try:
		size = Size(value)
	except Exception:
		raise SystemExit("Invalid %s: %s" % (name, value))
	if int(size) <= 0:
		raise SystemExit("%s must be greater than 0" % name)
	return size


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
			"TARGET is the last argument: an image file or a whole disk\n"
			"(not a partition, e.g. /dev/sdb not /dev/sdb1).\n"
			"A file gets EFI + system sized to -z/-o (or the config). A disk\n"
			"is partitioned in place (confirm with arrow keys).\n"
			"Already-root uses no sudo. Otherwise sudo is used for file and\n"
			"disk (password at most once if sudo needs one).\n"
			"You are offered a data partition for the image(s) only on a\n"
			"drive; -a skips the question.\n"
			"Config is looked up in ~/.config/fallbackimager,\n"
			"/etc/fallbackimager, then the project directory. CLI flags are\n"
			"written back to the user file, or to the project file when that\n"
			"is the copy that was loaded. TARGET is not stored.\n"
			"On boot: blockdevsro, then fallbackup.py.\n"
			"See man make-fbimage, README.md, DISCLAIMER and LICENSE.\n"
			"\n"
			"Disclaimer:\n"
			"Stable release. Provided AS IS, without warranty of any kind.\n"
			"Use at your own risk. No liability for data loss, evidence issues,\n"
			"or other damages, except where United States or European Union law\n"
			"does not allow that limit. You are responsible for lawful use,\n"
			"validation, and chain of custody. Software write-blocking is not a\n"
			"hardware write-blocker.\n"
		),
	)
	arg_parser.add_argument(
		"-a", "--data",
		action="store_true",
		help="On a whole disk, add a data partition without asking (ignored for image files)",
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
		help=f"Size of the system partition (default: {root_size_help})",
		metavar="SIZE",
	)
	arg_parser.add_argument(
		"-r", "--release",
		type=str,
		help=f"Debian release for debootstrap (default: {fb.inst('release') or 'stable'})",
		metavar="STRING",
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
		help=f"Size of the EFI partition (default: {fb.inst('efi_size') or '1GiB'})",
		metavar="SIZE",
	)
	arg_parser.add_argument(
		"target",
		type=Path,
		help="Image file or whole disk (last argument, not a partition, not stored)",
		metavar="TARGET",
	)
	args = arg_parser.parse_args()
	if args.config:
		fb = MakeFbimageConfig.load(args.config)
	fb.apply_cli(args)
	target = args.target.expanduser()
	if target.exists() and target.is_dir():
		raise SystemExit("TARGET is a directory: %s" % target)
	is_disk = target.exists() and target.is_block_device()
	if is_disk:
		_require_drive(target)
	efi_size = _part_size(args.efisize or fb.inst("efi_size") or "1GiB", "EFI size")
	root_size = _part_size(args.rootsize or fb.inst("root_size") or "1GiB", "system partition size")
	if is_disk:
		_confirm_drive(target)
		with_data = True if args.data else _offer_data()
		if with_data and str(args.rootsize or fb.inst("root_size") or "").strip() in ("", "100%"):
			raise SystemExit("A data partition needs -o/--rootsize (or defaults.root_size) less than 100%")
	else:
		with_data = False
	saved = fb.save()
	print("Wrote %s" % saved)

	coreutils = _coreutils()
	installer = Installer(
		name=args.name,
		efi_size=efi_size,
		root_size=root_size,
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
	if is_disk:
		print("Installing %s to %s" % (installer.name, installer.init_disk(target)))
	else:
		image_size = Installer.min_image_size(efi_size, root_size)
		installer.init_image(target, image_size)
		print("Installing %s to %s (%s)" % (
			installer.name,
			target,
			image_size.string(precision=0),
		))
	efi, root = installer.mount()
	print("Mounted system and EFI partitions to %s and %s" % (root, efi))
	with _spinner("Installing Debian system"):
		copied = installer.cp_root(path=args.local)
	print("Copied Debian base to %s" % copied)
	print("Generated fstab:\n%s" % installer.gen_fstab())
	print("Generated bootloader in %s" % installer.gen_boot())
	installer.gen_autostart()
	print("Generated autostart (blockdevsro, then acquire dialog)")
	print("Copied fallbackup.py to %s" % installer.cp_fallbackimager())
	print("Generated settings in %s" % installer.gen_settings(keymap=args.keymap, examiner=args.examiner))
	installer.umount()
	print("All done.")
	sys_exit(0)
