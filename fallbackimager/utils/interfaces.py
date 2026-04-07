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

		ARCH_REQUIREMENTS = (
		"e2fsprogs",
		"ntfs-3g",
		"exfatprogs",
		"dosfstools"
	)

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
		elif fs == 'fat32':
			max_len = 11
			valid_chars = self.FAT_LABEL_CHARS
		else:
			max_len = 16
			valid_chars = self.NTFS_LABEL_CHARS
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
		name: str = "FALLBACK",
		efi_size: Size | str = "1GiB",
		root_size: Size | str = "100%",
		data_name: str = "DATA",
		data_fs: str = "ntfs"
	) -> tuple[Path, Path, ...]:
		"""Create gpt partition table, efi and root partition with filesystems"""
		efi_size = efi_size if isinstance(efi_size, Size) else Size(efi_size)
		if root_size != "100%":
			root_size = root_size if isinstance(root_size, Size) else Size(root_size)
		self.run_parted(["mklabel", "gpt"])
		self.run_parted(["mkpart", "EFI", "fat32", "1MiB", efi_size.string(precision=0)])
		self.run_parted(["set", "1", "esp", "on"])
		efi_part = self.wait_new_partition()
		self.run_parted(["mkpart", "root", "ext4",
			efi_size.string(precision=0), root_size.string(precision=0) if root_size != "100%" else "100%"])
		root_part = self.wait_new_partition({efi_part})
		if root_size != "100%":
			self.run_parted(["mkpart", "-a", "optimal" "primary", data_fs, (efi_size+root_size).string(precision=0), "100%"])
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

	ARCH_REQUIREMENTS = (
		"arch-install-scripts",
		"debootstrap",
		"virtualbox"
	)

	DEBOOTSRAP_INCLUDE = (
		"linux-image-amd64",
		"grub-efi-amd64-signed",
		"shim-signed",
		"systemd-sysv",
		"python3",
		"python3-termcolor",
		"python3-pyfiglet",
		"ewf-tools",
		"e2fsprogs",
		"ntfs-3g",
		"exfatprogs",
		"dosfstools"
	)

	def __init__(self,
		name: str = "FALLBACK",
		disk: Path | str = None,
		loop_image: Path | str | None = None,
		loop_size: Size | str = "4GiB",
		efi_size: Size | str = "1GiB",
		root: Path | str | None = None,
		root_size: Size | str = "100%",
		data_name: str = "DATA",
		data_fs: str = "ntfs",
		coreutils: CoreUtils | None = None
	):
		self.name = name
		if disk and loop_image:
			raise ValueError("disk and loop_image cannot be used together")
		self.disk = disk
		self.loop_image = loop_image
		self.loop_size = loop_size if isinstance(loop_size, Size) else Size(loop_size)
		self.efi_size = efi_size if isinstance(efi_size, Size) else Size(efi_size)
		self.root_mnt = root
		self.root_size = root_size.string(precision=0) if isinstance(root_size, Size) else f"{root_size}"
		self.data_name = data_name
		self.data_fs = data_fs
		self._cu = coreutils if coreutils else CoreUtils()
		self._f = FWrite(self._cu)
		self.efi_partition = None
		self.root_partition = None
		self.data_partition = None
		self.efi_mnt = None
		self.root_mnt = None
		self.src_root = None

	def init_disk(self) -> tuple[Path, Path, Path]:
		"""Initialize device to use as bootable disk"""
		if self.loop_image:
			self.disk = None
			self.loop_image = Path(self.loop_image) if self.loop_image else Path(__file__).parent.parent.joinpath(f"{self.name.lower()}.img").resolve()
			self.loop_size = self.loop_size if isinstance(self.loop_size, Size) else Size(self.loop_size)
		else:
			if not self.disk:
				raise ValueError("disk or loop_image is required")
			self.disk = Path(self.disk)
			self.loop_image = None
			self.loop_size = None
		if self.loop_image:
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
		self.efi_mnt = self._cu.mount(self.efi_partition, mnt=self.root_mnt / "boot", ro=False)
		return self.efi_mnt,self.root_mnt

	def debootstrap(self,
		root_dir: Path | str = None,
		release: str = "stable",
		url: str = "http://deb.debian.org/debian"
	) -> Generator[str, ...]:
		"""Run debootstrap"""
		self.src_root = Path(root_dir) if root_dir else self.root_mnt
		proc = self._cu.popen(["debootstrap",
			"--arch", "amd64",
			f"--include={','.join(self.DEBOOTSRAP_INCLUDE)}",
			release,
			f"{self.src_root}",
			url
		], merge_stderr=True)
		for line in proc.stdout:
			yield(line.strip())

	def gen_fstab(self) -> None:
		"""Generate fstab file"""
		stdout, stderr = self._cu.run(["genfstab", "-U", self.root_mnt])
		if stderr:
			raise ChildProcessError(stderr)
		self._f.write(stdout, self.root_mnt / "etc" / "fstab")
		return stdout

	def gen_boot(self, src_root: Path | str = None) -> None:
		"""Install bootloader"""
		if src_root:
			self.src_root = Path(src_root)
		self._cu.cp(
			self.src_root / "usr" / "lib" / "shim" / "shimx64.efi.signed",
			self.efi_mnt / "EFI" / "BOOT" / "BOOTX64.EFI"
		)
		self._cu.cp(
			self.src_root / "usr" / "lib" / "grub" / "x86_64-efi-signed" / "grubx64.efi.signed",
			self.efi_mnt / "EFI" / "BOOT" / "grubx64.efi"
		)
		self._cu.cp(
			self.src_root / "usr" / "lib" / "shim" / "mmx64.efi",
			self.efi_mnt / "EFI" / "BOOT" / "mmx64.efi"
		)
		root_uuid = self._cu.get_uuid(self.root_partition)
		grub_cfg = "set default=0\nset timeout=2\n\n"
		grub_cfg += f'menuentry "{self.name}"' + "{"
		grub_cfg += f"""
	search --no-floppy --fs-uuid --set=root {root_uuid}
	linux /vmlinuz root=UUID={root_uuid} rw quiet
    initrd /initrd.img
""" + "}\n"
		self._f.write(grub_cfg, self.efi_mnt / "grub" / "grub.cfg")
		self._cu.cp(self.src_root / "vmlinuz", self.efi_mnt)
		self._cu.cp(self.src_root / "initrd.img", self.efi_mnt)

	def gen_autostart(self) -> None:
		"""Generate autologin and autostart services"""
		self._f.write("LANG=en_US.UTF-8\n", self.root_mnt / "etc" / "locale.conf")
		getty_dir = self.root_mnt / "etc" / "systemd" / "system" / "getty@tty1.service.d"
		self._cu.mkdir(getty_dir)
		self._f.write("""[Service]
ExecStart=
ExecStart=-/sbin/agetty -o '-p -- \\u' --noclear --autologin root %I $TERM
""", getty_dir / "autologin.conf")
		self._f.write("""#!/usr/bin/bash

# This is the FALLBACKBOOT/FALLBACKUP startup script

/opt/fallbackimager.bin/blockdevsro	# set not mounted block devices to read only
while true; do	# run fallbackup.py in endless loop
	/usr/bin/python3 /opt/fallbackimager/fallbackup.py
""", self.root_mnt / "root" / ".bash_profile")

	def cp_fallbackimager(self) -> None:
		"""Copy fallbackimager to /opt/fallbackimager/ in installation"""
		self._cu.cp(Path(__file__).parent.parent, self.root_mnt / "opt" / "fallbackimager")

	def cp_root(self, src_root: Path | str) -> None:
		"""Copy root files to /root/ in installation"""
		self._cu.cp(src_root, self.root_mnt)

	def gen_vdi(self, raw: Path | str | None = None, vdi: Path | str | None = None) -> None:
		"""Generate vdi image from raw image"""
		if not raw:
			raw = self.loop_image
		if not vdi:
			vdi = self.loop_image.with_suffix(".vdi")
		self._cu.run(["vboxmanage", "convertfromraw", raw, vdi])

	def __del__(self) -> None:
		"""Umount partitions and detach loop image"""
		if self.efi_mnt:
			self._cu.umount(self.efi_mnt)
		if self.root_mnt:
			self._cu.umount(self.root_mnt)
		if self.loop_image:
			self._cu.lodetach(self.loop_image)
