#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Acquire and verify EnCase 6 EWF/E01 images with mkewf and chckewf."""

import os
from getpass import getuser
from pathlib import Path
from subprocess import PIPE, STDOUT
from typing import Generator

from __version__ import __version__
from . import CoreUtils
from .config import Config, Settings
from .json import Json
from .size import Size
from .tools import deposit_tool_proof, find_tool

__user__ = getuser()

OUTPUT_FILE_MODE = 0o644
OUTPUT_DIR_MODE = 0o755


def strip_ewf_ext(path: Path | str) -> Path:
	p = Path(path)
	suf = p.suffix
	if len(suf) == 4 and suf[1] in "Ee" and suf[2].isalnum() and suf[3].isalnum():
		return p.with_suffix("")
	return p


def _same_path(left: Path | str, right: Path | str) -> bool:
	a, b = Path(left), Path(right)
	try:
		return a.expanduser().resolve() == b.expanduser().resolve()
	except OSError:
		return a == b


def default_media_flags(source: Path | str, coreutils: CoreUtils | None = None) -> str:
	"""physical for disks, partitions and optical; logical only for files."""
	p = Path(source)
	try:
		if p.is_block_device():
			return "physical"
		if p.is_file():
			return "logical"
	except OSError:
		pass
	return "logical"


def collect_output_paths(
	target_file: Path | str,
	target_dir: Path | str | None = None,
	extra: tuple[Path | str, ...] = (),
) -> list[Path]:
	"""Files next to the image that belong to this job (E??, logs, zip, reports)."""
	target_file = Path(target_file)
	parent = Path(target_dir) if target_dir else target_file.parent
	stem = target_file.name
	found: list[Path] = []
	try:
		if parent.is_dir():
			for path in parent.iterdir():
				if path.name == stem or path.name.startswith(stem + "."):
					found.append(path)
	except OSError:
		pass
	for raw in extra:
		if not raw:
			continue
		path = Path(raw)
		if path in found:
			continue
		try:
			if path.exists():
				found.append(path)
		except OSError:
			pass
	return found


def _starter_uid() -> int | None:
	"""UID of the user who started FallbackImager."""
	try:
		from pwd import getpwnam
		return getpwnam(CoreUtils.login_user()).pw_uid
	except Exception:
		try:
			return os.getuid()
		except Exception:
			return None


def _needs_owner_fix(path: Path) -> bool:
	"""True if path is missing write access for the starter user."""
	try:
		st = path.stat()
	except OSError:
		return False
	uid = _starter_uid()
	if uid is not None and st.st_uid != uid:
		return True
	try:
		return not os.access(path, os.W_OK)
	except OSError:
		return True


def _ensure_chown_sudo(cu: CoreUtils) -> bool:
	"""Enable sudo chown when job files are still owned by root."""
	if CoreUtils.i_am_root() or cu.has_sudo():
		return True
	if CoreUtils.no_pw_sudo():
		try:
			cu.set_sudo()
			return True
		except OSError:
			return False
	return False


def _chown_as_starter(cu: CoreUtils) -> bool:
	"""sudo chown after mkewf ran as root. Already-root chowns without sudo."""
	if CoreUtils.i_am_root():
		return False
	_ensure_chown_sudo(cu)
	return cu.has_sudo()


def own_output_paths(cu: CoreUtils, paths: list[Path], recursive_dirs: bool = False) -> None:
	"""Give output to the user who started FallbackImager, with normal rw."""
	need_fix = False
	for path in paths:
		try:
			if path.exists() and _needs_owner_fix(path):
				need_fix = True
				break
		except OSError:
			continue
	if need_fix:
		_ensure_chown_sudo(cu)
	as_root = _chown_as_starter(cu)
	for path in paths:
		try:
			if not path.exists():
				continue
		except OSError:
			continue
		is_dir = path.is_dir()
		mode = OUTPUT_DIR_MODE if is_dir else OUTPUT_FILE_MODE
		try:
			cu.chown(path, as_root=as_root, recursive=bool(recursive_dirs and is_dir))
		except Exception:
			if not as_root:
				try:
					cu.chown(path, as_root=True, recursive=bool(recursive_dirs and is_dir))
				except Exception:
					pass
		try:
			path.chmod(mode)
		except OSError:
			try:
				cu.chmod(path, mode, as_root=as_root)
			except Exception:
				pass


class EWFImager:
	"""Acquire an E01/EWF image with mkewf and verify with chckewf."""

	BLCKDEV_INFO = {
		"Type": "type",
		"Size": "size",
		"Vendor": "vendor",
		"Model": "model",
		"Revision": "rev",
		"Serial number": "serial",
		"Label": "label",
		"Filesystem Type": "fstype",
	}

	@staticmethod
	def check_destination(destination: Path | str | None) -> Path | None:
		if not destination:
			return
		destination = Path(destination)
		if (
			destination in (
				Path("/"),
				Path("/dev"),
				Path("/media"),
				Path("/root"),
				Path("/run"),
				Path("/srv"),
				Path("/tmp"),
				Path("/var"),
			)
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
	def calc_jobs(arg: str | int | None) -> str:
		"""Return a mkewf/chckewf -j value. auto/0 -> 0. /n is passed through."""
		if arg is None or arg == "":
			return "0"
		if isinstance(arg, int):
			return "0" if arg <= 0 else str(arg)
		s = str(arg).strip()
		if s.lower() in ("auto", "0"):
			return "0"
		return s

	@staticmethod
	def compression_level(arg: str | int | None) -> str:
		if arg is None or arg == "":
			return "6"
		if isinstance(arg, bool):
			return "6"
		if isinstance(arg, int):
			if arg < 0:
				return "6"
			if arg > 12:
				return "12"
			return str(arg)
		s = str(arg).strip().lower()
		if not s:
			return "6"
		token = s.split(None, 1)[0]
		if token.isdigit():
			n = int(token)
			if n > 12:
				return "12"
			return str(n)
		names = {
			"none": "0",
			"empty-block": "1",
			"fastest": "1",
			"fast": "2",
			"default": "6",
			"high": "9",
			"best": "9",
			"ultra": "12",
			"slowest": "12",
		}
		return names.get(token, names.get(s, "6"))

	@staticmethod
	def segment_arg(arg: str | int | Size | None) -> str:
		if arg is None or arg == "":
			return "/40"
		if isinstance(arg, Size):
			return arg.string()
		if isinstance(arg, int):
			return str(arg)
		s = str(arg).strip()
		if " " in s:
			s = s.split(None, 1)[0]
		if s.startswith("/") and ":" in s:
			return s.split(":", 1)[0]
		return s

	def __init__(
		self,
		source: Path | str,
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
		offset: str | int | Size | None = None,
		bytes_to_acquire: str | int | Size | None = None,
		config: Config | None = None,
		coreutils: CoreUtils | None = None,
	):
		self._config = config if config else Config()
		self._settings = Settings(self._config)
		self._cu = coreutils if coreutils else CoreUtils(sudo=False)
		self.source = Path(source)
		self.case_number = case_number if case_number else self._settings.case_number
		self.evidence_number = evidence_number if evidence_number else self._settings.evidence_number
		self.description = description if description else self._settings.description
		self.examiner_name = (
			examiner_name
			or self._settings.examiner_name
			or getattr(self._config.default_settings, "examiner_name", "")
			or __user__.upper()
		)
		self.notes = notes if notes else self._settings.notes
		self.media_type = media_type if media_type else "fixed"
		self.segment_size = segment_size if segment_size else self._settings.segment_size
		self.compression = (
			self._settings.compression
			if compression is None or compression == ""
			else compression
		)
		self.jobs = self.calc_jobs(jobs if jobs is not None else self._settings.jobs)
		self.offset = offset
		self.bytes_to_acquire = bytes_to_acquire
		self.media_flags = default_media_flags(self.source, self._cu)
		if target_file:
			self.target_file = strip_ewf_ext(target_file)
			self.target_dir = self.target_file.parent
			self.log_file = self.target_file.with_suffix(".txt")
			self.json_file = self.target_file.with_suffix(".json")
		elif target_dir:
			self.target_dir = Path(target_dir, self._gen_path(self._config.ewf.directory))
			self.target_file = self.target_dir / self._gen_path(self._config.ewf.filename)
			self.log_file = self.target_dir / self._gen_path(self._config.ewf.log_file)
			self.json_file = self.target_dir / self._gen_path(self._config.ewf.json_file)
		else:
			self.target_dir = Path().cwd()
			self.target_file = self.target_dir / "image"
			self.log_file = self.target_file.with_suffix(".txt")
			self.json_file = self.target_file.with_suffix(".json")
		self._logfh = None
		self.source_size = None
		self.stderr = ""
		self.ewf_cmd: list[str] = []
		self.ewf_proc = None
		self._acquired_as_root = False
		self._created_dirs: list[Path] = []
		self.infos = Json(self.json_file)
		self.infos["application"] = f"EWFImager {__version__}"
		self.infos["host"] = self._cu.get_host()
		self.infos["examiner_user"] = CoreUtils.login_user()
		self.infos["case_number"] = self.case_number if self.case_number else ""
		self.infos["evidence_number"] = self.evidence_number if self.evidence_number else ""
		self.infos["description"] = self.description if self.description else ""
		self.infos["examiner_name"] = self.examiner_name
		self.infos["notes"] = self.notes if self.notes else ""
		self.infos["source"] = f"{self.source}"
		self.infos["media_type"] = self.media_type
		self.infos["media_flags"] = self.media_flags or ""
		self.infos["target"] = f"{self.target_file}*"

	def start_log(self) -> None:
		created: list[Path] = []
		walk = self.target_dir
		while walk and walk != walk.parent and not walk.exists():
			created.append(walk)
			walk = walk.parent
		self.target_dir.mkdir(parents=True, exist_ok=True)
		self._created_dirs = [p for p in reversed(created) if p.exists()]
		self._ensure_dir_writable(self.target_dir)
		self.own_output()
		self._logfh = None
		# mkewf writes <target>.txt; do not truncate or hold that sidecar open.
		if self.log_file and not _same_path(self.log_file, f"{self.target_file}.txt"):
			self._logfh = self.log_file.open("w")
			self.log(self.infos["application"])
			self.log(f"Host: {self.infos['host']}")
			self.log(f"Source: {self.source}")

	def log(self, msg: str) -> str:
		if self._logfh and msg:
			print(msg, file=self._logfh)
		return msg

	def close_log(self) -> None:
		if self._logfh:
			self._logfh.close()
			self._logfh = None

	def _gen_path(self, arg: str) -> Path:
		string = (arg or "").replace("%C", self.case_number or "")
		string = string.replace("%D", self.description or "")
		string = string.replace("%e", self.examiner_name or "")
		string = string.replace("%E", self.evidence_number or "")
		return Path(self._cu.pathable(string))

	def _mkewf_cmd(self) -> list[str]:
		exe = find_tool(getattr(self._config.ewf, "acquire_executable", None) or "mkewf")
		if not exe:
			raise FileNotFoundError("mkewf not found (next to FallbackImager or in PATH)")
		cmd = [
			exe,
			"-c", self.compression_level(self.compression),
			"-m", self.media_type or "fixed",
		]
		spc = getattr(self._config.ewf, "sectors_per_chunk", 0) or 0
		if int(spc) > 0:
			cmd.extend(["-b", str(int(spc))])
		bps = getattr(self._config.ewf, "bytes_per_sector", 0) or 0
		if int(bps) > 0:
			cmd.extend(["-P", str(int(bps))])
		retries = getattr(self._config.ewf, "read_error_retries", 0) or 0
		if int(retries) > 0:
			cmd.extend(["-r", str(int(retries))])
		if self.case_number:
			cmd.extend(["-C", self.case_number])
		if self.evidence_number:
			cmd.extend(["-E", self.evidence_number])
		if self.examiner_name:
			cmd.extend(["-e", self.examiner_name])
		if self.description:
			cmd.extend(["-D", self.description])
		if self.notes:
			cmd.extend(["-N", self.notes])
		if self.jobs:
			cmd.extend(["-j", str(self.jobs)])
		seg = self.segment_arg(self.segment_size)
		if seg:
			cmd.extend(["-S", seg])
		cmd.extend(["-t", str(self.target_file)])
		cmd.append(str(self.source))
		return cmd

	def _chckewf_cmd(self, write_report: bool = False) -> list[str]:
		exe = find_tool(getattr(self._config.ewf, "verify_executable", None) or "chckewf")
		if not exe:
			raise FileNotFoundError("chckewf not found (next to FallbackImager or in PATH)")
		cmd = [exe, "-j", str(self.jobs)]
		if write_report:
			cmd.append("-w")
		cmd.append(str(self.target_file))
		return cmd

	def _get_source_info(self) -> None:
		if not self.source.is_block_device() and not self.source.is_file():
			raise ValueError(f"Not a block device or a file: {self.source}")
		if not self._logfh:
			return
		self.source_size = Size(self.source)
		self.log(f"Size: {self.source_size}")
		self.infos["source_size"] = f"{self.source_size}"
		if self.source.is_block_device():
			lsblk = self._cu.lsblk(self.source)
			if self.source in lsblk:
				self.log("\n".join(
					f"{label}: {lsblk[self.source][key]}"
					for label, key in self.BLCKDEV_INFO.items()
					if lsblk[self.source].get(key)
				))
			table = self._cu.fdisk_l(self.source)
			if table:
				self.log(table)
			self.infos["type"] = "block device"
		elif self.source.is_file():
			file_type = self._cu.file(self.source)
			self.log(f"Type: {file_type}")
			self.infos["type"] = file_type

	def _iter_lines(self, proc) -> Generator[str, None, None]:
		buf = ""
		while True:
			chunk = proc.stdout.readline() if proc.stdout else ""
			if not chunk:
				break
			chunk = chunk.replace("\r\n", "\n").replace("\r", "\n")
			buf += chunk
			while "\n" in buf:
				line, buf = buf.split("\n", 1)
				if line := line.strip():
					yield line
		if buf.strip():
			yield buf.strip()
		if proc.wait() != 0 and not self.stderr:
			self.stderr = f"exit {proc.returncode}"

	def _ensure_dir_writable(self, path: Path) -> None:
		"""Do not leave the target directory write-protected."""
		try:
			path.mkdir(parents=True, exist_ok=True)
		except OSError:
			pass
		as_root = _chown_as_starter(self._cu)
		try:
			self._cu.chown(path, as_root=as_root)
		except Exception:
			pass
		if os.access(path, os.W_OK | os.X_OK):
			return
		try:
			self._cu.chmod(path, OUTPUT_DIR_MODE, as_root=as_root)
		except Exception:
			pass

	def own_output(self) -> None:
		"""sudo chown job files to the user who started FallbackImager."""
		self._ensure_dir_writable(self.target_dir)
		as_root = _chown_as_starter(self._cu) or getattr(self, "_acquired_as_root", False)
		if as_root and not CoreUtils.i_am_root() and not self._cu.has_sudo():
			as_root = False
		try:
			td = Path(self.target_dir)
			if td.is_dir():
				self._cu.chown(td, as_root=as_root, recursive=True)
				self._cu.chmod(td, OUTPUT_DIR_MODE, as_root=as_root)
		except Exception:
			pass
		paths = collect_output_paths(
			self.target_file,
			self.target_dir,
			extra=(
				self.log_file,
				self.json_file,
				Path(f"{self.target_file}.txt"),
				Path(f"{self.target_file}.json"),
				Path(f"{self.target_file}.progs.zip"),
			),
		)
		created = list(getattr(self, "_created_dirs", []))
		try:
			for path in Path(self.target_dir).iterdir():
				if path not in paths:
					paths.append(path)
		except OSError:
			pass
		for d in created:
			if d not in paths:
				paths.append(d)
		own_output_paths(self._cu, paths, recursive_dirs=True)

	def write_infos(self) -> None:
		"""Write .json after the target dir is owned by the starter user."""
		self.own_output()
		sidecar = Path(f"{self.target_file}.json")
		preserve = _same_path(self.json_file, sidecar) and sidecar.is_file()
		try:
			self.infos.write(preserve_existing=preserve)
		except OSError:
			self.own_output()
			self.infos.write(preserve_existing=preserve)
		self.own_output()

	def acquire(self) -> Generator[str, None, None]:
		readable = CoreUtils.are_readable([self.source])
		self._acquired_as_root = (not readable) or CoreUtils.i_am_root()
		if not readable and not self._cu.has_sudo():
			raise PermissionError(f"No access to source: {self.source}")
		self._ensure_dir_writable(self.target_dir)
		self._get_source_info()
		self.ewf_cmd = self._mkewf_cmd()
		self.log(" ".join(self.ewf_cmd))
		self.infos["acquisition"] = f"EWFImager {__version__} / mkewf"
		try:
			deposit_tool_proof("mkewf", self.target_file, self.ewf_cmd[0])
			self.ewf_proc = self._cu.popen(
				self.ewf_cmd, stdout=PIPE, stderr=STDOUT, as_root=not readable,
			)
			for line in self._iter_lines(self.ewf_proc):
				if line.startswith("MD5"):
					if ":" in line:
						self.infos["acquire_md5"] = line.split(":", 1)[1].strip()
				if line.startswith("SHA-256") or line.startswith("SHA256"):
					if ":" in line:
						self.infos["acquire_sha256"] = line.split(":", 1)[1].strip()
				yield self.log(line) if not line.startswith("...") else line
		finally:
			self.own_output()
			try:
				deposit_tool_proof("mkewf", self.target_file, self.ewf_cmd[0])
			finally:
				self.own_output()

	def verify(self, write_report: bool = True) -> Generator[str, None, None]:
		self.own_output()
		self.ewf_cmd = self._chckewf_cmd(write_report)
		self.log(" ".join(self.ewf_cmd))
		self.infos["verification"] = "FAILED"
		try:
			deposit_tool_proof("chckewf", self.target_file, self.ewf_cmd[0])
			self.ewf_proc = self._cu.popen(
				self.ewf_cmd, stdout=PIPE, stderr=STDOUT, as_root=False,
			)
			for line in self._iter_lines(self.ewf_proc):
				low = line.lower()
				if "md5 stored" in low or line.startswith("MD5 stored"):
					self.infos["chckewf_stored_md5"] = line.split(":", 1)[-1].strip()
				if "md5 computed" in low or line.startswith("MD5 computed"):
					self.infos["chckewf_calculated_md5"] = line.split(":", 1)[-1].strip()
				if line.startswith("SHA-256") or line.startswith("SHA256"):
					self.infos["chckewf_calculated_sha256"] = line.split(":", 1)[-1].strip()
				if "image is ok" in low or "md5 hashes match" in low:
					self.infos["verification"] = "SUCCESS"
				yield self.log(line) if not line.startswith("...") else line
		finally:
			self.own_output()
			try:
				deposit_tool_proof("chckewf", self.target_file, self.ewf_cmd[0])
			finally:
				self.own_output()


class EWFInspector:
	"""Verify an EWF/E01 image with chckewf."""

	def __init__(
		self,
		target_file: Path | str,
		log: Path | str | None = None,
		json: Path | str | None = None,
		write_report: bool = True,
		jobs: str | int | None = None,
		config: Config | None = None,
		coreutils: CoreUtils | None = None,
	):
		self.target_file = strip_ewf_ext(target_file)
		self._config = config if config else Config()
		self._cu = coreutils if coreutils else CoreUtils(sudo=False)
		self.write_report = write_report
		self.jobs = EWFImager.calc_jobs(jobs)
		self.log_file = Path(log) if log else None
		self._logfh = None
		self.infos = Json(json) if json else {}
		self.infos["application"] = f"EWFInspector {__version__}"
		self.infos["host"] = CoreUtils.get_host()
		self.infos["target"] = f"{self.target_file}"
		self.stderr = ""
		self.ewf_proc = None
		self._created_dirs: list[Path] = []

	def own_output(self) -> None:
		"""Chown reports and proof zip to the user who started FallbackImager."""
		parent = self.target_file.parent
		as_root = _chown_as_starter(self._cu)
		try:
			if parent.is_dir():
				self._cu.chown(parent, as_root=as_root)
				self._cu.chmod(parent, OUTPUT_DIR_MODE, as_root=as_root)
		except Exception:
			pass
		extra = [
			Path(f"{self.target_file}.progs.zip"),
			Path(f"{self.target_file}.txt"),
			Path(f"{self.target_file}.json"),
		]
		if self.log_file:
			extra.append(self.log_file)
		if getattr(self.infos, "path", None):
			extra.append(Path(self.infos.path))
		paths = collect_output_paths(self.target_file, parent, extra=tuple(extra))
		own_output_paths(self._cu, paths)

	def start_log(self) -> None:
		if self.log_file and not _same_path(self.log_file, f"{self.target_file}.txt"):
			self.log_file.parent.mkdir(parents=True, exist_ok=True)
			self._logfh = self.log_file.open("w")
			self.log(self.infos["application"])
			self.log(f"Host: {self.infos['host']}")
			self.log(f"Target: {self.target_file}")

	def log(self, msg: str) -> str:
		if self._logfh and msg:
			print(msg, file=self._logfh)
		return msg

	def close_log(self) -> None:
		if self._logfh:
			self._logfh.close()
			self._logfh = None

	def verify(self) -> Generator[str, None, None]:
		self.own_output()
		exe = find_tool(getattr(self._config.ewf, "verify_executable", None) or "chckewf")
		if not exe:
			raise FileNotFoundError("chckewf not found (next to FallbackImager or in PATH)")
		cmd = [exe, "-j", str(self.jobs)]
		if self.write_report:
			cmd.append("-w")
		cmd.append(str(self.target_file))
		self.log(" ".join(cmd))
		self.infos["verification"] = "FAILED"
		try:
			deposit_tool_proof("chckewf", self.target_file, exe)
			self.ewf_proc = self._cu.popen(cmd, stdout=PIPE, stderr=STDOUT, as_root=False)
			buf = ""
			while True:
				chunk = self.ewf_proc.stdout.readline() if self.ewf_proc.stdout else ""
				if not chunk:
					break
				chunk = chunk.replace("\r\n", "\n").replace("\r", "\n")
				buf += chunk
				while "\n" in buf:
					line, buf = buf.split("\n", 1)
					if not (line := line.strip()):
						continue
					if "image is ok" in line.lower():
						self.infos["verification"] = "SUCCESS"
					yield self.log(line) if not line.startswith("...") else line
			if buf.strip():
				yield self.log(buf.strip())
			if self.ewf_proc.wait() != 0:
				self.stderr = f"exit {self.ewf_proc.returncode}"
		finally:
			self.own_output()
			try:
				deposit_tool_proof("chckewf", self.target_file, exe)
			finally:
				self.own_output()

