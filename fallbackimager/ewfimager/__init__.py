#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from pathlib import Path
from ..utils.config import Config
from ..utils.settings import Settings
from ..utils import CoreUtils, Size

class EWFImager:
	'''Acquire E01/EWF image'''

	OPTIONS = {
		"codepage": ("-A", "", "ascii"),
		"number_of_sectors": ("-b", 0, 64),
		"number_of_bytes": ("-B", 0, 0),
		"compression_values": ("-c", "", "deflate"),
	}
	'''
		"case_number": ("-C", ""),
		"digest_type": ("-d", ""),
		"description":
		"examiner_name":
		"evidence_number":
		"format":
		"number_of_sectors":
		"log_filename":
		"media_type":
		"media_flags""-N notes",
		"offset"
		"process_buffer_size",
		"bytes_per_sector"
		"read_error_retries",
		"segment_file_size"
		"target""-T toc_file",
		"secondary_target"

"-hqRsuvVwx", source


        -C:     specify the case number (default is case_number).
        -d:     calculate additional digest (hash) types besides md5, options:
                sha1, sha256
        -D:     specify the description (default is description).
        -e:     specify the examiner name (default is examiner_name).
        -E:     specify the evidence number (default is evidence_number).
        -f:     specify the EWF file format to write to, options: ewf, smart,
                ftk, encase2, encase3, encase4, encase5, encase6 (default),
                encase7, encase7-v2, linen5, linen6, linen7, ewfx
        -g      specify the number of sectors to be used as error granularity
        -h:     shows this help
        -l:     logs acquiry errors and the digest (hash) to the log_filename
        -m:     specify the media type, options: fixed (default), removable,
                optical, memory
        -M:     specify the media flags, options: logical, physical (default)
        -N:     specify the notes (default is notes).
        -o:     specify the offset to start to acquire (default is 0)
        -p:     specify the process buffer size (default is the chunk size)
        -P:     specify the number of bytes per sector (default is 512)
                (use this to override the automatic bytes per sector detection)
        -q:     quiet shows minimal status information
        -r:     specify the number of retries when a read error occurs (default
                is 2)
        -R:     resume acquiry at a safe point
        -s:     swap byte pairs of the media data (from AB to BA)
                (use this for big to little endian conversion and vice versa)
        -S:     specify the segment file size in bytes (default is 1.4 GiB)
                (minimum is 1.0 MiB, maximum is 7.9 EiB for encase6
                and encase7 format and 1.9 GiB for other formats)
        -t:     specify the target file (without extension) to write to
        -T:     specify the file containing the table of contents (TOC) of
                an optical disc. The TOC file must be in the CUE format.
        -u:     unattended mode (disables user interaction)
        -v:     verbose output to stderr
        -V:     print version
        -w:     zero sectors on read error (mimic EnCase like behavior)
        -x:     use the chunk data instead of the buffered read and write
                functions.
        -2:     specify the secondary target file (without extension) to write
                to


# specify the case number, "" = default
case_number = ""

# specify the description, "" = default
description = ""

# specify the examiner name, "" = default
examiner_name = ""

# specify the evidence number, "" = default
evidence_number = ""

		codepage = None,
		chunk_size = None,
		bytes_to_acquire = None,
		compression = None,
		case_number = None,
		digest_type = None,
		description = None,
		examiner_name = None,
		evidence_number = None,
		ewf_format = None,
		error_granularity = None,
		media_type = None,
		media_flags = None,
		notes = None,
		offset = None,
		process_buffer_size = None,
		bytes_per_sector = None,
		read_error_retries = None,
		resume = False,
		swap_byte_pairs = False,
		segment_size = '40',
		toc = None,
		zero_sectors = False,
		unbuffered = False,
		verify = False,
		target2 = None,

	'''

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
		config: Config | None = None,
		settings: Settings | None = None,
		coreutils: CoreUtils | None = None,
		echo: object = print
	):
		self.sources = sources	# source block devices or files
		self.case_number = case_number	# case number to store in ewf file
		self.evidence_number = evidence_number	# evidence number to store in ewf file
		self.description = description	# description to store in ewf file

		print(config)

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

	def _log(self, msg: str) -> None:
		'''Log message'''
		self._echo(msg)
		print(msg, file=self._logfh)

	def _gen_path(self, raw: str) -> Path:
		string = raw.replace("%C", self.case_number).replace("%D", self.description).replace("%e", self._settings.examiner_name)
		string = string.replace("%E", self.evidence_number).replace("%N", self._settings.notes)
		for char in " <>:'\"\\|!?=$*%()[]{}":
			string = string.replace(char, '_')
		return Path(''.join(char if ord(char) >= 32 else '_' for char in string))

	def run(self):
		'''Run ewfacquire'''
		self.directory.mkdir(parents=True, exist_ok=True)
		self._logfh = self.log_file.open("w")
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
			else:
				raise ValueError(f"Not a block device or a file: {src_path}")
			self.source_size += size
			self._log("\n\n")
		if isinstance(self._settings.segment_file_size, int) or isinstance(self._settings.segment_file_size, Size):
			segment_file_size = Size(self._settings.segment_file_size)
		elif self._settings.segment_file_size.startswith('/'):
			quot, size_step = self._settings.segment_file_size[1:].split('*', 1)
			segment_file_size = self.source_size / int(quot)
			size_step = Size(size_step)
			if segment_file_size < size_step:
				segment_file_size = size_step
		else:
			segment_file_size = Size(self._settings.segment_file_size)
		

		self._logfh.close()
		return ########## DEBUG ############

		self._proc, cmd_str = utils.popen(self._cmd)	### launch ewfacquire process
		head = [f'Executing: {cmd_str}']
		self._echo(head[0])
		tail = None
		for line in self._proc.stdout:
			if self.log.check_kill_signal():
				return
			stripped = line.strip()
			if not stripped:
				continue
			if self._echo_info(stripped):
				if head != False:
					if stripped.startswith('Acquiry started at: '):
						head.append(stripped)
						self.log.write('\n'.join(head))
						head = False
					else:
						head.append(stripped)
				elif tail:
					tail.append(stripped)
				elif stripped.startswith('Acquiry completed at: '):
					tail = [stripped]
		if tail:
			self.log.write('\n'.join(tail))
			for line in tail:
				if line.startswith('MD5 '):
					self.details['acquire_md5'] = line.split(':')[1].strip()
				elif line.startswith('SHA1 '):
					self.details['acquire_sha1'] = line.split(':')[1].strip()
				elif line.startswith('SHA256 '):
					self.details['acquire_sha256'] = line.split(':')[1].strip()
		if not utils.i_am_root:
			stat = self.log_path.stat()
			utils.chown(stat.st_uid, stat.st_giu, f'{self.target_path}.*')
			if self.target2_path:
				utils.chown(stat.st_uid, stat.st_giu, f'{self.target2_path}.*')
		return self.details
