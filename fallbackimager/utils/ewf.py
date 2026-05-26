#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from pathlib import Path
from getpass import getuser
from __version__ import __version__
from . import CoreUtils, PipedPopen
from .size import Size
from .config import Config, Settings
from .json import Json

__user__ = getuser()

class EWFImager:
	'''Acquire E01/EWF image'''

	ARCH_REQUIREMENTS = (
		"libewf"
	)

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

	def __init__(self,
		sources: list[Path | str, ...],
		destination_dir: Path | str | None,
		case_number: str = "",
		evidence_number: str = "",
		description: str | None = "",
		examiner_name: str | None = None,
		notes: str | None = None,
		media_type: str | None = None,
		media_flags: str | None = None,
		segment_size: str | int | Size | None = None,
		add_options: list[str | Path] | None = None,
		config: Config | None = None,
		coreutils: CoreUtils | None = None
	):
		self._config = config if config else Config()
		self._settings = Settings(self._config)
		self._cu = coreutils if coreutils else CoreUtils()
		self.sources = sources	# source block devices or files
		self.case_number = case_number	# case number to store in ewf file
		self.evidence_number = evidence_number	# evidence number to store in ewf file
		self.description = description	# description to store in ewf file
		self.examiner_name = examiner_name if examiner_name else self._settings.examiner_name if self._settings.examiner_name else __user__.upper()
		self.notes = notes if notes else self._settings.notes if self._settings.notes else self._config.default_settings.notes # to store in ewf file
		self.media_type = media_type	# media type to store in ewf file: fixed (default), removable, optical, memory
		self.media_flags = media_flags	# media flags to store in ewf file: logical, physical (default)
		self._segment_size = segment_size if segment_size else self._settings.segment_size if self._settings.segment_size else self._config.default_settings.segment_size
		self._add_options = add_options	# additional options to pass to ewfacquire
		self.directory = Path(destination_dir, self._gen_path(self._config.ewfacquire.directory))
		self.target_file = self.directory / self._gen_path(self._config.ewfacquire.target_file)
		self.log_file = self.directory / self._gen_path(self._config.ewfacquire.log_file)
		self._logfh = None
		self.source_size = Size(0)	# total size of all sources
		self.infos = Json(self.directory / self._gen_path(self._config.ewfacquire.json_file))
		self.infos["host"] = self._cu.get_host()
		self.stderr = ""

	def start_log(self) -> None:
		'''Make destination directory and open new log file'''
		self.directory.mkdir(parents=True, exist_ok=True)
		self._logfh = self.log_file.open("w")

	def log(self, msg: str) -> None:
		'''Log message'''
		if self._logfh and msg:
			print(msg, file=self._logfh)
		return msg

	def close_log(self) -> None:
		'''Close log file'''
		if self._logfh:
			self._logfh.close()

	def _log_stdout(self, stdout: str) -> str | None:
		'''Log stdout from ewfacquire or ewfverify'''
		line = stdout.strip()
		if line and not ( stdout.startswith("acquired ")
			or stdout.startswith("verified ")
			or stdout.startswith("completion in ")
			or stdout.startswith("Status: ")
			or stdout.startswith("This could take a while.")
		):
			self.log(line)
		return line

	def _gen_path(self, raw: str) -> Path:
		string = raw.replace("%C", self.case_number).replace("%D", self.description)
		string = string.replace("%e", self.examiner_name).replace("%E", self.evidence_number)
		return Path(self._cu.pathable(string))

	def _basic_options(self) -> list[str, ...]:
		'''Generate base options'''
		opts = list()
		if self._config.ewf.codepage:
			opts.extend(["-A", self._config.ewf.codepage])
		if self._config.ewf.digest_type:
			opts.extend(["-d", self._config.ewf.digest_type])
		if self._config.ewf.process_buffer_size:
			opts.extend(["-p", f"{self._config.ewf.process_buffer_size}"])
		if self._config.ewf.use_chunk_data:
			opts.append("-x")
		return opts

	def _acquire_options(self) -> list[str, ...]:
		'''Generate options for ewfacquire and ewfacquirestream'''
		opts = list()
		opts.extend(self._basic_options())
		if self._config.ewfacquire.sectors_per_chunk:
			opts.extend(["-b", f"{self._config.ewfacquire.sectors_per_chunk}"])
		if self._config.ewfacquire.compression_values:
			opts.extend(["-c", self._config.ewfacquire.compression_values])
		if self._config.ewfacquire.error_granularity:
			opts.extend(["-g", f"{self._config.ewfacquire.error_granularity}"])
		if self._config.ewfacquire.read_error_retries:
			opts.extend(["-r", f"{self._config.ewfacquire.read_error_retries}"])
		if self._config.ewfacquire.swap_byte_pairs:
			opts.append("-s")
		if self._config.ewfacquire.zero_sectors:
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
		if self.media_type and self.media_type != "fixed":
			opts.extend(["-m", self.media_type])
		if self._config.ewfacquire.bytes_per_sector:
			opts.extend(["-P", f"{self._config.ewfacquire.bytes_per_sector}"])
		if self._add_options:
			opts.extend(self._add_options)
		return opts

	def ewfacquire(self) -> Generator[str, ...]:
		'''Run ewfacquire'''
		cmd = ["ewfacquire", "-u"]	# ewfacquire command line to run with Popen
		cmd.extend(self._acquire_options())
		self.infos['source'] = dict()
		for src in self.sources:
			src_path = Path(src)
			if src_path.is_block_device():
				size = self._cu.get_blockdev_size(src)
				line = f"Source: block device {src}, {size}"
				self.log(f"{line}\n{'='*len(str(line))}\n")
				lsblk = self._cu.lsblk(src_path)
				self.log("\n".join(f"{label}: {lsblk[src_path][key]}" for label, key in self.BLCKDEV_INFO.items()))
				if self._cu.is_disk(src):
					self.log(self._cu.fdisk_l(src_path))
				self.infos['source'][src_path] = lsblk[src_path]
			elif src_path.is_file():
				size = self._cu.get_file_size(src)
				line = f"Source: file {src}, {size}"
				self.log(f"{line}\n{'='*len(str(line))}\n")
				file_type = self._cu.file(src_path)
				self.log(file_type)
				self.log("\n")
				self.infos['source'][f"{src}"] = {"size": f"{size}", "type": file_type}
			else:
				raise ValueError(f"Not a block device or a file: {src_path}")
			self.source_size += size
		if isinstance(self._segment_size, int) or isinstance(self._segment_size, Size):
			segment_size = Size(self._segment_size)
		elif self._segment_size.startswith('/'):
			quot, size_step = self._segment_size[1:].split(':', 1)
			segment_size = self.source_size / int(quot)
			size_step = Size(size_step)
			if segment_size < size_step:
				segment_size = size_step
		else:
			segment_size = Size(self._segment_size)
		if segment_size != Size("1.4GiB"):
			cmd.extend(["-S", f"{segment_size.string()}"])
		if self.media_flags:	# logical, physical (default)
			if self.media_flags == "logical":
				cmd.extend(["-M", self.media_flags])
		elif not self.sources[0].is_block_device():
			cmd.extend(["-M", "logical"])
		cmd.extend(["-t", f"{self.target_file}"])
		cmd.extend(f"{path}" for path in self.sources)
		self.proc = self._cu.popen(cmd)	### launch ewfacquire process
		self.log(f"\nRunning: {self.proc}\n")
		self.infos['ewfacquire_success'] = False
		for stdout in self.proc.stdout:
			line = self._log_stdout(stdout)
			if line.startswith('ewfacquire 20'):
				self.infos["imager"] = f"EWFImager {__version__} / {line.strip()}"
			elif line.startswith('MD5 hash calculated '):
				self.infos['ewfacquire_calculated_md5'] = line.split(':')[1].strip()
			elif line.startswith('SHA1 hash calculated '):
				self.infos['ewfacquire_calculated_sha1'] = line.split(':')[1].strip()
			elif line.startswith('SHA256 hash calculated '):
				self.infos['ewfacquire_calculated_sha256'] = line.split(':')[1].strip()
			elif line.startswith('ewfacquire: SUCCESS'):
				self.infos['ewfacquire_success'] = True
			yield line
		self.stderr = self.proc.stderr.read()

	def ewfacquirestream(self) -> Generator[str, ...]:
		'''Run dc3dd | ewfacquirestream'''
		eas_cmd = ["ewfacquirestream"]
		eas_cmd.extend(self._acquire_options())
		dd_proc = self._cu.popen(["dc3dd", f"if={self.sources[0]}"], text=False)
		self.proc = Popen(eas_cmd, stdin=dd_proc.stdout, stdout=PIPE, stderr=PIPE, text=True)
		for stdout in self.proc.stdout:
			yield self._log_stdout(stdout)
		self.stderr = self.proc.stderr.read()

	def chown_target(self) -> None:
		'''Set ownership of all target files to current user'''
		ignore_suffix = (
			Path(self._config.ewfacquire.log_file).suffix,
			Path(self._config.ewfacquire.json_file).suffix
		)
		for path in self.target_file.parent.glob(f"{self.target_file.name}*"):
			if path.suffix not in ignore_suffix:
				try:
					self._cu.chown(path)
				except:
					pass

	def ewfverify(self) -> Generator[str, ...]:
		'''Run ewfverify'''
		cmd = ["ewfverify"]
		cmd.extend(self._basic_options())
		if self.target_file.with_suffix(".E01").is_file():
			self.target_file = self.target_file.with_suffix(".E01")
		elif self.target_file.with_suffix(".e01").is_file():
			self.target_file = self.target_file.with_suffix(".e01")
		cmd.append(f"{self.target_file}")
		self.proc = Popen(cmd, stdout=PIPE, stderr=PIPE, text=True)
		self.log(f"\nRunning: {self.proc}\n")
		self.infos['ewfverify_success'] = False
		for stdout in self.proc.stdout:
			line = self._log_stdout(stdout)
			if line.startswith('ewfacquire 20'):
				self.infos["verification"] = f"EWFInspector {__version__} / {line.strip()}"
			if line.startswith('MD5 hash stored '):
				self.infos['ewfverify_stored_md5'] = line.split(':')[1].strip()
			elif line.startswith('SHA1 hash stored '):
				self.infos['ewfverify_stored_sha1'] = line.split(':')[1].strip()
			elif line.startswith('SHA256 hash stored '):
				self.infos['ewfverify_stored_sha256'] = line.split(':')[1].strip()
			elif line.startswith('MD5 hash calculated '):
				self.infos['ewfverify_calculated_md5'] = line.split(':')[1].strip()
			elif line.startswith('SHA1 hash calculated '):
				self.infos['ewfverify_calculated_sha1'] = line.split(':')[1].strip()
			elif line.startswith('SHA256 hash calculated '):
				self.infos['ewfverify_calculated_sha256'] = line.split(':')[1].strip()
			elif line.startswith('ewfverify: SUCCESS'):
				self.infos['ewfverify_success'] = True
			yield line
		self.stderr = self.proc.stderr.read()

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
		self.infos["host"] = self._cu.get_host()
		self.stderr = ""

	def start_log(self) -> None:
		'''Open new log file'''
		if self.log_file:
			self._logfh = self.log_file.open("w")
			print(f"{self.target_file}", file=self._logfh)
			print("=" * len(f"{self.target_file}"), file=self._logfh)
			print(file=self._logfh)

	def ewfinfo(self) -> PipedPopen:
		'''Run ewfinfo'''
		cmd = ["ewfinfo"]
		if self._config.ewf.codepage:
			cmd.extend(["-A", self._config.ewf.codepage])
		cmd.append(f"{self.target_file}")
		self.proc = PipedPopen(cmd)
		for stdout in self.proc.stdout:
			yield self._check_stdout(stdout)
		self.stderr = self.proc.stderr.read()
