#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Run mkewf and/or chckewf from FallbackImager without the TUI.

--mkewf needs description (-D), evidence number (-E), and a case number
(-C or the target directory name). Examiner defaults to the login name.
--chckewf after --mkewf always uses -w.
"""

from __future__ import annotations

import sys
from getpass import getpass, getuser
from pathlib import Path
from time import sleep

from utils import CoreUtils, DetectBlockDevs, Mount
from utils.config import Config, Settings, _is_ewf_suffix, case_from_target_dir, format_target_path
from utils.ewf import EWFImager, EWFInspector
from utils.interfaces import BlckD
from utils.tools import find_tool

SPC_VALUES = (0, 16, 32, 64, 128, 256, 512, 1024, 2048, 4096, 8192, 16384, 32768)
BPS_VALUES = (0, 512, 1024, 2048, 4096)


def _die(msg: str, code: int = 2) -> None:
	print(msg, file=sys.stderr)
	raise SystemExit(code)


def _run_job(label: str, holder, lines_iter) -> int:
	print(label, flush=True)
	last_prog = False
	rc = 0
	try:
		for line in lines_iter:
			if line.startswith("..."):
				print(line, end="\r", flush=True)
				last_prog = True
			else:
				if last_prog:
					print(flush=True)
					last_prog = False
				print(line, flush=True)
	except KeyboardInterrupt:
		proc = getattr(holder, "ewf_proc", None)
		if proc and proc.poll() is None:
			try:
				proc.send_signal(2)
				proc.wait(timeout=2)
			except Exception:
				try:
					proc.kill()
				except Exception:
					pass
		if last_prog:
			print(flush=True)
		print("Stopped", file=sys.stderr)
		return 130
	if last_prog:
		print(flush=True)
	proc = getattr(holder, "ewf_proc", None)
	if proc is not None and proc.returncode is not None:
		rc = proc.returncode
	err = getattr(holder, "stderr", "") or ""
	if rc:
		print(err or ("exit %d" % rc), file=sys.stderr)
	elif err:
		print(err, file=sys.stderr)
		rc = 1
	return rc


def ensure_sudo(cu: CoreUtils) -> bool:
	"""Enable sudo. Ask for a password at most three times."""
	if CoreUtils.i_am_root() or cu.has_sudo():
		return True
	if CoreUtils.no_pw_sudo():
		try:
			cu.set_sudo()
			return True
		except OSError:
			pass
	for prompt in ("sudo password: ", "Wrong password, try again: ", "Last try: "):
		try:
			cu.set_sudo(password=getpass(prompt))
			return True
		except (OSError, EOFError, KeyboardInterrupt):
			continue
	return False


def apply_settings_from_args(settings: Settings, args) -> None:
	"""Copy CLI imaging options into last-run [settings] (not case/source/target)."""
	if args.examiner_name is not None:
		settings.examiner_name = args.examiner_name
	if args.notes is not None:
		settings.notes = args.notes
	if args.compression is not None:
		settings.compression = EWFImager.compression_level(args.compression)
	if args.jobs is not None:
		settings.jobs = EWFImager.calc_jobs(args.jobs)
	if args.segment_size is not None:
		settings.segment_size = EWFImager.segment_arg(args.segment_size)
	if args.retries is not None:
		settings.read_error_retries = int(args.retries)
	if args.media_type is not None:
		settings.media = args.media_type
	if args.sectors_at_once is not None:
		settings.sectors_per_chunk = int(args.sectors_at_once)
	if args.sector_size is not None:
		settings.bytes_per_sector = int(args.sector_size)
	settings.save()


def coerce_imaging_args(args) -> None:
	"""Validate numeric CLI options in place."""
	if args.sectors_at_once is not None:
		args.sectors_at_once = _int_choice(
			args.sectors_at_once, SPC_VALUES, "--sectors_at_once / -b",
		)
	if args.sector_size is not None:
		args.sector_size = _int_choice(
			args.sector_size, BPS_VALUES, "--sector_size / -P",
		)
	if args.retries is not None:
		try:
			args.retries = int(args.retries)
		except (TypeError, ValueError):
			_die("--retries / -r must be an integer")
		if args.retries < 0:
			_die("--retries / -r must be >= 0")


def _int_choice(value, allowed: tuple[int, ...], name: str) -> int:
	try:
		n = int(value)
	except (TypeError, ValueError):
		_die("%s must be an integer" % name)
	if n not in allowed:
		_die("%s must be one of: %s" % (name, ", ".join(str(x) for x in allowed)))
	return n


def _source_ok(path: Path) -> bool:
	try:
		return path.is_block_device() or (path.is_file() and not path.is_dir())
	except OSError:
		return False


def _fmt_new_dev(dev, info: dict) -> str:
	size = info.get("size")
	size_s = size.string() if hasattr(size, "string") else str(size or "")
	line = "%s : %s, %s" % (dev, info.get("type") or "", size_s)
	line = line.rstrip(" ,")
	for key in ("fstype", "label", "vendor", "model"):
		if info.get(key):
			line += ", %s" % info[key]
	return line


def _stop_blckd(blckd: BlckD | None, warn: bool = True) -> None:
	if not blckd:
		return
	try:
		alive = blckd.is_alive()
	except Exception:
		alive = False
	try:
		blckd.stop()
	except Exception:
		pass
	if warn and alive:
		print()
		print("Writeblocker off: already attached devices stay as they are")
		print(flush=True)


def _start_blckd_wait(cu: CoreUtils) -> BlckD | None:
	"""Start blckd for a plug-in wait. Asks sudo if needed."""
	blckd = BlckD(cu)
	if not blckd.is_available():
		print("blckd not found; write block unavailable", file=sys.stderr)
		return None
	if not CoreUtils.i_am_root():
		if not ensure_sudo(cu):
			_die("Need sudo to start writeblocker", 1)
	try:
		blckd.stop()
	except Exception:
		pass
	if blckd.start():
		return blckd
	print("blckd failed to start", file=sys.stderr)
	return None


def wait_plugged_device(cu: CoreUtils, what: str) -> Path:
	"""Start blckd, wait for a new block device, stop blckd, then ask which one."""
	print()
	print(what.upper())
	print("=" * max(8, len(what)))
	print()
	blckd = _start_blckd_wait(cu)
	if blckd and blckd.is_alive():
		print("Writeblocker on: new block devices will be set read-only")
		print()
	print("Attach %s drive or press Ctrl+C to abort" % what, flush=True)
	print("Waiting...", flush=True)
	blockdevs = DetectBlockDevs()
	new_devs = {}
	try:
		while True:
			if blockdevs.get_new():
				print("Device detected, waiting for it to settle...", flush=True)
				sleep(2)
				new_devs = blockdevs.get_new()
				if new_devs:
					break
			sleep(1)
	except KeyboardInterrupt:
		_stop_blckd(blckd)
		_die("Aborted, no %s was plugged in" % what, 130)
	_stop_blckd(blckd)
	print()
	print("Newly attached block devices:")
	for dev in new_devs:
		print("  %s" % _fmt_new_dev(dev, new_devs.get(dev) or {}))
	print()
	print(
		"Type the kernel name of the %s disk or partition, "
		"for example sda or sda1." % what
	)
	while True:
		try:
			raw = input("/dev/: ").strip()
		except (KeyboardInterrupt, EOFError):
			_die("Aborted, no %s selected" % what, 130)
		if not raw:
			continue
		if raw.startswith("/dev/"):
			p = Path(raw)
		else:
			p = Path("/dev") / raw.lstrip("/")
		if p in new_devs:
			return p
		print("Invalid %s device: %s" % (what, p))
		print("Try again (sda, sda1, ...) or press Ctrl+C to abort")


def _mount_destination(cu: CoreUtils, dest: Path) -> tuple[Path, Mount | None]:
	"""Use a block device as a destination directory. Mount read-write if needed."""
	if not dest.is_block_device():
		_die("Not a block device: %s" % dest, 1)
	mps = tuple(cu.get_mountpoints_of(dest))
	if mps:
		return mps[0], None
	if not CoreUtils.i_am_root() and not cu.has_sudo():
		if not ensure_sudo(cu):
			_die("Need sudo to mount the destination", 1)
	if cu.is_ro(dest):
		print()
		print("WARNING")
		print("Device %s is currently read-only" % dest)
		print()
		try:
			ans = input(
				"Mount read-write? This may set the parent rw. (yes/no): "
			).strip().lower()
		except (KeyboardInterrupt, EOFError):
			_die("Aborted", 130)
		if ans not in ("y", "yes"):
			_die("Operation cancelled", 1)
		rw: bool | str = "force"
	else:
		rw = True
	try:
		mount = Mount(dest, cu, rw=rw)
	except Exception as e:
		_die(str(e), 1)
	print("Destination mounted at %s" % mount.mnt, flush=True)
	return mount.mnt, mount


def _maybe_unmount(mount: Mount | None) -> None:
	if mount is None:
		return
	try:
		ans = input("Unmount %s? (yes/no): " % mount.dev).strip().lower()
	except (KeyboardInterrupt, EOFError):
		return
	if ans in ("y", "yes"):
		try:
			mount.umount()
			print("Unmounted %s" % mount.dev, flush=True)
		except Exception as e:
			print(str(e), file=sys.stderr)


def _strip_ewf_suffix(path: Path) -> Path:
	if _is_ewf_suffix(path):
		return path.with_suffix("")
	return path


def _ensure_target_parent(path: Path) -> None:
	parent = path.parent if path.parent != Path("") else Path(".")
	if not EWFImager.check_destination(parent if parent != Path(".") else path):
		_die("Refusing that destination path: %s" % path)
	try:
		parent.mkdir(parents=True, exist_ok=True)
	except OSError as e:
		_die(str(e))


def _resolve_acquire_target(
	cu: CoreUtils,
	dest: Path,
	case: str,
	evidence: str,
	description: str,
	examiner: str,
	config: Config,
) -> tuple[Path | None, Path | None, Mount | None, str]:
	"""Match the TUI Target field: directory, file path without .E01, or block device.

	If -C is omitted and -t does not exist yet, create it as the case directory
	and use its name as the case number.
	"""
	dest = Path(dest).expanduser()
	mount = None
	try:
		is_blk = dest.exists() and dest.is_block_device()
		is_dir = dest.exists() and dest.is_dir()
		is_file = dest.exists() and dest.is_file()
	except OSError:
		is_blk = False
		is_dir = False
		is_file = False
	if is_blk:
		dest, mount = _mount_destination(cu, dest)
		is_dir = True
	if not case and not is_dir and not is_blk and not is_file and not _is_ewf_suffix(dest):
		try:
			dest.mkdir(parents=True, exist_ok=True)
			is_dir = dest.is_dir()
		except OSError as e:
			_die(str(e))
	if not case:
		case = case_from_target_dir(dest)
	if is_dir:
		if not case:
			_die("Cannot use / as parent")
		rel = format_target_path(
			config.target_path_template(), case, evidence, description, examiner,
		)
		target_file = dest / rel
		_ensure_target_parent(target_file)
		return target_file, None, mount, case
	dest = _strip_ewf_suffix(dest)
	_ensure_target_parent(dest)
	return dest, None, None, case


def _start_blckd(config: Config, cu: CoreUtils) -> BlckD | None:
	if not config.start_writeblocker():
		return None
	blckd = BlckD(cu)
	if not blckd.is_available():
		print("blckd not found; write block unavailable", file=sys.stderr)
		return None
	if not CoreUtils.i_am_root():
		if not ensure_sudo(cu):
			_die("Need sudo to start writeblocker", 1)
	try:
		blckd.stop()
	except Exception:
		pass
	if blckd.start():
		print("Writeblocker on: new block devices are read-only", flush=True)
		return blckd
	print("blckd failed to start", file=sys.stderr)
	return blckd


def run_direct(config: Config, args, title: str | None = None) -> int:
	"""Run mkewf and/or chckewf. --mkewf first, then -k/--chckewf."""
	if title:
		print(title, flush=True)
		print(flush=True)
	do_make = bool(args.mkewf)
	do_check = bool(args.chckewf)
	if not do_make and not do_check:
		_die("Need --mkewf and/or -k/--chckewf to skip the TUI")

	coerce_imaging_args(args)
	settings = Settings(config)
	cu = CoreUtils(sudo=False)
	imager = None
	mount = None
	rc = 0
	try:
		if do_make:
			rc, imager, mount = _run_mkewf(config, settings, args, cu)
			if rc:
				return rc
		if do_check:
			rc = _run_chckewf(config, settings, args, cu, imager)
			return rc
		if imager is not None:
			try:
				imager.write_infos()
			finally:
				imager.close_log()
				imager.own_output()
		return rc
	finally:
		_maybe_unmount(mount)


def _run_mkewf(
	config: Config, settings: Settings, args, cu: CoreUtils
) -> tuple[int, EWFImager | None, Mount | None]:
	if not find_tool("mkewf"):
		_die("mkewf not found", 1)
	desc = (args.description or "").strip()
	evidence = (args.evidence_number or "").strip()
	examiner = (args.examiner_name or "").strip() or str(
		getattr(settings, "examiner_name", "") or getuser().upper()
	)
	if not desc:
		_die("Description required for --mkewf (-D / --description)")
	if not evidence:
		_die("Evidence number required for --mkewf (-E / --evidence_number)")
	if not examiner:
		_die("Examiner required for --mkewf (-e / --examiner_name)")

	dest = Path(args.target).expanduser() if args.target is not None else Path.cwd()
	case_cli = (args.case_number or "").strip()
	if not case_cli and not case_from_target_dir(dest):
		_die("Case number required for --mkewf (-C / --case_number, or a named target directory)")

	if args.source is None:
		source = wait_plugged_device(cu, "source")
		args.source = source
	else:
		source = Path(args.source).expanduser()
		if not _source_ok(source):
			_die("Source must be an existing file or block device: %s" % source)

	target_file, target_dir, mount, case = _resolve_acquire_target(
		cu, dest, case_cli, evidence, desc, examiner, config,
	)
	if not case:
		_die("Case number required for --mkewf (-C / --case_number, or a named target directory)")

	apply_settings_from_args(settings, args)
	blckd = _start_blckd(config, cu)
	try:
		if not CoreUtils.i_am_root() and not CoreUtils.are_readable([source]):
			if not ensure_sudo(cu):
				_die("Need sudo to read the source", 1)
		imager = EWFImager(
			source,
			case_number=case,
			evidence_number=evidence,
			description=desc,
			examiner_name=examiner,
			notes=(args.notes if args.notes is not None else settings.notes) or "",
			media_type=args.media_type or settings.media or "fixed",
			segment_size=args.segment_size or settings.segment_size,
			compression=args.compression if args.compression is not None else settings.compression,
			jobs=args.jobs if args.jobs is not None else settings.jobs,
			target_file=target_file,
			target_dir=target_dir,
			config=config,
			coreutils=cu,
		)
		args.target = imager.target_file
		imager.start_log()
		try:
			rc = _run_job("Acquiring (mkewf)...", imager, imager.acquire())
			if rc:
				try:
					imager.write_infos()
				finally:
					imager.close_log()
					imager.own_output()
				return rc, None, mount
			return rc, imager, mount
		except Exception as e:
			try:
				imager.close_log()
				imager.own_output()
			except Exception:
				pass
			_die(str(e), 1)
	finally:
		_stop_blckd(blckd, warn=False)
	return 1, None, mount


def _run_chckewf(
	config: Config, settings: Settings, args, cu: CoreUtils, imager: EWFImager | None
) -> int:
	if not find_tool("chckewf"):
		_die("chckewf not found", 1)
	apply_settings_from_args(settings, args)
	jobs = args.jobs if args.jobs is not None else settings.jobs
	if imager is not None:
		try:
			rc = _run_job("Verifying (chckewf)...", imager, imager.verify(write_report=True))
			try:
				imager.write_infos()
			finally:
				imager.close_log()
				imager.own_output()
			return rc
		except Exception as e:
			try:
				imager.close_log()
				imager.own_output()
			except Exception:
				pass
			_die(str(e), 1)
	target = args.target if args.target is not None else args.source
	if target is None:
		_die("Image path required for -k / --chckewf (-t / --target or SOURCE)")
	return _verify_path(config, cu, Path(target).expanduser(), jobs)


def _verify_path(config: Config, cu: CoreUtils, target: Path, jobs) -> int:
	insp = EWFInspector(
		target,
		write_report=True,
		jobs=jobs,
		config=config,
		coreutils=cu,
	)
	insp.start_log()
	try:
		rc = _run_job("Verifying (chckewf)...", insp, insp.verify())
		insp.close_log()
		insp.own_output()
		return rc
	except Exception as e:
		try:
			insp.close_log()
			insp.own_output()
		except Exception:
			pass
		_die(str(e), 1)
	return 1
