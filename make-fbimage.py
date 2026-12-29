#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build a bootable FallbackImager USB with Debian amd64.

The image is meant to boot on any amd64 machine. mkewf, chckewf and
blockdevsro are compiled here with baseline x86-64 flags, separate from
./make-bin.sh (those binaries are for the host that runs gcc).
GPT: EFI, system, optional data partition for mkewf.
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
	root_size_help = fb.inst("root_size") or "8GiB"
	if isinstance(root_size_help, str) and "%" in root_size_help:
		root_size_help = root_size_help.replace("%", "%%")
	arg_parser = ArgumentParser(
		description=f"FallbackImager boot image builder v{__version__}",
		formatter_class=RawDescriptionHelpFormatter,
		epilog=(
			"TARGET is an image file or a whole disk, not a partition.\n"
			"See man make-fbimage.\n"
		),
	)
	arg_parser.add_argument(
		"-a", "--data",
		action="store_true",
		help="Add a data partition on a disk",
	)
	arg_parser.add_argument(
		"-b", "--buname",
		type=str,
		help=f"Data partition label (default: {fb.inst('bu_name') or 'DATA'})",
		metavar="STRING",
	)
	arg_parser.add_argument(
		"-c", "--config",
		type=Path,
		help="Config file",
		metavar="FILE",
	)
	arg_parser.add_argument(
		"-d", "--download",
		action="store_true",
		help="Download Debian",
	)
	arg_parser.add_argument(
		"-e", "--examiner",
		type=str,
		help="Examiner name",
		metavar="STRING",
	)
	arg_parser.add_argument(
		"-f", "--fs",
		type=str,
		help=f"Data filesystem (default: {fb.inst('bu_fs') or 'ntfs'})",
		metavar="STRING",
	)
	arg_parser.add_argument(
		"-l", "--local",
		type=Path,
		help="Debootstrap cache",
		metavar="DIRECTORY",
	)
	arg_parser.add_argument(
		"-k", "--keymap",
		type=str,
		help=f"Keymap (default: {fb.inst('keymap') or 'us'})",
		metavar="STRING",
	)
	arg_parser.add_argument(
		"-n", "--name",
		type=str,
		help=f"System partition name (default: {fb.inst('root_name') or 'FALLBACKIMAGER'})",
		metavar="STRING",
	)
	arg_parser.add_argument(
		"-o", "--rootsize",
		type=str,
		help=f"System partition size (default: {root_size_help})",
		metavar="SIZE",
	)
	arg_parser.add_argument(
		"-r", "--release",
		type=str,
		help=f"Debian release (default: {fb.inst('release') or 'stable'})",
		metavar="STRING",
	)
	arg_parser.add_argument(
		"-s", "--size",
		type=str,
		help="Image file size",
		metavar="SIZE",
	)
	arg_parser.add_argument(
		"-u", "--url",
		type=str,
		help="Debian mirror",
		metavar="URL",
	)
	arg_parser.add_argument(
		"-z", "--efisize",
		type=Size,
		help=f"EFI partition size (default: {fb.inst('efi_size') or '1GiB'})",
		metavar="SIZE",
	)
	arg_parser.add_argument(
		"target",
		type=Path,
		help="Image file or whole disk",
		metavar="TARGET",
	)
	args = arg_parser.parse_args()
	if args.config:
		fb = MakeFbimageConfig.load(args.config)
	fb.apply_cli(args)
	print("Compiling image tools")
	try:
		image_tools = Installer.build_image_tools()
	except (FileNotFoundError, ChildProcessError) as e:
		raise SystemExit(str(e))
	print("Image tools:")
	for name in Installer.TOOLS:
		print("  %s: %s" % (name, image_tools[name]))
	target = args.target.expanduser()
	if target.exists() and target.is_dir():
		raise SystemExit("TARGET is a directory: %s" % target)
	is_disk = target.exists() and target.is_block_device()
	if is_disk:
		_require_drive(target)
	efi_size = _part_size(args.efisize or fb.inst("efi_size") or "1GiB", "EFI size")
	root_size = _part_size(args.rootsize or fb.inst("root_size") or "1GiB", "system partition size")
	if args.size is not None and is_disk:
		raise SystemExit("-s/--size cannot be used with a physical block device")
	if is_disk:
		_confirm_drive(target)
		with_data = True if args.data else _offer_data()
		if with_data and str(args.rootsize or fb.inst("root_size") or "").strip() in ("", "100%"):
			raise SystemExit("A data partition needs -o/--rootsize (or defaults.root_size) less than 100%")
		image_size = None
	else:
		with_data = False
		min_parts = efi_size + root_size
		if args.size is not None:
			image_size = _part_size(args.size, "image size")
			if int(image_size) < int(min_parts):
				raise SystemExit(
					"Image size %s is smaller than EFI %s plus system %s"
					% (
						image_size.string(precision=0),
						efi_size.string(precision=0),
						root_size.string(precision=0),
					)
				)
			min_image = Installer.min_image_size(efi_size, root_size)
			if int(image_size) < int(min_image):
				raise SystemExit(
					"Image size %s (%d bytes) is too small for EFI %s plus system %s plus GPT (need %d bytes)"
					% (
						image_size.string(precision=0),
						int(image_size),
						efi_size.string(precision=0),
						root_size.string(precision=0),
						int(min_image),
					)
				)
		else:
			image_size = Installer.min_image_size(efi_size, root_size)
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
	print("Verified Debian runtime commands and tools")
	print("Installed on the Debian system:")
	print("  /opt/fallbackimager/mkewf  /usr/bin/mkewf")
	print("  /opt/fallbackimager/chckewf  /usr/bin/chckewf")
	print("  /opt/fallbackimager/blockdevsro  /usr/sbin/blockdevsro")
	print("Generated settings in %s" % installer.gen_settings(keymap=args.keymap, examiner=args.examiner))
	installer.umount()
	print("All done.")
	sys_exit(0)
