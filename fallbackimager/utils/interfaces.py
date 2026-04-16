#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from pathlib import Path
from time import sleep
from subprocess import Popen
from collections.abc import Generator
from . import CoreUtils, LoopDevice
from .size import Size
from .config import Config, Settings

class BlckD:
	"""Interface for the software writeblocker blckd"""
	
	def __init__(self, core_utils: CoreUtils | None = None):
		self._cu = core_utils if core_utils else CoreUtils()
		self._proc = None
		for self._path in (
			Path(__file__).parent.parent.joinpath("bin/blckd"),
			Path(__file__).parent.parent.joinpath("blckd"),
			Path(__file__).parent.joinpath("blckd"),
			Path("/opt/fallbackimager/bin/blckd"),
			Path("/usr/bin/blckd"),
			Path("/usr/local/bin/blckd")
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
			Path(__file__).parent.parent.joinpath("bin/fwrite"),
			Path(__file__).parent.parent.joinpath("fwrite"),
			Path(__file__).parent.joinpath("fwrite"),
			Path("/opt/fallbackimager/bin/fwrite"),
			Path("/usr/bin/fwrite"),
			Path("/usr/local/bin/fwrite")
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

	def wait_new_partition(self, old_partitions: set[Path] | None = None) -> Path:
		"""Wait for new partition to be available"""
		old_partitions = old_partitions or set()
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
			self.run_parted([
				"mkpart", "-a", "optimal", "primary", data_fs,
				(efi_size + root_size).string(precision=0), "100%"
			])
			data_part = self.wait_new_partition({efi_part, root_part})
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
		"dpkg",
		"debian-archive-keyring",
		"debootstrap"
	)

	DEFAULT_IMAGE_PATH = Path(__file__).parent.parent.parent.joinpath("fallbackup.img").resolve()

	def __init__(self,
		name: str | None = None,
		disk: Path | str = None,
		image: Path | str | None = None,
		image_size: Size | str | None = None,
		efi_size: Size | str | None = None,
		root: Path | str | None = None,
		root_size: Size | str | None = None,
		data_name: str | None = None,
		data_fs: str | None = None,
		debian_path: Path | str | None = None,
		debian_release: str | None = None,
		debian_arch: str | None = None,
		debian_url: str | None = None,
		config: Config | None = None,
		coreutils: CoreUtils | None = None
	):
		if disk and image:
			raise ValueError("Disk and image cannot be used together")
		self._config = config if config else Config()
		self.name = name if name else self._config.fallbackup.default_system_name
		self.disk = Path(disk).resolve() if disk else None
		self.image = Path(image).resolve() if image else self.DEFAULT_IMAGE_PATH
		self.image_size = image_size if image_size else self._config.fallbackup.default_image_size
		self.efi_size = efi_size if efi_size else self._config.fallbackup.default_efi_size
		self.root_size = root_size if root_size else self._config.fallbackup.default_root_size
		self.root_mnt = Path(root).resolve() if root else None
		self.data_name = data_name if data_name else self._config.fallbackup.default_data_name
		self.data_fs = data_fs if data_fs else self._config.fallbackup.default_data_filesystem
		self.debian_path = Path(debian_path).resolve() if debian_path else Path(self._config.fallbackup.local_debootstrap)
		self.debian_release = debian_release if debian_release else self._config.fallbackup.default_release
		self.debian_arch = debian_arch if debian_arch else self._config.fallbackup.default_architecture
		self.debian_url = debian_url if debian_url else self._config.fallbackup.default_url
		self.debian_include = self._config.fallbackup.debootstrap_include
		self._cu = coreutils if coreutils else CoreUtils()
		self._f = FWrite(self._cu)
		self.efi_partition = None
		self.root_partition = None
		self.data_partition = None
		self.efi_mnt = None
		self.src_root = None
		self._loop = None

	def init_disk(self, disk: Path | str | None = None, image: Path | str | None = None) -> tuple[Path, Path, Path]:
		"""Initialize device to use as bootable disk"""
		if disk and image:
			raise ValueError("disk and image cannot be used together")
		if image:
			self.disk = None
			self.image = Path(image).resolve()
		elif disk:
			self.disk = Path(disk).resolve()
			self.image = None
		if not self.disk:
			if not self.image:
				self.image = Path(__file__).parent.parent.parent.joinpath(f"{self.name.lower()}.img").resolve()
			if not self.image.exists():
				self.image.open("wb").truncate(int(self.image_size))
			self._loop = LoopDevice(self.image)
			self.disk = self._loop.dev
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
		debian_path: Path | str = None,
		debian_release: str | None = None,
		debian_url: str | None = None,
	) -> Generator[str, None, None]:
		"""Run debootstrap"""
		self.debian_path = Path(debian_path).resolve() if debian_path else self.debian_path
		self.debian_release = debian_release if debian_release else self.debian_release
		self.debian_url = debian_url if debian_url else self.debian_url
		proc = self._cu.popen(["debootstrap",
			"--arch", self._config.fallbackup.architectur,
			f"--include={','.join(self.debian_include)}",
			self.debian_release,
			f"{self.debian_path}",
			self.debian_url
		])
		for line in proc.stdout:
			yield line.strip()

	def cp_root(self, debian_path: Path | str | None = None, root_mnt: Path | str | None = None) -> None:
		"""Copy files from src_root to root directory (/) in installation"""
		if debian_path:
			self.debian_path = Path(debian_path).resolve()
		if root_mnt:
			self.root_mnt = Path(root_mnt).resolve()
		if not self.debian_path.is_dir():
			raise NotADirectoryError(f"Source {self.debian_path} is not a directory")
		if not self.root_mnt.is_dir():
			raise NotADirectoryError(f"Mount point {self.root_mnt} is not a directory")
		self._cu.cp_into(self.debian_path, self.root_mnt)

	def gen_fstab(self) -> str:
		"""Generate fstab file"""
		fstab = f"UUID={self._cu.get_uuid(self.efi_partition)} /boot/efi vfat umask=0077 0 2\n"
		fstab += f"UUID={self._cu.get_uuid(self.root_partition)} / ext4 errors=remount-ro 0 1\n"
		if self.data_partition:
			fstab += f"UUID={self._cu.get_uuid(self.data_partition)} /mnt/data ntfs-3g rw,uid=1000,gid=1000,umask=000,nofail 0 0\n"
		self._f.write(stdout, self.root_mnt / "etc" / "fstab")
		return fstab

	def gen_boot(self, src_root: Path | str | None = None) -> None:
		"""Install bootloader"""
		if src_root:
			self.src_root = Path(src_root).resolve()
		self._cu.mkdir(self.efi_mnt / "EFI" / "BOOT", parents=True, chown=False)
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
		boot_uuid = self._cu.get_uuid(self.efi_partition)
		root_uuid = self._cu.get_uuid(self.root_partition)
		self._f.write(f"""# FALLBACKUP grub.cfg
set default=0
set timeout=2
search --no-floppy --fs-uuid --set=root {boot_uuid}

menuentry "{self.name}" {{
	insmod gzio
	insmod part_gpt
	insmod ext2
	search --no-floppy --fs-uuid --set=root {boot_uuid}
	linux /vmlinuz root=UUID={root_uuid} rw acpi=off
	initrd /initrd.img
}}
""",
			self.efi_mnt / "EFI" / "BOOT" / "grub.cfg"
		)
		self._cu.cp(self.src_root / "vmlinuz", self.efi_mnt)
		self._cu.cp(self.src_root / "initrd.img", self.efi_mnt)

	def gen_autostart(self) -> None:
		"""Generate autologin and autostart services"""
		self._f.write("LANG=en_US.UTF-8\n", self.root_mnt / "etc" / "locale.conf")
		self._f.write(f"{self.name}\n", self.root_mnt / "etc" / "hostname")
		self._f.write("""# FALLBACKUP service
[Unit]
Description=Run FALLBACKUP script
Conflicts=getty@tty1.service
After=systemd-user-sessions.service
Wants=systemd-user-sessions.service

[Service]
# Run as root and take over TTY1
Type=simple
ExecStart=/usr/bin/bash /opt/fallbackimager/fallbackup.sh
User=root
WorkingDirectory=/root
StandardInput=tty-force
StandardOutput=tty
StandardError=tty
TTYPath=/dev/tty1
# Restarts the script if it crashes/exits
Restart=always
RestartSec=1

[Install]
WantedBy=multi-user.target
""", self.root_mnt / "etc" / "systemd" / "system" / "fallbackup.service")
		self._cu.ln("/dev/null", self.root_mnt / "etc" / "systemd" / "system" / "getty@tty1.service")
		self._cu.ln(
			self.root_mnt / "etc" / "systemd" / "system" / "fallbackup.service",
			self.root_mnt / "etc" / "systemd" / "system" / "multi-user.target.wants" / "fallbackup.service"
		)

	def cp_fallbackimager(self,
		keymap: str | None = None,
		examiner_name: str | None = None,
		segment_size: str | int | Size | None = None,
		notes: str | None = None,
		verify: bool | None = None
	) -> None:
		"""Copy fallbackimager to /opt/fallbackimager/ in installation"""
		self._cu.cp(Path(__file__).parent.parent, self.root_mnt / "opt")
		settings = Settings(self._config)
		settings.keymap = keymap if keymap else self._config.fallbackup.default_keymap
		settings.examiner_name = examiner_name if examiner_name else self._config.fallbackup.default_examiner_name
		settings.segment_size = segment_size if segment_size else self._config.fallbackup.default_segment_size
		settings.notes = notes if notes else self._config.default_settings.notes
		settings.fallbackup_verify = verify if verify is not None else self._config.default_settings.fallbackup_verify
		settings.save(self.root_mnt / self._config.settings.etc_path)

	def umount(self) -> None:
		"""Umount partitions and detach loop image"""
		exceptions = list()
		if self.efi_mnt:
			try:
				self._cu.umount(self.efi_mnt)
			except Exception as e:
				exceptions.append(e)
		if self.root_mnt:
			try:
				self._cu.umount(self.root_mnt)
			except Exception as e:
				exceptions.append(e)
		if self._loop:
			try:
				self._loop.detach()
			except Exception as e:
				exceptions.append(e)
		if exceptions:
			raise Exception("Errors occured while unmounting:\n" + "\n".join(f"{type(e.__name__)}: {e}" for e in exceptions))
