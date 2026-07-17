#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
from pathlib import Path
from getpass import getuser
from subprocess import Popen, PIPE
from typing import Generator
from __version__ import __version__
from . import CoreUtils, ProcThread
from .size import Size
from .config import Config, Settings
from .json import Json

__user__ = getuser()

class EWFImager:
	"""Acquire E01/EWF image"""

	BLCKDEV_INFO = {
		"Type": "type",
		"Size": "size",
		"Vendor": "vendor",
		"Model": "model",
		"Revision": "rev",
		"Serial number": "serial",
		"Label": "label",
		"Filesystem Type": "fstype"
	}

	@staticmethod
	def check_destination(destination: Path | str | None) -> Path | None:
		"""Check destination, return None if invalid"""
		if not destination:
			return
		destination = Path(destination)
		if (
			destination in (	# only subdirs are valid
				Path("/"),
				Path("/dev"),
				Path("/media"),
				Path("/root"),
				Path("/run"),
				Path("/srv"),
				Path("/tmp"),
				Path("/var")
			)	# forbidden trees
			or destination.is_relative_to(Path("/bin"))
			or destination.is_relative_to(Path("/boot"))
			or destination.is_relative_to(Path("/etc"))
			or destination.is_relative_to(Path("/lib"))
			or destination.is_relative_to(Path("/lib64"))
			or destination.is_relative_to(Path("/opt"))
			or destination.is_relative_to(Path("/proc"))
			or destination.is_relative_to(Path("/sbin"))
			or destination.is_relative_to(Path("/sys"))
			or destination.is_relative_to(Path("/usr"))
		):
			return
		return destination

	@staticmethod
	def calc_jobs(arg: str|int) -> int:
		"""Calculate number of jobs/threads"""
		n = CoreUtils.nproc()
		if isinstance(arg, int):
			if arg > n:
				raise ValueError(f"Number of jobs/threads cannot be greater than number of CPU threads: {arg} > {n}")
			return arg
		arg = arg.strip()
		if arg[0] == "/":
			arg = n / int(arg[1:])
		return int(arg)

	def __init__(self, source: Path | str,
		case_number: str | None = None,
		evidence_number: str | None = None,
		description: str | None = None,
		examiner_name: str | None = None,
		notes: str | None = None,
		media_type: str | None = None,
		segment_size: str | int | Size | None = None,
		compression: str | None = None,
		jobs: str | int | None = None,
		target_file: Path | str | None = None,
		target_dir: Path | str | None = None,
		add_options: list[str | Path] | None = None,
		config: Config | None = None,
		coreutils: CoreUtils | None = None
	):
		self._config = config if config else Config()
		self._settings = Settings(self._config)
		self._cu = coreutils if coreutils else CoreUtils()
		self.source = Path(source)	# source block devices or files
		self.case_number = case_number if case_number else self._settings.case_number
		self.evidence_number = evidence_number if evidence_number else self._settings.evidence_number
		self.description = description if description else self._settings.description
		self.examiner_name = examiner_name if examiner_name else self._settings.examiner_name if self._settings.examiner_name else __user__.upper()
		self.notes = notes if notes else self._settings.notes
		self.media_type = media_type if media_type else "fixed"
		self.segment_size = segment_size if segment_size else self._settings.segment_size
		self.compression = compression if compression else self._settings.compression
		self.jobs = self.calc_jobs(jobs if jobs else self._settings.jobs)
		self._add_options = add_options
		if target_file:
			self.target_file = Path(target_file)
			self.target_dir = self.target_file.parent
			self.log_file = self.target_file.with_suffix(".log")
			self.json_file = self.target_file.with_suffix(".json")
		elif target_dir:
			self.target_dir = Path(target_dir, self._gen_path(self._config.ewf.directory))
			self.target_file = self.target_dir / self._gen_path(self._config.ewf.filename)
			self.log_file = self.target_dir / self._gen_path(self._config.ewf.log_file)
			self.json_file = self.target_dir / self._gen_path(self._config.ewf.json_file)
		else:
			self.target_dir = Path().cwd()
			self.target_file = self.target_dir / "image"
			self.log_file = self.target_file.with_suffix(".log")
			self.json_file = self.target_file.with_suffix(".json")
		self._logfh = None
		self.source_size = None
		self.stderr = ""
		self.infos = Json(self.json_file)
		self.infos["application"] = f"EWFImager {__version__}"
		self.infos["host"] = self._cu.get_host()
		self.infos["examiner_user"] = __user__
		self.infos["case_number"] = self.case_number if self.case_number else ""
		self.infos["evidence_number"] = self.evidence_number if self.evidence_number else ""
		self.infos["description"] = self.description if self.description else ""
		self.infos["examiner_name"] = self.examiner_name
		self.infos["notes"] = self.notes if self.notes else ""
		self.infos["source"] = f"{self.source}"
		self.infos["media_type"] = self.media_type
		self.infos["target"] = f"{self.target_file}*"

	def start_log(self) -> None:
		"""Make destination directory and open new log file"""
		self.target_dir.mkdir(parents=True, exist_ok=True)
		self._logfh = self.log_file.open("w")
		self.log(self.infos["application"])
		self.log(f"Host: {self.infos['host']}")
		self.log(f"Source: {self.source}")

	def log(self, msg: str) -> None:
		"""Log message"""
		if self._logfh and msg:
			print(msg, file=self._logfh)
		return msg

	def close_log(self) -> None:
		"""Close log file"""
		if self._logfh:
			self._logfh.close()

	def _gen_path(self, arg: str) -> Path:
		string = arg.replace("%C", self.case_number).replace("%D", self.description)
		string = string.replace("%e", self.examiner_name).replace("%E", self.evidence_number)
		return Path(self._cu.pathable(string))

	def _basic_options(self) -> list[str, ...]:
		"""Generate base options"""
		opts = list[str]()
		if self._config.ewf.codepage:
			opts.extend(["-A", self._config.ewf.codepage])
		if self._config.ewf.process_buffer_size:
			opts.extend(["-p", f"{self._config.ewf.process_buffer_size}"])
		if self._config.ewf.use_chunk_data:
			opts.append("-x")
		return opts

	def _acquire_options(self) -> list[str, ...]:
		"""Generate options for ewfacquire and ewfacquirestream"""
		opts = ["-u"] + self._basic_options()
		if self._config.ewf.sectors_per_chunk:
			opts.extend(["-b", f"{self._config.ewf.sectors_per_chunk}"])
		if self.compression and self.compression != "none":
			opts.extend(["-c", self.compression])
		if self._config.ewf.file_format and self._config.ewf.file_format != "encase6":
			opts.extend(["-f", self._config.ewf.file_format])
		if self._config.ewf.digest_type:
			opts.extend(["-d", self._config.ewf.digest_type])
		if self._config.ewf.error_granularity:
			opts.extend(["-g", f"{self._config.ewf.error_granularity}"])
		if self.jobs:
			opts.extend(["-j", f"{self.jobs}"])
		if self._config.ewf.read_error_retries:
			opts.extend(["-r", f"{self._config.ewf.read_error_retries}"])
		if self._config.ewf.swap_byte_pairs:
			opts.append("-s")
		if isinstance(self.segment_size, int) or isinstance(self.segment_size, Size):
			segment_size = Size(self.segment_size)
		elif self.segment_size.startswith("/"):
			quot, size_step = self.segment_size[1:].split(":", 1)
			segment_size = self.source_size / int(quot)
			size_step = Size(size_step)
			if segment_size < size_step:
				segment_size = size_step
		else:
			segment_size = Size(self._segment_size)
		if segment_size != Size("1.4GiB"):
			opts.extend(["-S", f"{segment_size.string()}"])
		opts.extend(["-t", f"{self.target_file}"])
		if self._config.ewf.zero_sectors:
			opts.append("-w")
		if self.case_number:
			opts.extend(["-C", self.case_number])
		if self.examiner_name:
			opts.extend(["-e", self.examiner_name])
		if self.evidence_number:
			opts.extend(["-E", self.evidence_number])
		if self.description:
			opts.extend(["-D", self.description])
		if self.notes:
			opts.extend(["-N", self.notes])
		if self.media_type != "fixed":
			opts.extend(["-m", self.media_type])
		if self._config.ewf.bytes_per_sector:
			opts.extend(["-P", f"{self._config.ewf.bytes_per_sector}"])
		if self._add_options:
			opts.extend(self._add_options)
		return opts

	def _get_source_info(self) -> None:
		"""Get source information"""
		self.source_size = Size(self.source)	# get size of source
		self.log(f"Size: {self.source_size}")
		self.infos["source_size"] = f"{self.source_size}"
		if self.source.is_block_device():
			lsblk = self._cu.lsblk(self.source)
			self.log("\n".join(f"{label}: {lsblk[self.source][key]}" for label, key in self.BLCKDEV_INFO.items()))
			self.log(self._cu.fdisk_l(self.source))
			self.infos["type"] = "block device"
		elif self.source.is_file():
			file_type = self._cu.file(self.source)
			self.log(f"Type: {file_type}")
			self.infos["type"] = file_type
		else:
			raise ValueError(f"Not a block device or a file: {self.source}")

	def ewfacquire(self) -> Generator[str, ...]:
		"""Run ewfacquire"""
		self._get_source_info()
		self.ewf_cmd = [self._config.ewf.acquire_executable]
		self.ewf_cmd.extend(self._acquire_options())
		self.ewf_cmd.append(f"{self.source}")
		self.ewf_proc = self._cu.popen(self.ewf_cmd)
		status_line = ""
		for stdout in self.ewf_proc.stdout:
			if line := stdout.strip():
				if line.startswith("Status: at "):
					status_line = line.lstrip("Status: at ").rstrip(".")
					continue
				if line.startswith("acquired "):
					continue
				if line.startswith("completion in "):
					yield f"... {status_line}, {line.split(' (', 1)[0]} "
					continue
				if line.startswith("Acquiry completed "):
					yield f"\n{self.log(line)}"
					continue
				if line.startswith("MD5 hash calculated "):
					self.infos["acquire_md5"] = line.split(":")[1].strip()
					yield self.log(line)
					continue
				if line.startswith("SHA1 hash calculated "):
					self.infos["acquire_sha1"] = line.split(":")[1].strip()
					yield self.log(line)
					continue
				if line.startswith("SHA256 hash calculated "):
					self.infos["acquire_sha256"] = line.split(":")[1].strip()
					yield self.log(line)
					continue
				if line.startswith("ewfacquire: "):
					yield self.log(line)
					continue
				if line.startswith("This could take a while."):
					yield f"Using {self.jobs} threads"
					continue
				if line.startswith("ewfacquire 20"):
					self.infos["acquisition"] = f"EWFImager {__version__} / {line}"
					yield self.log(line)
					continue
				yield self.log(line)
		for path in self.target_dir.glob(f"{self.target_file.stem}.*"):
			if path.is_file():
				self._cu.chown(path)

	def dc3acquire(self) -> Generator[str, ...]:
		"""Run dc3dd | ewfacquirestream"""
		self._get_source_info()
		self.ewf_cmd = [self._config.ewfacquire.ewfacquirestream_exec]
		self.ewf_cmd.extend(self._acquire_options())
		self.ewf_cmd.append(f"{self.source}")
		self.dd_cmd = [self._config.ewfacquire.dc3dd_executable, f"if={self.source}", "nwspc=on"]
		self.dd_proc = self._cu.popen(self.dd_cmd, text=False)
		self.ewf_proc = Popen(self.ewf_cmd,
			stdin = self.dd_proc.stdout,
			stdout = PIPE,
			stderr = PIPE,
			text = True
		)
		dc3dd = ProcThread(self.dd_proc)
		dc3dd.start()
		status_line = ""
		ewfacquirestream_success = False
		for stdout in self.ewf_proc.stdout:
			if line := stdout.strip():
				if line.startswith("Status: "):
					status_line = line.lstrip("Status:").split(" (", 1)[0].strip()
					continue
				if line.startswith("in "):
					yield f"... {status_line} of {self.source_size.string(precision=0)} {line.split(' (', 1)[0]} "
					continue
				if line.startswith("Acquiry completed "):
					yield f"\n{self.log(line)}"
					continue
				if line.startswith("ewfacquirestream 20"):
					self.infos["acquisition"] = f"EWFImager {__version__} / {line}"
					yield self.log(line)
					continue
				if line.startswith("MD5 hash calculated "):
					self.infos["ewfacquirestream_calculated_md5"] = line.split(":")[1].strip()
					yield self.log(line)
					continue
				if line.startswith("SHA1 hash calculated "):
					self.infos["ewfacquirestream_calculated_sha1"] = line.split(":")[1].strip()
					yield self.log(line)
					continue
				if line.startswith("SHA256 hash calculated "):
					self.infos["ewfacquirestream_calculated_sha256"] = line.split(":")[1].strip()
					yield self.log(line)
					continue
				if line.startswith("ewfacquirestream: SUCCESS"):
					ewfacquirestream_success = True
					yield self.log("ewfacquirestream: SUCCESS")
					continue
				if line.startswith("This could take a while."):
					yield line
					continue
				yield self.log(line)
		dc3dd_success = False
		self.infos["dc3dd_read_bytes"] = "undetected"
		if dd_stderr := dc3dd.get_stderr():
			dd_info = None
			for line in dd_stderr.splitlines()[-10:]:
				if line.endswith(" M/s "):
					dd_info = line.strip()
			if dd_info:
				try:	
					read_bytes = Size(dd_info.split(" ", 1)[0])
				except ValueError:
					pass
				else:
					self.infos["dc3dd_read_bytes"] = f"{read_bytes}"
					yield self.log(f"dc3dd read {read_bytes} of {self.source_size} ({int(100 * int(read_bytes) / int(self.source_size))} %)")
					if read_bytes == self.source_size:
						dc3dd_success = True
						self.log("dc3dd: SUCCESS")
					else:
						self.log("dc3dd: FAILED")
		if ewfacquirestream_success and dc3dd_success:
			self.infos["acquisition"] = "SUCCESS"
		else:
			self.infos["acquisition"] = "FAILED"
		self.stderr = self.ewf_proc.stderr.read().strip()
		if self.stderr:
			yield self.log(self.stderr)

	def ewfverify(self) -> Generator[str, ...]:
		"""Run ewfverify"""
		cmd = ["ewfverify"]
		cmd.extend(self._basic_options())
		if self.target_file.with_suffix(".E01").is_file():
			self.target_file = self.target_file.with_suffix(".E01")
		elif self.target_file.with_suffix(".e01").is_file():
			self.target_file = self.target_file.with_suffix(".e01")
		cmd.append(f"{self.target_file}")
		self.proc = Popen(cmd, stdout=PIPE, stderr=PIPE, text=True)
		self.infos["verification"] = "FAILED"
		verified = ""
		total = ""
		for stdout in self.proc.stdout:
			if line := stdout.strip():
				if line.startswith("Status: "):
					percent = line.split(" ", 2)[2].rstrip(".")
					continue
				if line.startswith("verified "):
					verified, left = line.split(" (", 1)
					try:
						total = left.split(") ", 2)[1].split(" (", 1)[0]
					except IndexError:
						total = left
					continue
				if line.startswith("completion in "):
					yield f"... {verified} {total}, {percent}, {line.split(" (", 1)[0]} "
					continue
				if line.startswith("Verify completed "):
					yield f"\n{self.log(line)}"
					continue
				if line.startswith("ewfacquire 20"):
					self.infos["verification"] = f"EWFInspector {__version__} / {line.strip()}"
					yield self.log(line)
					continue
				if line.startswith("MD5 hash stored "):
					self.infos["ewfverify_stored_md5"] = line.split(":")[1].strip()
					yield self.log(line)
					continue
				if line.startswith("SHA1 hash stored "):
					self.infos["ewfverify_stored_sha1"] = line.split(":")[1].strip()
					yield self.log(line)
					continue
				if line.startswith("SHA256 hash stored "):
					self.infos["ewfverify_stored_sha256"] = line.split(":")[1].strip()
					yield self.log(line)
					continue
				if line.startswith("MD5 hash calculated "):
					self.infos["ewfverify_calculated_md5"] = line.split(":")[1].strip()
					yield self.log(line)
					continue
				if line.startswith("SHA1 hash calculated "):
					self.infos["ewfverify_calculated_sha1"] = line.split(":")[1].strip()
					yield self.log(line)
					continue
				if line.startswith("SHA256 hash calculated "):
					self.infos["ewfverify_calculated_sha256"] = line.split(":")[1].strip()
					yield self.log(line)
					continue
				if line.startswith("ewfverify: SUCCESS"):
					self.infos["verification"] = "SUCCESS"
					yield self.log(line)
					continue
				if line.startswith("This could take a while."):
					yield line
					continue
				yield self.log(line)
		self.stderr = self.proc.stderr.read()
		if self.stderr:
			yield self.log(self.stderr)

class EWFInspector(EWFImager):
	"""Investigate an EWF/E01 image"""

	def __init__(self,
		target_file: Path | str,
		log: Path | str | None = None,
		json: Path | str | None = None,
		config: Config | None = None
	):
		self.target_file = Path(target_file)	# ewf/e01 file
		self._config = config if config else Config()
		self.log_file = Path(log) if log else None
		self._logfh = None
		self.infos = Json(json) if json else dict()
		self.infos["application"] = f"EWFInspector {__version__}"
		self.infos["host"] = CoreUtils.get_host()
		self.infos["target"] = f"{self.target_file}"
		self.stderr = ""

	def start_log(self) -> None:
		"""Open new log file"""
		if self.log_file:
			self._logfh = self.log_file.open("w")
			self.log(self.infos["application"])
			self.log(f"Host: {self.infos['host']}")
			self.log(f"Target: {self.target_file}")

	def ewfinfo(self) -> Generator[str, ...]:
		"""Run ewfinfo"""
		cmd = ["ewfinfo"]
		if self._config.ewf.codepage:
			cmd.extend(["-A", self._config.ewf.codepage])
		cmd.append(f"{self.target_file}")
		self.proc = Popen(cmd, stdout=PIPE, stderr=PIPE, text=True)
		self.proc.wait()
		return self.log(self.proc.stdout.read() + self.proc.stderr.read())
