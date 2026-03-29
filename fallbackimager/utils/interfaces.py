#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from concurrent.futures import process
from pathlib import Path
from subprocess import Popen
from time import sleep
from os import getlogin

from . import CoreUtils, Mount

class BlckD:
	"""Interface for the software writeblocker blckd"""
	
	def __init__(self, core_utils: CoreUtils):
		self._core_utils = core_utils
		self._proc = None
		for self._path in (
			Path(__file__).parent.parent.joinpath('bin/blckd'),
			Path(__file__).parent.parent.joinpath('blckd'),
			Path(__file__).parent.joinpath('blckd'),
			Path('/usr/bin/blckd'),
			Path('/usr/local/bin/blckd')
		):
			if self._path.is_file():
				return
		self._path = None

	def is_available(self) -> bool:
		"""Return True if blockd was found"""
		return self._path is not None

	def start(self) -> Popen | None:
		"""Launch blckd process / daemon"""
		try:
			self._proc = self._core_utils.popen([self._path], start_new_session=True)
			return self._proc
		except:
			return
	
	def get_pid(self) -> int | None:
		"""Get PID of blckd process"""
		try:
			return self._proc.pid
		except:
			return
	
	def is_alive(self) -> bool:
		"""Check if process is alive"""
		try:
			return self._proc.poll() is None
		except:
			return False

	def stop(self) -> None:
		"""Stop blckd"""
		try:
			self._proc.terminate()
		except:
			return

class Disk:
	"""Interface for block devices"""

	SLEEP_TIME = .1
	RETRIES = 20
	NTFS_LABEL_CHARS = r'abcdefghijklmnopqrstuvwxyz0123456789!§$%&()@-_#=[]{}€'
	FAT_LABEL_CHARS = r'abcdefghijklmnopqrstuvwxyz0123456789!§$%&()@-_#'

	def __init__(self, disk: Path | str, coreutils: CoreUtils | None = None):
		self._disk_path = Path(disk)
		self._cu = coreutils if coreutils else CoreUtils()
		if not self._cu.is_disk(self._disk_path):
			raise OSError(f"Root device {self._disk_path} is not a disk")

	def bad_label(self, label, fs):
		'''Check if string would be a valid file system label'''
		if fs == 'ntfs':
			max_len = 32
			valid_chars = self.NTFS_LABEL_CHARS
		elif fs == 'exfat':
			max_len = 15
			valid_chars = self.FAT_LABEL_CHARS
		else:
			max_len = 11
			valid_chars = self.FAT_LABEL_CHARS
		if len(label) > max_len:
			return max_len
		for char in label:
			if char.lower() not in valid_chars:
				return char

	def run_parted(self, cmd: list[str, ...]) -> None:
		"""Run parted command"""
		stdout, stderr = self._cu.run(["parted", "--script", f"{self._disk_path}", *cmd])
		if stderr:
			raise ChildProcessError(stderr)

	def wait_new_partition(self, old_partitions: set[Path, ...] = set()) -> Path:
		"""Wait for new partition to be available"""
		for _ in range(self.RETRIES):
			sleep(self.SLEEP_TIME)
			if new_partitions := set(self._cu.get_partitions_of(self._disk_path)) - old_partitions:
				return Path(new_partitions.pop())
		raise OSError("No new partition was found")

	def run_mkfs(self, part: Path | str, fs: str, name: str) -> None:
		"""Run mkfs command"""
		cmd = ["mkfs", "-t"]
		if fs == "fat32":
			cmd.extend(["vfat", "-n", name])
		elif fs == "exfat":
			cmd.extend(["exfat", "-n", name])
		elif fs == "ntfs":
			cmd.extend(["ntfs", "-f", "-q", "-L", name])
		else:
			cmd.extend([fs, "-q", "-L", name])
		cmd.append(f"{part}")
		self._cu.run(cmd)

	def init_as_bu(self,
			mbr: bool = False,
			fs: str = "ntfs",
			name: str = "Volume"
		) -> Path:
		"""Create partition table, one big partition and filesystem"""
		table = "msdos" if mbr else "gpt"
		fs = fs.lower()
		self.run_parted(["mklabel", table])
		self.run_parted(["mkpart", "primary", fs, "0%", "100%"])
		part = self.wait_new_partition()
		self.run_mkfs(part, fs, name)
		return part

	def init_as_boot(self, name: str = "LIVEROOT") -> tuple[Path, Path]:
		"""Create gpt partition table, efi and root partition with filesystems"""
		self.run_parted(["mklabel", "gpt"])
		self.run_parted(["mkpart", "EFI", "fat32", "1MiB", "512MiB"])
		self.run_parted(["set", "1", "esp", "on"])
		efi_part = self.wait_new_partition()
		self.run_parted(["mkpart", "root", "ext4", "512MiB", "100%"])
		root_part = self.wait_new_partition({efi_part})
		self.run_mkfs(efi_part, "fat32", "EFI")
		self.run_mkfs(root_part, "ext4", name)
		return efi_part, root_part

class Installer:
	"""Interface to Arch Install Scripts"""

	PACSTRAP_PACKAGES = [
		"base", "base-devel",
		"ntfs-3g", "exfat-utils", "dosfstools"
		"python", "python-pyfiglet",
		
	]

	def __init__(self,
		disk: Path | str,
		name: str = "LIVEROOT",
		chroot: Path | str | None = None,
		script: Path | str | None = None,
		coreutils: CoreUtils | None = None
	):
		self._disk = Disk(disk)
		self._name = name
		self._cu = coreutils if coreutils else CoreUtils()
		self._chroot_path = Path(chroot).resolve() if chroot else f"/run/media/{getlogin()}/{CoreUtils.gen_uniq()}"
		self._script_path = Path(script).resolve() if script else Path(__file__).parent.joinpath("install.sh").resolve()
		self._proc = None

	def init_disk(self) -> None:
		"""Initialize disk"""
		self._efi_part, self._root_part = self._disk.init_as_boot(name=self._name)

	def mount(self) -> None:
		"""Mount root and ESP, then run pacstrap for base and base-devel into the chroot"""
		self._chroot_path = self._cu.mkdir(self._chroot_path, parents=True)
		self._cu.mount(self._root_part, self._chroot_path, ro=False)
		self._efi_mnt = self._chroot_path / "boot" / "efi"
		self._cu.mkdir(self._efi_mnt, parents=True)
		self._cu.mount(self._efi_part, self._efi_mnt, ro=False)

	def pacstrap(self) -> None:
		cmd = ["pacstrap", "-K", str(self._chroot_path)] + self.PACSTRAP_PACKAGES
		self.proc =self._cu.popen(cmd)
		for stdout in self.proc.stdout:
			if line := stdout.strip():
				yield line, self.proc.stderr.read()

	def run_in_chroot(self) -> None:
		"""Run a bash script inside the Arch install environment using arch-chroot (arch-install-scripts)."""
		if not self._script_path.is_file():
			raise FileNotFoundError(self._script_path)
		try:
			inner = self._script_path.relative_to(self._chroot_path)
		except ValueError as e:
			raise ValueError(
				f"Script must live on the mounted root filesystem (under {self._chroot_path}): {self._script_path}"
			) from e
		in_chroot = "/" + inner.as_posix()
		self.proc = self._cu.popen(["arch-chroot", str(self._chroot_path), "/bin/bash", in_chroot])
		for stdout in self.proc.stdout:
			if line := stdout.strip():
				yield line, self.proc.stderr.read()
