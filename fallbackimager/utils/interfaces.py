#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from pathlib import Path
from time import sleep
from os import getlogin
from subprocess import Popen, PIPE, STDOUT
from . import CoreUtils, Mount
from .size import Size

class BlckD:
	"""Interface for the software writeblocker blckd"""
	
	def __init__(self, core_utils: CoreUtils | None = None):
		self._cu = core_utils if core_utils else CoreUtils()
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
			self._proc = self._cu.popen([self._path], start_new_session=True)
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

class FWrite:
	"""Interface for the mini write tool fwrite"""
	
	def __init__(self, core_utils: CoreUtils | None = None):
		self._cu = core_utils if core_utils else CoreUtils()
		for self._path in (
			Path(__file__).parent.parent.joinpath('bin/fwrite'),
			Path(__file__).parent.parent.joinpath('fwrite'),
			Path(__file__).parent.joinpath('fwrite'),
			Path('/usr/bin/fwrite'),
			Path('/usr/local/bin/fwrite')
		):
			if self._path.is_file():
				return
		raise FileNotFoundError("fwrite not found")

	def write(self, text: str, file: Path | str) -> None:
		"""Write text to file"""
		stdout, stderr = self._cu.run([self._path, text, file])
		if stderr:
			raise ChildProcessError(stderr)

class Disk:
	"""Interface for block devices"""

	SLEEP_TIME = .1
	RETRIES = 20
	NTFS_LABEL_CHARS = r'abcdefghijklmnopqrstuvwxyz0123456789!§$%&()@-_#=[]{}€'
	FAT_LABEL_CHARS = r'abcdefghijklmnopqrstuvwxyz0123456789!§$%&()@-_#'

	def __init__(self, disk: Path | str, coreutils: CoreUtils | None = None):
		self._disk_path = Path(disk)
		self._cu = coreutils if coreutils else CoreUtils()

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

	def init_as_boot(self, name: str = "BOOTDISK", efi_size: Size | str = "512MiB") -> tuple[Path, Path]:
		"""Create gpt partition table, efi and root partition with filesystems"""
		self.run_parted(["mklabel", "gpt"])
		self.run_parted(["mkpart", "EFI", "fat32", "1MiB", efi_size.string(precision=0) if isinstance(efi_size, Size) else f"{efi_size}"])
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
		"base", "linux", "linux-firmware",
		"e2fsprogs", "ntfs-3g", "exfat-utils", "dosfstools",
		"libewf", "python", "python-pyfiglet", "python-termcolor"
	]

	def __init__(self,
		image: Path | str = None,
		name: str = "LIVEROOT",
		dev_size: Size | str = "4GiB",
		efi_size: Size | str = "512MiB",
		root: Path | str | None = None,
		coreutils: CoreUtils | None = None
	):
		self.image = Path(image) if image else Path(__file__).parent.parent.joinpath(f"{name.lower()}.img").resolve()
		self.name = name
		self.dev_size = dev_size if isinstance(dev_size, Size) else Size(dev_size)
		self.efi_size = efi_size
		self.root = root
		self._cu = coreutils if coreutils else CoreUtils()
		self._f = FWrite(self._cu)
		self.loop = None
		self.efi_partition = None
		self.root_partition = None
		self.root_mnt = None
		self.efi_mnt = None

	def mkloop(self) -> Path:
		"""Create loop device, partitions and mount"""
		with open(self.image, "wb") as f:
			f.truncate(self.dev_size)
		self.loop = self._cu.losetup(self.image)
		self.efi_partition, self.root_partition = Disk(self.loop).init_as_boot(name=self.name, efi_size = self.efi_size)
		self.root_mnt = self._cu.mount(self.root_partition, mnt=self.root, ro=False)
		self.efi_mnt = self._cu.mount(self.efi_partition, mnt=self.root_mnt / "boot" / "efi", ro=False)
		return self.root_mnt

	def pacstrap(self) -> int:
		"""Run pacstrap for base and base-devel into the chroot"""
		proc = self._cu.popen(["pacstrap", "-K", self.root_mnt, *self.PACSTRAP_PACKAGES], merge_stderr=True)
		for line in proc.stdout:
			print(line.strip())
		proc.wait()
		return proc.stderr.read().strip()

	def generate_fstab(self) -> None:
		"""Generate fstab file"""
		stdout, stderr = self._cu.run(["genfstab", "-U", self.root_mnt])
		if stderr:
			raise ChildProcessError(stderr)
		self._f.write(stdout, self.root_mnt.joinpath("etc/fstab"))
		return stdout

	def mkboot(self) -> None:
		"""Install bootloader"""
		stdout, stderr = self._cu.run(["bootctl", f"--esp-path={self.root_mnt/'boot'/'efi'}", "install"])
		if stderr:
			raise ChildProcessError(stderr)
		self._f.write("""default  fallbackboot.conf
timeout  2
console-mode max
editor   no
""", self.root_mnt / "boot" / "loader" / "loader.conf")
		boot_loader_entries = self.root_mnt / "boot" / "loader" / "entries"
		root_uuid = self._cu.get_uuid(self.root_partition)
		self._cu.mkdir(boot_loader_entries, parents=True)
		self._f.write(f"""title   FallbackBoot
linux   /vmlinuz-linux
initrd  /initramfs-linux.img
options root=UUID={root_uuid} rw
""", boot_loader_entries / "fallbackboot.conf")


