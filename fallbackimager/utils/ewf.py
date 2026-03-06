#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from pathlib import Path
from .config import Config
from .settings import Settings
from .json import Json
from . import CoreUtils, Size, PipedPopen

class EWFImager:
	'''Acquire E01/EWF image'''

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

	def __init__(self,
		sources: list[Path | str, ...],
		destination_dir: Path | str,
		case_number: str,
		evidence_number: str,
		description: str,
		media_type: str | None = None,
		media_flags: str | None = None,
		config: Config | None = None,
		settings: Settings | None = None,
		coreutils: CoreUtils | None = None,
		echo: object = print
	):
		self.sources = sources	# source block devices or files
		self.case_number = case_number	# case number to store in ewf file
		self.evidence_number = evidence_number	# evidence number to store in ewf file
		self.description = description	# description to store in ewf file
		self.media_type = media_type	# media type to store in ewf file: fixed (default), removable, optical, memory
		self.media_flags = media_flags	# media flags to store in ewf file: logical, physical (default)
		self._config = config if config else Config()
		self._settings = settings if settings else Settings()
		self._cu = coreutils if coreutils else CoreUtils()
		self._echo = echo
		self.directory = Path(destination_dir, self._gen_path(self._config.ewfacquire.directory))
		self.target_file = self.directory / self._gen_path(self._config.ewfacquire.target_file)
		self.log_file = self.directory / self._gen_path(self._config.ewfacquire.log_file)
		self.json_file = self.directory / self._gen_path(self._config.ewfacquire.json_file)
		self.infos = dict()	# infos to build JSON
		self.source_size = Size(0)	# total size of all sources

	def start_log(self) -> None:
		'''Make destination directory and open new log file'''
		self.directory.mkdir(parents=True, exist_ok=True)
		self._logfh = self.log_file.open("w")

	def _log(self, msg: str) -> None:
		'''Log message'''
		self._echo(msg)
		print(msg, file=self._logfh)

	def close_log(self) -> None:
		'''Close log file'''
		self._logfh.close()

	def write_json(self) -> None:
		'''Write acquisition info to JSON file'''
		self.json_file.write_text(dumps(self.infos, indent=2))

	def _gen_path(self, raw: str) -> Path:
		string = raw.replace("%C", self.case_number).replace("%D", self.description).replace("%e", self._settings.examiner_name)
		string = string.replace("%E", self.evidence_number).replace("%N", self._settings.notes)
		for char in " <>:'\"\\|!?=$*%()[]{}":
			string = string.replace(char, '_')
		return Path(''.join(char if ord(char) >= 32 else '_' for char in string))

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

	def _echo_stdout(self, stdout: str) -> str | None:
		'''Echo stdout from ewfacquir or ewfverify'''
		if ( stdout == "\n"	# empty line
			or stdout.startswith("acquired ")
			or stdout.startswith("completion in ")
			or stdout.startswith("Status: ")
			or stdout.startswith("This could take a while.")
		):
			self._echo(stdout.strip())
			return None
		else:
			return stdout.strip()

	def acquire(self) -> PipedPopen:
		'''Run ewfacquire'''
		cmd = ["ewfacquire", "-u"]	# ewfacquire command line to run with Popen
		cmd.extend(self._basic_options())
		if self._config.ewfacquire.sectors_per_chunk:
			cmd.extend(["-b", f"{self._config.ewfacquire.sectors_per_chunk}"])
		if self._config.ewfacquire.compression_values:
			cmd.extend(["-c", self._config.ewfacquire.compression_values])
		if self._config.ewfacquire.error_granularity:
			cmd.extend(["-g", f"{self._config.ewfacquire.error_granularity}"])
		if self._config.ewfacquire.read_error_retries:
			cmd.extend(["-r", f"{self._config.ewfacquire.read_error_retries}"])
		if self._config.ewfacquire.swap_byte_pairs:
			cmd.append("-s")
		if self._config.ewfacquire.zero_sectors:
			cmd.append("-w")
		if self.case_number:
			cmd.extend(["-C", self.case_number])
		if self._settings.examiner_name:
			cmd.extend(["-e", self._settings.examiner_name])
		if self.evidence_number:
			cmd.extend(["-E", self.evidence_number])
		if self.description:
			cmd.extend(["-D", self.description])
		if self._settings.notes:
			cmd.extend(["-N", self._settings.notes])
		if self.media_type and self.media_type != "fixed":
			cmd.extend(["-m", self.media_type])
		if self._config.ewfacquire.bytes_per_sector:
			cmd.extend(["-P", f"{self._config.ewfacquire.bytes_per_sector}"])
		if self._settings.add_options:
			cmd.extend(self._settings.add_options)
		for src in self.sources:
			src_path = Path(src)
			if src_path.is_block_device():
				size = self._cu.get_blockdev_size(src)
				line = f"Source: block device {src}, {size}"
				self._log(f"{line}\n{'='*len(str(line))}\n")
				lsblk = self._cu.lsblk(src_path)
				self.infos[src_path] = lsblk[src_path]
				self._log("\n".join(f"{label}: {lsblk[src_path][key]}" for label, key in self.BLCKDEV_INFO.items()))
				fdisk_l = self._cu.fdisk_l(src_path)
				self._log(fdisk_l)
			elif not src_path.is_file():
				size = self._cu.get_file_size(src)
				line = f"Source: file {src}, {size}"
				self._log(f"{line}\n{'='*len(str(line))}\n")
				self._log(self._cu.file(src_path))
				self._log("\n")
			else:
				raise ValueError(f"Not a block device or a file: {src_path}")
			self.source_size += size
		if isinstance(self._settings.segment_size, int) or isinstance(self._settings.segment_size, Size):
			segment_size = Size(self._settings.segment_size)
		elif self._settings.segment_size.startswith('/'):
			quot, size_step = self._settings.segment_size[1:].split('*', 1)
			segment_size = self.source_size / int(quot)
			size_step = Size(size_step)
			if segment_size < size_step:
				segment_size = size_step
		else:
			segment_size = Size(self._settings.segment_size)
		if segment_size != Size("1.4GiB"):
			cmd.extend(["-S", f"{segment_size.strsize()}"])
		if self.media_flags:	# logical, physical (default)
			if self.media_flas != "physical":
				cmd.extend(["-M", self.media_flags])
		elif len(self.sources) and src_path.is_file():
			cmd.extend(["-M", "logical"])
		cmd.extend(["-t", f"{self.target_file}"])
		cmd.extend(f"{path}" for path in self.sources)
		proc = self._cu.popen(cmd)	### launch ewfacquire process
		self._log(f"\nRunning: {proc}\n")
		for stdout in proc.stdout:
			if line := self._echo_stdout(stdout):
				self._log(line)
				if line.startswith('MD5 calculated '):
					self.infos['ewfacquire_calculated_md5'] = line.split(':')[1].strip()
				elif line.startswith('SHA1 calculated '):
					self.infos['ewfacquire_calculated_sha1'] = line.split(':')[1].strip()
				elif line.startswith('SHA256 calculated '):
					self.infos['ewfacquire_calculated_sha256'] = line.split(':')[1].strip()
		for path in self.target_file.parent.glob(f"{self.target_file.name}*"):
			if path.suffix not in (self.log_file.suffix, self.json_file.suffix):
				self._cu.chown(path)
		return proc

	def verify(self) -> PipedPopen:
		'''Run verify'''
		cmd = ["ewfverify", "-u"]	# ewfacquire command line to run with Popen
		cmd.extend(self._basic_options())
		cmd.append(f"{self.target_file.with_suffix(".E01")}")
		proc = PipedPopen(cmd)	### launch ewfacquire process
		self._log(f"\nRunning: {proc}\n")
		for stdout in proc.stdout:
			if line := self._echo_stdout(stdout):
				self._log(line)
				if line.startswith('MD5 stored '):
					self.infos['ewfverify_stored_md5'] = line.split(':')[1].strip()
				elif line.startswith('SHA1 stored '):
					self.infos['ewfverify_stored_sha1'] = line.split(':')[1].strip()
				elif line.startswith('SHA256 calculated '):
					self.infos['ewfverify_stored_sha256'] = line.split(':')[1].strip()
				if line.startswith('MD5 calculated '):
					self.infos['ewfverify_calculated_md5'] = line.split(':')[1].strip()
				elif line.startswith('SHA1 calculated '):
					self.infos['ewfverify_calculated_sha1'] = line.split(':')[1].strip()
				elif line.startswith('SHA256 calculated '):
					self.infos['ewfverify_calculated_sha256'] = line.split(':')[1].strip()
		return proc


class EWFInspector:
	'''Work with an EWF/E10 file'''

	def __init__(self, ewf_path, log=None):
		'''Initialize the Ewf class'''
		self.image_path = Path(image_path)
		self.ewfmount_path = Path(ewfmount_path)
		self.log = Logger(log=log)

	def check(self, image, outdir=None, filename=None, echo=print, log=None, hashes=None, sudo=None):
		'''Verify image'''

		mount_path = Path(f'/tmp/{self.image_path.stem}_{self.hashes["md5"]}')
		try:
			mount_path.mkdir(exist_ok=True)
		except Exception as ex:
			self.log.warning(f'Unable to create directory {mount_path}\n{ex}')
			return
		proc = OpenProc([f'{self.ewfmount_path}', f'{self.image_path}', f'{mount_path}'], log=self.log)
		if proc.echo_output() != 0:
			self.log.error(f'ewfmount terminated with:\n{proc.stderr.read()}')
		else:
			ewf_path = mount_path.joinpath(next(mount_path.iterdir()))
			xxd = PathUtils.read_bin(ewf_path)
			self.log.info(f'Image starts with:\n\n{xxd}', echo=True)
			self.log.info('Trying to read partition table')
			ret = run(['fdisk', '-l', f'{ewf_path}'], capture_output=True, text=True)
			if ret.stderr:
				self.log.warning(ret.stderr)
			else:
				msg = ''
				for line in ret.stdout.split('\n'):
					if not line:
						continue
					line = sub(' {2,}', ' ', line)
					if line.startswith(f'Disk {ewf_path}:'):
						msg += f'This might be a disk image\nDisk size:{line.split(":", 1)[1]}\n'
					elif line.startswith(f'{ewf_path}'):
						msg += f'Part{line[len(f"{ewf_path}p"):]}\n'
					else:
						msg += f'{line}\n'
				self.log.info(msg, echo=True)
			ret = run(['umount', f'{mount_path}'], capture_output=True, text=True)
			if ret.stderr:
				self.log.warning(ret.stderr)
			mount_path.rmdir()