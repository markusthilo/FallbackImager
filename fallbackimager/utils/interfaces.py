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
		raise FileNotFoundError("fwrite executable not found")

	def write(self, text: str, file: Path | str) -> None:
		"""Write text to file"""
		stdout, stderr = self._cu.run([self._path, text, file])
		if stderr:
			raise ChildProcessError(stderr)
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
			name: str = "BACKUP"
		) -> Path:
		"""Create partition table, one big partition and filesystem"""
		table = "msdos" if mbr else "gpt"
		fs = fs.lower()
		self.run_parted(["mklabel", table])
		self.run_parted(["mkpart", "primary", fs, "0%", "100%"])
		part = self.wait_new_partition()
		self.run_mkfs(part, fs, name)
		return part

	def init_as_boot(self,
		name: str = "FBOOT",
		efi_size: Size | str = "512MiB",
		root_size: Size | str = "100%",
		data_name: str = "DATA",
		data_fs: str = "ntfs"
	) -> tuple[Path, Path, ...]:
		"""Create gpt partition table, efi and root partition with filesystems"""
		efi_size = efi_size.string(precision=0) if isinstance(efi_size, Size) else f"{efi_size}"
		if root_size != "100%":
			root_size = root_size.string(precision=0) if isinstance(root_size, Size) else f"{root_size}"
		self.run_parted(["mklabel", "gpt"])
		self.run_parted(["mkpart", "EFI", "fat32", "1MiB", efi_size])
		self.run_parted(["set", "1", "esp", "on"])
		efi_part = self.wait_new_partition()
		self.run_parted(["mkpart", "root", "ext4", "512MiB", root_size])
		root_part = self.wait_new_partition({efi_part})
		if root_size != "100%":
			self.run_parted(["mkpart", "-a", "optimal" "primary", data_fs, "0%", "100%"])
			data_part = self.wait_new_partition({efi_part})
		else:
			data_part = None
		self.run_mkfs(efi_part, "fat32", "EFI")
		self.run_mkfs(root_part, "ext4", name)
		if data_part:
			self.run_mkfs(data_part, data_fs, data_name)
		return efi_part, root_part, data_part

class Installer:
	"""Interface to Arch Install Scripts"""

	PACSTRAP_PACKAGES = [
		"base", "linux", "linux-firmware", "intel-ucode", "amd-ucode",
		"e2fsprogs", "ntfs-3g", "exfat-utils", "dosfstools",
		"libewf", "python", "python-pyfiglet", "python-termcolor"
	]

	def __init__(self,
		disk: Path | str = None,
		name: str = "FBOOT",
		efi_size: Size | str = "512MiB",
		root: Path | str | None = None,
		root_size: Size | str = "100%",
		data_name: str = "DATA",
		data_fs: str = "ntfs",
		coreutils: CoreUtils | None = None
	):
		self.disk = Path(disk) if disk else None
		self.name = name
		self.efi_size = efi_size
		self.root_mnt = root
		self.root_size = root_size.string(precision=0) if isinstance(root_size, Size) else f"{root_size}"
		self.data_name = data_name
		self.data_fs = data_fs
		self._cu = coreutils if coreutils else CoreUtils()
		self._f = FWrite(self._cu)
		self.loop_image = None
		self.loop_size = None
		self.efi_partition = None
		self.root_partition = None
		self.data_partition = None
		self.efi_mnt = None
		self.root_mnt = None
		self.data_mnt = None

	def init_disk(self, loop_image: Path | str | None = None, loop_size: Size | str = Size("4GiB")) -> tuple[Path, Path, Path]:
		"""Initialize device to use as bootable disk"""
		if not self.disk or loop_image:
			self.loop_size = loop_size if isinstance(loop_size, Size) else Size(loop_size)
			self.loop_image = Path(loop_image) if loop_image else Path(__file__).parent.parent.joinpath(f"{self.name.lower()}.img").resolve()
			with open(self.loop_image, "wb") as f:
				f.truncate(self.loop_size)
				self.disk = self._cu.losetup(self.loop_image)
		self.efi_partition, self.root_partition, self.data_partition = Disk(self.disk).init_as_boot(
			name = self.name,
			efi_size = self.efi_size,
			root_size = self.root_size,
			data_name = self.data_name,
			data_fs = self.data_fs
		)
		return self.efi_partition, self.root_partition, self.data_partition

	def mount(self) -> tuple[Path, Path]:
		"""Mount partitions"""
		self.root_mnt = self._cu.mount(self.root_partition, mnt=self.root_mnt, ro=False)
		self.efi_mnt = self._cu.mount(self.efi_partition, mnt=self.root_mnt / "boot" / "efi", ro=False)
		if self.data_partition:
			self.data_mnt = self._cu.mount(self.data_partition, mnt=self.root_mnt / "mnt", ro=False)
		return self.root_mnt, self.data_mnt

	def pacstrap(self) -> str:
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
		self._f.write("default fallbackboot.conf\ntimeout 2\nconsole-mode max\neditor no\n", self.root_mnt / "boot" / "loader" / "loader.conf")
		boot_loader_entries = self.root_mnt / "boot" / "loader" / "entries"
		root_uuid = self._cu.get_uuid(self.root_partition)
		self._cu.mkdir(boot_loader_entries, parents=True)
		self._f.write(f"title FallbackBoot\nlinux /vmlinuz-linux\ninitrd /initramfs-linux.img\noptions root=UUID={root_uuid} rw\n",
			boot_loader_entries / "fallbackboot.conf")
		return stdout



"""# Custom systemd service for console getty

[Unit]
Description=Getty on %I
Documentation=man:agetty(8) man:systemd-getty-generator(8)
Documentation=https://0pointer.de/blog/projects/serial-console.html
After=systemd-user-sessions.service plymouth-quit-wait.service getty-pre.target

# If additional gettys are spawned during boot then we should make
# sure that this is synchronized before getty.target, even though
# getty.target didn't actually pull it in.
Before=getty.target
IgnoreOnIsolate=yes

# IgnoreOnIsolate causes issues with sulogin, if someone isolates
# rescue.target or starts rescue.service from multi-user.target or
# graphical.target.
Conflicts=rescue.service
Before=rescue.service

# On systems without virtual consoles, don't start any getty. Note
# that serial gettys are covered by serial-getty@.service, not this
# unit.
ConditionPathExists=/dev/tty0

[Service]
ExecStart=-/usr/bin/agetty --autologin root --noclear - ${TERM}

Type=idle
Restart=always
RestartSec=0
UtmpIdentifier=%I
StandardInput=tty
StandardOutput=tty
TTYPath=/dev/%I
TTYReset=yes
TTYVHangup=yes
TTYVTDisallocate=yes
IgnoreSIGPIPE=no
SendSIGHUP=yes

ImportCredential=tty.virtual.%I.agetty.*:agetty.
ImportCredential=tty.virtual.%I.login.*:login.
ImportCredential=agetty.*
ImportCredential=login.*
ImportCredential=shell.*

# Unset locale for the console getty since the console has problems
# displaying some internationalized messages.
UnsetEnvironment=LANG LANGUAGE LC_CTYPE LC_NUMERIC LC_TIME LC_COLLATE LC_MONETARY LC_MESSAGES LC_PAPER LC_NAME LC_ADDRESS LC_TELEPHONE LC_MEASUREMENT LC_IDENTIFICATION

[Install]
Alias=autovt@.service

WantedBy=getty.target
DefaultInstance=tty1
"""

def __del__(self) -> None:
	"""Umount partitions and detach loop image"""
	if self.root_mnt:
		self._cu.umount(self.root_mnt)
	if self.efi_mnt:
		self._cu.umount(self.efi_mnt)
	if self.data_mnt:
		self._cu.umount(self.data_mnt)
	if self.loop_image:
		self._cu.lodetach(self.loop_image)
