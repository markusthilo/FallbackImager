#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Run mkewf and/or chckewf from CLI flags without the TUI.

--mkewf needs description (-D), evidence number (-E), and a case number
(-C or the target directory name). Examiner defaults to the login name.
--chckewf after --mkewf always runs the verify; chckewf appends
<target>.txt and <target>.json.
"""

from __future__ import annotations

import sys
from getpass import getuser
from pathlib import Path
from time import sleep

from . import CoreUtils, DetectBlockDevs, Mount
from .config import Config, Settings, _is_ewf_suffix, case_from_target_dir, format_target_path
from .ewf import EWFImager, EWFInspector, strip_ewf_ext
from .interfaces import BlckD, install_blckd_cleanup, stop_all_blckd
from .pick import pick, pick_yes_no
from .tools import find_tool

SPC_VALUES = (0, 16, 32, 64, 128, 256, 512, 1024, 2048, 4096, 8192, 16384, 32768)
BPS_VALUES = (0, 512, 1024, 2048, 4096)


def _die(msg: str, code: int = 2) -> None:
	print(msg, file=sys.stderr)
	raise SystemExit(code)


def _warn_blckd(detail: str) -> None:
	"""Stand-out notice when blckd does not start. Acquisition still continues."""
	print(file=sys.stderr)
	print("WARNING", file=sys.stderr)
	print(detail, file=sys.stderr)
	print("New disks will not be set read-only.", file=sys.stderr)
	print(file=sys.stderr)


def _int_choice(value, allowed: tuple[int, ...], name: str) -> int:
	try:
		n = int(value)
	except (TypeError, ValueError):
		_die("%s must be an integer" % name)
	if n not in allowed:
		_die("%s must be one of: %s" % (name, ", ".join(str(x) for x in allowed)))
	return n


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


class CliJob:
	"""Run mkewf and/or chckewf from argparse flags without the TUI."""

	def __init__(self, config: Config, args):
		self.config = config
		self.args = args
		self.settings = Settings(config)
		self.cu = CoreUtils(sudo=False)
		self.imager: EWFImager | None = None
		self.mount: Mount | None = None

	def run(self, title: str | None = None) -> int:
		if title:
			print(title, flush=True)
			print(flush=True)
		do_make = bool(self.args.mkewf)
		do_check = bool(self.args.chckewf)
		if not do_make and not do_check:
			_die("Need --mkewf and/or -k/--chckewf to skip the TUI")
		coerce_imaging_args(self.args)
		rc = 0
		install_blckd_cleanup()
		try:
			if do_make:
				rc = self._run_mkewf()
				if rc:
					return rc
			if do_check:
				if self.imager is not None:
					self.imager.close_log()
				return self._run_chckewf()
			if self.imager is not None:
				try:
					self.imager.write_infos()
				finally:
					self.imager.close_log()
					self.imager.own_output()
			return rc
		finally:
			stop_all_blckd()
			self._maybe_unmount()

	def apply_settings(self) -> None:
		args = self.args
		settings = self.settings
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

	def _stop_blckd(self, blckd: BlckD | None, warn: bool = True) -> None:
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

	def _start_blckd_wait(self) -> BlckD | None:
		blckd = BlckD(self.cu)
		if not blckd.is_available():
			_warn_blckd("blckd not found; write block unavailable")
			return None
		if not CoreUtils.i_am_root():
			if not self.cu.ensure_sudo():
				_die("Need sudo to start writeblocker", 1)
		try:
			blckd.stop()
		except Exception:
			pass
		if blckd.start():
			return blckd
		_warn_blckd("blckd failed to start")
		return None

	def wait_plugged_device(self, what: str) -> Path:
		print()
		print(what.upper())
		print("=" * max(8, len(what)))
		print()
		blckd = self._start_blckd_wait()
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
			self._stop_blckd(blckd)
			_die("Aborted, no %s was plugged in" % what, 130)
		self._stop_blckd(blckd)
		devs = list(new_devs)
		if not devs:
			_die("Aborted, no %s was plugged in" % what, 130)
		labels = [_fmt_new_dev(d, new_devs.get(d) or {}) for d in devs]
		try:
			idx = pick(labels, title="Select %s (Up/Down, Enter)" % what)
		except (KeyboardInterrupt, EOFError):
			_die("Aborted, no %s selected" % what, 130)
		return Path(devs[idx])

	def _mount_destination(self, dest: Path) -> Path:
		if not dest.is_block_device():
			_die("Not a block device: %s" % dest, 1)
		mps = tuple(self.cu.get_mountpoints_of(dest))
		if mps:
			return mps[0]
		if not CoreUtils.i_am_root() and not self.cu.has_sudo():
			if not self.cu.ensure_sudo():
				_die("Need sudo to mount the destination", 1)
		if self.cu.is_ro(dest):
			print()
			print("WARNING")
			print("Device %s is currently read-only" % dest)
			print()
			try:
				ok = pick_yes_no(
					"Mount read-write? This may set the parent rw.",
					default=False,
				)
			except (KeyboardInterrupt, EOFError):
				_die("Aborted", 130)
			if not ok:
				_die("Operation cancelled", 1)
			rw: bool | str = "force"
		else:
			rw = True
		try:
			self.mount = Mount(dest, self.cu, rw=rw)
		except Exception as e:
			_die(str(e), 1)
		print("Destination mounted at %s" % self.mount.mnt, flush=True)
		return self.mount.mnt

	def _maybe_unmount(self) -> None:
		mount = self.mount
		if mount is None:
			return
		try:
			ok = pick_yes_no("Unmount %s?" % mount.dev, default=True)
		except (KeyboardInterrupt, EOFError):
			return
		if ok:
			try:
				mount.umount()
				print("Unmounted %s" % mount.dev, flush=True)
			except Exception as e:
				print(str(e), file=sys.stderr)

	def _ensure_target_parent(self, path: Path) -> None:
		parent = path.parent if path.parent != Path("") else Path(".")
		if not EWFImager.check_destination(parent if parent != Path(".") else path):
			_die("Refusing that destination path: %s" % path)
		try:
			parent.mkdir(parents=True, exist_ok=True)
		except OSError as e:
			_die(str(e))

	def _resolve_acquire_target(
		self,
		dest: Path,
		case: str,
		evidence: str,
		description: str,
		examiner: str,
	) -> tuple[Path | None, Path | None, str]:
		dest = Path(dest).expanduser()
		self.mount = None
		try:
			is_blk = dest.exists() and dest.is_block_device()
			is_dir = dest.exists() and dest.is_dir()
			is_file = dest.exists() and dest.is_file()
		except OSError:
			is_blk = False
			is_dir = False
			is_file = False
		if is_blk:
			dest = self._mount_destination(dest)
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
				self.config.target_path_template(), case, evidence, description, examiner,
			)
			target_file = dest / rel
			self._ensure_target_parent(target_file)
			return target_file, None, case
		dest = strip_ewf_ext(dest)
		self._ensure_target_parent(dest)
		return dest, None, case

	def _start_blckd(self) -> BlckD | None:
		if not self.config.start_writeblocker():
			return None
		blckd = BlckD(self.cu)
		if not blckd.is_available():
			_warn_blckd("blckd not found; write block unavailable")
			return None
		if not CoreUtils.i_am_root():
			if not self.cu.ensure_sudo():
				_die("Need sudo to start writeblocker", 1)
		try:
			blckd.stop()
		except Exception:
			pass
		if blckd.start():
			print("Writeblocker on: new block devices are read-only", flush=True)
			return blckd
		_warn_blckd("blckd failed to start")
		return blckd

	def _run_mkewf(self) -> int:
		args = self.args
		settings = self.settings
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
			source = self.wait_plugged_device("source")
			args.source = source
		else:
			source = Path(args.source).expanduser()
			if not _source_ok(source):
				_die("Source must be an existing file or block device: %s" % source)

		target_file, target_dir, case = self._resolve_acquire_target(
			dest, case_cli, evidence, desc, examiner,
		)
		if not case:
			_die("Case number required for --mkewf (-C / --case_number, or a named target directory)")

		self.apply_settings()
		blckd = None
		try:
			blckd = self._start_blckd()
			if not CoreUtils.i_am_root() and not CoreUtils.are_readable([source]):
				if not self.cu.ensure_sudo():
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
				config=self.config,
				coreutils=self.cu,
			)
			self.imager = imager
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
					self.imager = None
					return rc
				return rc
			except Exception as e:
				try:
					imager.close_log()
					imager.own_output()
				except Exception:
					pass
				_die(str(e), 1)
		finally:
			self._stop_blckd(blckd, warn=False)
		return 1

	def _run_chckewf(self) -> int:
		args = self.args
		settings = self.settings
		if not find_tool("chckewf"):
			_die("chckewf not found", 1)
		self.apply_settings()
		jobs = args.jobs if args.jobs is not None else settings.jobs
		imager = self.imager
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
		return self._verify_path(Path(target).expanduser(), jobs)

	def _verify_path(self, target: Path, jobs) -> int:
		insp = EWFInspector(
			target,
			write_report=True,
			jobs=jobs,
			config=self.config,
			coreutils=self.cu,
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
