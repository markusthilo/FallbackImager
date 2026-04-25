#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from pathlib import Path
from time import sleep
from subprocess import Popen
from getpass import getuser
from collections.abc import Generator
from . import CoreUtils, LoopDevice
from .size import Size
from .config import Config, FallbackupSettings

__user__ = getuser()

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
		bu_name: str = "BU",
		bu_fs: str = "ntfs"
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
				"mkpart", "-a", "optimal", "primary", bu_fs,
				(efi_size + root_size).string(precision=0), "100%"
			])
			bu_part = self.wait_new_partition({efi_part, root_part})
		else:
			bu_part = None
		self.run_mkfs(efi_part, "fat32", "EFI")
		self.run_mkfs(root_part, "ext4", name)
		if bu_part:
			self.run_mkfs(bu_part, bu_fs, bu_name)
		return efi_part, root_part, bu_part

class Installer:
	"""Interface to Arch Install Scripts"""

	DEFAULT_IMAGE_PATH = Path(__file__).parent.parent.parent.joinpath("fallbackup.img").resolve()

	def __init__(self,
		name: str | None = None,
		efi_size: Size | str | None = None,
		root_size: Size | str | None = None,
		bu_name: str | None = None,
		bu_fs: str | None = None,
		config: Config | None = None,
		coreutils: CoreUtils | None = None
	):
		self._config = config if config else Config()
		self.name = name if name else self._config.fallbackup.root_name
		self.efi_size = efi_size if efi_size else self._config.fallbackup.efi_size
		self.root_size = root_size if root_size else self._config.fallbackup.root_size
		self.bu_name = bu_name if bu_name else self._config.fallbackup.bu_name
		self.bu_fs = bu_fs if bu_fs else self._config.fallbackup.bu_fs
		self.debian_path = Path(self._config.fallbackup.local_debootstrap)
		self.debian_release = self._config.fallbackup.release
		self.debian_arch = self._config.fallbackup.arch
		self.debian_url = self._config.fallbackup.url
		self.debian_include = self._config.fallbackup.debootstrap_include
		self.disk = None
		self.image = None
		self.image_size = None
		self.efi_partition = None
		self.root_partition = None
		self.bu_partition = None
		self.efi_mnt = None
		self.root_mnt = None
		self._cu = coreutils if coreutils else CoreUtils()
		self._f = FWrite(self._cu)
		self._loop = None

	def init_disk(self, disk: Path | str) -> Path:
		"""Initialize device to use as bootable disk"""
		self.disk = Path(disk).resolve()
		self.efi_partition, self.root_partition, self.bu_partition = Disk(self.disk).init_as_boot(
			name = self.name,
			efi_size = self.efi_size,
			root_size = self.root_size,
			bu_name = self.bu_name,
			bu_fs = self.bu_fs
		)
		return self.disk

	def init_image(self, image: Path | str, image_size: Size | None = None, disk: Path | str | None = None) -> Path:
		"""Initialize image and loop device"""
		if disk:
			self.disk = Path(disk).resolve()
			self.image_size = self._cu.get_blockdev_size(self.disk)
		elif image_size:
			self.image_size = Size(image_size)
		else:
			raise ValueError("Either disk or image_size must be provided")
		self.image = Path(image).resolve()
		self.image.open("wb").truncate(int(self.image_size))
		self._loop = LoopDevice(self.image)
		self.efi_partition, self.root_partition, self.bu_partition = Disk(self._loop.dev).init_as_boot(
			name = self.name,
			efi_size = self.efi_size,
			root_size = self.root_size,
			bu_name = self.bu_name,
			bu_fs = self.bu_fs
		)
		return self._loop.dev

	def mount(self) -> tuple[Path, Path]:
		"""Mount partitions"""
		self.root_mnt = self._cu.mount(self.root_partition, mnt=self.root_mnt, ro=False)
		self.efi_mnt = self._cu.mount(self.efi_partition, mnt=self.root_mnt / "boot", ro=False)
		return self.efi_mnt, self.root_mnt

	def debootstrap(self, path: Path | str | None = None, release: str | None = None, url: str | None = None) -> Generator[str, ...]:
		"""Run debootstrap"""
		if path:
			self.debian_path = Path(path).resolve()
		if release:
			self.debian_release = release
		if url:
			self.debian_url = url
		self._cu.rmrf(self.debian_path)
		proc = self._cu.popen(["debootstrap",
			"--arch", self.debian_arch,
			f"--include={','.join(self.debian_include)}",
			self.debian_release,
			f"{self.debian_path}",
			self.debian_url
		])
		for line in proc.stdout:
			yield line.strip()

	def cp_root(self, path: Path | str | None = None) -> Path:
		"""Copy files from src_root to root directory (/) in installation"""
		if path:
			self.debian_path = Path(path).resolve()
		if not self.debian_path.is_dir():
			raise NotADirectoryError(f"Source {self.debian_path} is not a directory")
		if not self.root_mnt.is_dir():
			raise NotADirectoryError(f"Mount point {self.root_mnt} is not a directory")
		self._cu.cp_into(self.debian_path, self.root_mnt)
		return self.root_mnt

	def gen_fstab(self) -> str:
		"""Generate fstab file"""
		fstab = f"UUID={self._cu.get_uuid(self.efi_partition)} /boot/efi vfat umask=0077 0 2\n"
		fstab += f"UUID={self._cu.get_uuid(self.root_partition)} / ext4 errors=remount-ro 0 1\n"
		if self.bu_partition:
			fstab += f"UUID={self._cu.get_uuid(self.bu_partition)} /mnt/data ntfs-3g rw,uid=1000,gid=1000,umask=000,nofail 0 0\n"
		self._f.write(fstab, self.root_mnt / "etc" / "fstab")
		return fstab

	def gen_boot(self) -> Path:
		"""Install bootloader"""
		self._cu.mkdir(self.efi_mnt / "EFI" / "BOOT", parents=True, chown=False)
		self._cu.cp(
			self.root_mnt / "usr" / "lib" / "shim" / "shimx64.efi.signed",
			self.efi_mnt / "EFI" / "BOOT" / "BOOTX64.EFI"
		)
		self._cu.cp(
			self.root_mnt / "usr" / "lib" / "grub" / "x86_64-efi-signed" / "grubx64.efi.signed",
			self.efi_mnt / "EFI" / "BOOT" / "grubx64.efi"
		)
		self._cu.cp(
			self.root_mnt / "usr" / "lib" / "shim" / "mmx64.efi",
			self.efi_mnt / "EFI" / "BOOT" / "mmx64.efi"
		)
		boot_uuid = self._cu.get_uuid(self.efi_partition)
		root_uuid = self._cu.get_uuid(self.root_partition)
		self._f.write(f"""# FALLBACKUP grub.cfg
set default=0
set timeout=2
set timeout_style=menu
search --no-floppy --fs-uuid --set=root {boot_uuid}

menuentry "{self.name}" {{
	insmod gzio
	insmod part_gpt
	insmod ext2
	search --no-floppy --fs-uuid --set=root {boot_uuid}
	linux /vmlinuz root=UUID={root_uuid} rw acpi=off loglevel=7 systemd.show_status=yes systemd.log_target=console systemd.log_level=info
	initrd /initrd.img
}}
""",
			self.efi_mnt / "EFI" / "BOOT" / "grub.cfg"
		)
		self._cu.cp(self.root_mnt / "vmlinuz", self.efi_mnt)
		self._cu.cp(self.root_mnt / "initrd.img", self.efi_mnt)
		return self.efi_mnt

	def gen_autostart(self) -> None:
		"""Boot into FALLBACKUP only: custom default.target, no getty / multi-user."""
		etc = self.root_mnt / "etc"
		sd = etc / "systemd" / "system"
		self._f.write("LANG=en_US.UTF-8\n", etc / "locale.conf")
		self._f.write(f"{self.name}\n", etc / "hostname")
		self._f.write("""# Appliance-style boot: default.target -> this, so multi-user/getty never runs.
# Sysinit, udev, journald, and fstab mounts still run; only the script is meant for operators.
[Unit]
Description=FALLBACKUP appliance
DefaultDependencies=no
Documentation=man:systemd.special(7)
Requires=sysinit.target local-fs.target
After=sysinit.target local-fs.target
Wants=blockdevsro.service
Wants=fallbackup.service
Conflicts=shutdown.target
Before=shutdown.target
AllowIsolate=yes
""", sd / "fallbackup.target")
		self._f.write("""# Prepare block devices once before running FALLBACKUP UI
[Unit]
Description=Set non-system block devices read-only
DefaultDependencies=no
After=local-fs.target sysinit.target
Before=fallbackup.service
Wants=local-fs.target

[Service]
Type=oneshot
ExecStart=/opt/fallbackimager/bin/blockdevsro
RemainAfterExit=yes

[Install]
WantedBy=fallbackup.target
""", sd / "blockdevsro.service")
		self._f.write("""# FALLBACKUP service
[Unit]
Description=Run FALLBACKUP script
DefaultDependencies=no
After=local-fs.target sysinit.target blockdevsro.service
Requires=blockdevsro.service

[Service]
Type=simple
ExecStart=/usr/bin/python3 /opt/fallbackimager/fallbackup.py
User=root
WorkingDirectory=/root
StandardInput=tty-force
StandardOutput=tty
StandardError=tty
TTYPath=/dev/tty1
Restart=always
RestartSec=1

[Install]
WantedBy=fallbackup.target
""", sd / "fallbackup.service")
		self._cu.ln("/etc/systemd/system/fallbackup.target", sd / "default.target")
		return etc

	def cp_fallbackimager(self, keymap: str | None = None, examiner: str | None = None) -> tuple[Path, Path]:
		"""Copy fallbackimager to /opt/fallbackimager/ in installation"""
		opt_path = self.root_mnt / "opt"
		settings_path = self.root_mnt / self._config.fallbackup.settings_path.strip("/")
		self._cu.cp(Path(__file__).parent.parent, opt_path)
		settings = FallbackupSettings(self._config)
		if keymap:
			settings.keymap = keymap
		if examiner:
			settings.examiner_name = examiner
		if not settings.examiner_name:
			settings.examiner_name = __user__.upper()
		self._cu.mkdir(settings_path.parent, parents=True)
		self._f.write(settings.generate_text(), settings_path)
		return opt_path, settings_path

	def umount(self) -> None:
		"""Umount partitions and detach loop image"""
		exceptions = list[Exception]()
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
			raise Exception("Errors occured while unmounting:\n" + "\n".join(f"{type(e).__name__}: {e}" for e in exceptions))

	def dd(self, bs: Size | str = "4M") -> Generator[str, ...]:
		"""Run dd command to copy image to disk"""
		if isinstance(bs, Size):
			bs = bs.string(precision=0)
		proc = self._cu.popen(["dd", f"if={self.image}", f"of={self.disk}", f"bs={bs}", "conv=fsync", "status=progress"])
		for line in proc.stdout:
			yield line.strip()