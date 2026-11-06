#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import atexit
import os
import signal
from pathlib import Path
from time import sleep
from subprocess import DEVNULL, Popen
from getpass import getuser
from collections.abc import Generator
from . import CoreUtils, LoopDevice
from .size import Size
from .config import Config, FallbackupSettings
from .tools import find_tool

__user__ = getuser()

class BlckD:
	"""Interface for the software writeblocker blckd"""
	
	def __init__(self, core_utils: CoreUtils | None = None):
		self._cu = core_utils if core_utils else CoreUtils()
		self._proc = None
		self._pgid = None
		self._atexit = False
		for self._path in (
			Path(__file__).resolve().parents[2] / "blckd",
			Path(__file__).resolve().parents[2] / "bin" / "blckd",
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
		from .tools import find_tool
		if found := find_tool("blckd"):
			self._path = Path(found)

	def is_available(self) -> bool:
		"""Return True if blockd was found"""
		return self._path is not None

	def start(self) -> bool:
		"""Launch blckd in the background. New block devices are set read-only."""
		if self.is_alive():
			return True
		if not self._path:
			return False
		try:
			if CoreUtils.i_am_root():
				self._launch(detach_with_setsid=False, start_new_session=True)
			else:
				# sudo keeps this TTY so a cached ticket works; setsid detaches
				# blckd from the TUI so Ctrl+C does not kill it.
				self._launch(detach_with_setsid=True, start_new_session=False)
				if not self.is_alive():
					self._launch(detach_with_setsid=False, start_new_session=True)
			if not self.is_alive():
				self._proc = None
				self._pgid = None
				return False
			if not self._atexit:
				atexit.register(self.stop)
				self._atexit = True
			return True
		except Exception:
			self._proc = None
			self._pgid = None
			return False

	def _launch(self, detach_with_setsid: bool, start_new_session: bool) -> None:
		"""Start blckd. sudo keeps this TTY unless start_new_session is set."""
		cmd = [f"{self._path}"]
		if detach_with_setsid and not CoreUtils.i_am_root():
			for setsid in (Path("/usr/bin/setsid"), Path("/bin/setsid")):
				if setsid.is_file():
					cmd = [f"{setsid}", f"{self._path}"]
					break
		self._proc = self._cu.popen(
			cmd,
			stdin=DEVNULL,
			stdout=DEVNULL,
			stderr=DEVNULL,
			start_new_session=start_new_session,
			as_root=True,
		)
		try:
			self._pgid = os.getpgid(self._proc.pid)
		except Exception:
			self._pgid = self._proc.pid if self._proc is not None else None
		sleep(0.2)

	def get_pid(self) -> int | None:
		"""Get PID of blckd process"""
		try:
			if self._proc is not None and self._proc.poll() is None:
				return self._proc.pid
		except Exception:
			pass
		pids = self._named_pids()
		return pids[0] if pids else None

	def is_alive(self) -> bool:
		"""Check if process is alive"""
		try:
			if self._proc is not None and self._proc.poll() is None:
				return True
		except Exception:
			pass
		return bool(self._named_pids())

	def _kill(self, sig: str, target: str) -> None:
		"""Signal blckd. sudo is required when blckd was started as root."""
		cmd = ["kill", f"-{sig}", "--", target]
		try:
			if self._cu is not None:
				self._cu.run(cmd, as_root=True)
		except Exception:
			pass
		try:
			num = signal.SIGKILL if sig == "KILL" else signal.SIGTERM
			if target.startswith("-"):
				os.killpg(int(target[1:]), num)
			else:
				os.kill(int(target), num)
		except Exception:
			pass

	def _named_pids(self) -> list[int]:
		"""PIDs of running blckd processes, including leftovers from a previous session."""
		found: list[int] = []
		try:
			for pid in CoreUtils.get_pid("blckd"):
				if pid and pid > 1:
					found.append(pid)
		except Exception:
			pass
		return found

	def stop(self) -> None:
		"""Stop blckd. New devices are then handled as usual."""
		proc = self._proc
		pgid = self._pgid
		pid = None
		try:
			if proc is not None:
				pid = proc.pid
		except Exception:
			pass
		if pgid and pgid > 1:
			try:
				if pgid != os.getpgrp():
					self._kill("TERM", f"-{pgid}")
			except Exception:
				self._kill("TERM", f"-{pgid}")
		if pid:
			self._kill("TERM", str(pid))
		if proc is not None:
			try:
				if proc.poll() is None:
					try:
						proc.terminate()
					except Exception:
						pass
					try:
						proc.wait(timeout=2)
					except Exception:
						if pgid and pgid > 1:
							self._kill("KILL", f"-{pgid}")
						if pid:
							self._kill("KILL", str(pid))
						try:
							proc.kill()
						except Exception:
							pass
						try:
							proc.wait(timeout=1)
						except Exception:
							pass
			except Exception:
				pass
		self._proc = None
		self._pgid = None
		leftover = self._named_pids()
		for extra in leftover:
			self._kill("TERM", str(extra))
		if leftover:
			sleep(0.2)
			for extra in self._named_pids():
				self._kill("KILL", str(extra))

class FWrite:
	"""Interface for the mini write tool fwrite"""
	
	def __init__(self, core_utils: CoreUtils | None = None):
		self._cu = core_utils if core_utils else CoreUtils()
		found = find_tool("fwrite")
		if found:
			self._path = Path(found)
			return
		raise FileNotFoundError("fwrite executable not found (run ./make-c.sh)")

	def write(self, text: str, file: Path | str) -> None:
		"""Write text to file as root (image trees are not user-writable)."""
		path = Path(file)
		self._cu.mkdir(path.parent, parents=True, chown=False)
		stdout, stderr = self._cu.run([f"{self._path}", f"{text}", f"{path}"], as_root=True)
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
		fs = fs.lower()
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
		name: str = "FALLBACKIMAGER",
		efi_size: Size | str = "1GiB",
		root_size: Size | str = "100%",
		bu_name: str = "DATA",
		bu_fs: str = "ntfs",
		with_data: bool = False,
	) -> tuple[Path, Path, Path | None]:
		"""GPT: EFI, system, and optionally a data partition for mkewf."""
		efi_size = efi_size if isinstance(efi_size, Size) else Size(efi_size)
		if with_data:
			if root_size in (None, "", "100%"):
				raise ValueError("A data partition needs a root size less than 100%")
			root_size = root_size if isinstance(root_size, Size) else Size(root_size)
		self.run_parted(["mklabel", "gpt"])
		efi_end = efi_size.string(precision=0)
		self.run_parted(["mkpart", "EFI", "fat32", "1MiB", efi_end])
		self.run_parted(["set", "1", "esp", "on"])
		efi_part = self.wait_new_partition()
		if with_data:
			root_end = (efi_size + root_size).string(precision=0)
			self.run_parted(["mkpart", "system", "ext4", efi_end, root_end])
			root_part = self.wait_new_partition({efi_part})
			self.run_parted(["mkpart", "data", bu_fs, root_end, "100%"])
			bu_part = self.wait_new_partition({efi_part, root_part})
		else:
			self.run_parted(["mkpart", "system", "ext4", efi_end, "100%"])
			root_part = self.wait_new_partition({efi_part})
			bu_part = None
		self.run_mkfs(efi_part, "fat32", "EFI")
		self.run_mkfs(root_part, "ext4", name)
		if bu_part:
			self.run_mkfs(bu_part, bu_fs, bu_name)
		sleep(0.5)
		for part in (efi_part, root_part, bu_part):
			if part:
				self._cu.unmount_if_mounted(part)
		return efi_part, root_part, bu_part

class Installer:
	"""Build a Debian-stable FallbackImager boot image (EFI + system [+ data])."""

	DEFAULT_IMAGE_PATH = Path(__file__).resolve().parents[2].joinpath("fallbackimager.img")
	REPO_ROOT = Path(__file__).resolve().parents[2]
	PKG_ROOT = Path(__file__).resolve().parents[1]
	TOOLS = ("mkewf", "chckewf", "blockdevsro", "blckd", "fwrite")
	# Signed EFI packages run grub-install in postinst; debootstrap cannot
	# configure them. They are downloaded and unpacked onto the image later.
	# python3-curses is Ubuntu; Debian ships curses in python3.
	DEBOOTSTRAP_SKIP_PACKAGES = {
		"grub-efi-amd64",
		"grub-efi-amd64-signed",
		"shim-signed",
		"shim-helpers-amd64-signed",
		"python3-curses",
	}
	EFI_PACKAGES = (
		"shim-signed",
		"shim-helpers-amd64-signed",
		"grub-efi-amd64-signed",
		"grub-efi-amd64-bin",
	)
	SHIM_FILES = (
		"usr/lib/shim/shimx64.efi.signed",
		"usr/lib/shim/shimx64.efi",
	)
	GRUB_FILES = (
		"usr/lib/grub/x86_64-efi-signed/grubx64.efi.signed",
		"usr/lib/grub/x86_64-efi/monolithic/grubx64.efi",
	)
	MOK_FILES = (
		"usr/lib/shim/mmx64.efi.signed",
		"usr/lib/shim/mmx64.efi",
	)

	def __init__(self,
		name: str | None = None,
		efi_size: Size | str | None = None,
		root_size: Size | str | None = None,
		bu_name: str | None = None,
		bu_fs: str | None = None,
		with_data: bool = False,
		config: Config | None = None,
		coreutils: CoreUtils | None = None
	):
		self._config = config if config else Config()
		fb = getattr(self._config, "fallbackup", None)
		self.name = name or getattr(fb, "root_name", None) or "FALLBACKIMAGER"
		self.efi_size = efi_size or getattr(fb, "efi_size", None) or "1GiB"
		self.root_size = root_size or getattr(fb, "root_size", None) or "8GiB"
		self.bu_name = bu_name or getattr(fb, "bu_name", None) or "DATA"
		self.bu_fs = (bu_fs or getattr(fb, "bu_fs", None) or "ntfs").lower()
		self.with_data = bool(with_data)
		self.debian_path = Path(getattr(fb, "local_debootstrap", None) or "/var/cache/debootstrap")
		self.debian_release = getattr(fb, "release", None) or "stable"
		self.debian_url = getattr(fb, "url", None) or "http://deb.debian.org/debian"
		self.debian_include = getattr(fb, "debootstrap_include", None) or (
			"linux-image-amd64", "initramfs-tools",
			"systemd-sysv", "coreutils", "bash", "util-linux", "util-linux-extra",
			"kmod", "kbd", "console-data", "python3",
			"libdeflate0", "e2fsprogs", "ntfs-3g", "exfatprogs", "dosfstools",
			"locales", "ca-certificates",
		)
		self.debian_arch = getattr(fb, "arch", None) or "amd64"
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

	def _drop_automounts(self) -> None:
		"""Unmount desktop automounts of the new partitions (label FALLBACKIMAGER)."""
		sleep(0.5)
		for part in (self.efi_partition, self.root_partition, self.bu_partition):
			if part:
				self._cu.unmount_if_mounted(part)

	def init_disk(self, disk: Path | str) -> Path:
		"""Initialize device to use as bootable disk"""
		self.disk = Path(disk).resolve()
		self.efi_partition, self.root_partition, self.bu_partition = Disk(self.disk, coreutils=self._cu).init_as_boot(
			name = self.name,
			efi_size = self.efi_size,
			root_size = self.root_size if self.with_data else "100%",
			bu_name = self.bu_name,
			bu_fs = self.bu_fs,
			with_data = self.with_data,
		)
		return self.disk

	def init_image(self, image: Path | str, image_size: Size | None = None, disk: Path | str | None = None) -> Path:
		"""Initialize image and loop device"""
		if disk:
			self.disk = Path(disk).resolve()
		if image_size:
			self.image_size = Size(image_size)
		elif disk:
			self.image_size = self._cu.get_blockdev_size(self.disk)
		else:
			raise ValueError("Either disk or image_size must be provided")
		self.image = Path(image).resolve()
		self.image.open("wb").truncate(int(self.image_size))
		self._loop = LoopDevice(self.image)
		self.efi_partition, self.root_partition, self.bu_partition = Disk(self._loop.dev, coreutils=self._cu).init_as_boot(
			name = self.name,
			efi_size = self.efi_size,
			root_size = self.root_size if self.with_data else "100%",
			bu_name = self.bu_name,
			bu_fs = self.bu_fs,
			with_data = self.with_data,
		)
		return self._loop.dev

	def mount(self) -> tuple[Path, Path]:
		"""Mount system and EFI partitions (EFI at /boot/efi).

		Use /mnt/fallbackimager, not /run/media/<user>/<label>: after mkfs,
		udisks automounts the labeled volume there and fwrite cannot write
		root-owned files such as /etc/fstab.
		"""
		self._drop_automounts()
		root_mnt = self.root_mnt or Path("/mnt/fallbackimager")
		self.root_mnt = self._cu.mount(self.root_partition, mnt=root_mnt, ro=False)
		efi_dir = self.root_mnt / "boot" / "efi"
		self._cu.mkdir(efi_dir, parents=True, chown=False)
		self.efi_mnt = self._cu.mount(self.efi_partition, mnt=efi_dir, ro=False)
		return self.efi_mnt, self.root_mnt

	def debian_tree_ok(self, path: Path | str | None = None) -> bool:
		"""True if path is a finished Debian root, not a leftover debootstrap dir."""
		root = Path(path) if path else self.debian_path
		if not root.is_dir():
			return False
		sh = root / "bin" / "sh"
		if not sh.exists():
			sh = root / "usr" / "bin" / "sh"
		if not sh.exists():
			return False
		if not (root / "usr" / "bin" / "dpkg").exists() and not (root / "usr" / "bin" / "apt-get").exists():
			return False
		if (root / "vmlinuz").exists() or (root / "boot" / "vmlinuz").exists():
			return True
		boot = root / "boot"
		return boot.is_dir() and any(boot.glob("vmlinuz-*"))

	def _debootstrap_include(self) -> list[str]:
		include = [p for p in self.debian_include if p and p not in self.DEBOOTSTRAP_SKIP_PACKAGES]
		for extra in ("linux-image-amd64", "initramfs-tools"):
			if extra not in include:
				include.append(extra)
		return include

	def debootstrap(self, path: Path | str | None = None, release: str | None = None, url: str | None = None) -> Generator[str, ...]:
		"""Run debootstrap (stdio inherited so wget cannot fill a pipe and hang)."""
		if path:
			self.debian_path = Path(path).resolve()
		if release:
			self.debian_release = release
		if url:
			self.debian_url = url
		if self.debian_path.exists():
			self._cu.rmrf(self.debian_path)
		self._cu.mkdir(self.debian_path, parents=True, chown=False)
		include = ",".join(self._debootstrap_include())
		yield "Running debootstrap %s (%s) -> %s" % (self.debian_release, self.debian_arch, self.debian_path)
		proc = self._cu.popen(
			[
				"debootstrap",
				"--variant=minbase",
				"--arch", self.debian_arch,
				f"--include={include}",
				self.debian_release,
				f"{self.debian_path}",
				self.debian_url,
			],
			stdout=None,
			stderr=None,
		)
		status = proc.wait()
		if status != 0:
			log = self.debian_path / "debootstrap" / "debootstrap.log"
			detail = ""
			if log.is_file():
				try:
					detail = log.read_text(errors="replace")[-4000:]
				except OSError:
					detail = ""
			raise ChildProcessError(
				"debootstrap failed with status %s%s"
				% (status, ("\n" + detail) if detail else "")
			)
		if not self.debian_tree_ok(self.debian_path):
			raise ChildProcessError(
				"debootstrap finished but %s is not a usable Debian tree" % self.debian_path
			)
		yield "Fetching EFI bootloader packages into the Debian cache"
		self._install_efi_packages(self.debian_path, fetch=True)
		yield "debootstrap finished"

	def prepare_debian(
		self,
		path: Path | str | None = None,
		release: str | None = None,
		url: str | None = None,
		force: bool = False,
	) -> Generator[str, ...]:
		"""Use the Debian cache. Download only when force (--download) is set."""
		if path:
			self.debian_path = Path(path).resolve()
		if force:
			yield from self.debootstrap(path=path, release=release, url=url)
			return
		if self.debian_tree_ok(self.debian_path):
			yield "Using Debian cache at %s" % self.debian_path
			return
		raise FileNotFoundError(
			"Debian cache at %s is missing or incomplete. Pass --download" % self.debian_path
		)

	def cp_root(self, path: Path | str | None = None) -> Path:
		"""Copy files from src_root to root directory (/) in installation"""
		if path:
			self.debian_path = Path(path).resolve()
		if not self.debian_path.is_dir():
			raise NotADirectoryError(f"Source {self.debian_path} is not a directory")
		if not self.debian_tree_ok(self.debian_path):
			raise FileNotFoundError(
				"Debian cache at %s is incomplete (no kernel/dpkg). "
				"Re-run with --download" % self.debian_path
			)
		if not self.root_mnt.is_dir():
			raise NotADirectoryError(f"Mount point {self.root_mnt} is not a directory")
		self._cu.cp_into(self.debian_path, self.root_mnt)
		return self.root_mnt

	def gen_fstab(self) -> str:
		"""Generate fstab file"""
		fstab = f"UUID={self._cu.get_uuid(self.root_partition)} / ext4 errors=remount-ro 0 1\n"
		fstab += f"UUID={self._cu.get_uuid(self.efi_partition)} /boot/efi vfat umask=0077 0 2\n"
		if self.bu_partition:
			if self.bu_fs == "ntfs":
				fs = "ntfs-3g"
			elif self.bu_fs == "fat32":
				fs = "vfat"
			else:
				fs = self.bu_fs
			fstab += (
				f"UUID={self._cu.get_uuid(self.bu_partition)} /mnt/data {fs} "
				"rw,uid=0,gid=0,umask=000,nofail 0 0\n"
			)
		self._f.write(fstab, self.root_mnt / "etc" / "fstab")
		return fstab

	def _root_file(self, rels: tuple[str, ...], root: Path | None = None) -> Path | None:
		base = root if root is not None else self.root_mnt
		for rel in rels:
			path = base.joinpath(*rel.split("/"))
			if path.is_file():
				return path
		return None

	def _kernel_file(self, name: str) -> Path:
		for cand in (self.root_mnt / name, self.root_mnt / "boot" / name):
			if cand.exists():
				return cand
		boot = self.root_mnt / "boot"
		prefix = "vmlinuz-" if name.startswith("vmlinuz") else "initrd.img-"
		if boot.is_dir():
			matches = sorted(p for p in boot.glob(prefix + "*") if p.is_file())
			if matches:
				return matches[-1]
		raise FileNotFoundError("Missing %s in the Debian tree" % name)

	def _setup_chroot(self, root: Path) -> list[Path]:
		mounted = list[Path]()
		for rel, extra in (
			("proc", ["-t", "proc", "proc"]),
			("sys", ["-t", "sysfs", "sysfs"]),
			("dev", ["--bind", "/dev"]),
		):
			dest = root / rel
			self._cu.mkdir(dest, parents=True, chown=False)
			stdout, stderr = self._cu.run(["mount", *extra, f"{dest}"], as_root=True)
			if stderr and "already mounted" not in stderr.lower():
				raise ChildProcessError(stderr)
			mounted.append(dest)
		resolv = root / "etc" / "resolv.conf"
		self._cu.mkdir(resolv.parent, parents=True, chown=False)
		self._f.write("nameserver 1.1.1.1\nnameserver 9.9.9.9\n", resolv)
		return mounted

	def _teardown_chroot(self, mounted: list[Path]) -> None:
		for mnt in reversed(mounted):
			try:
				self._cu.umount(mnt, rmdir=False)
			except Exception:
				self._cu.run(["umount", "-l", f"{mnt}"], as_root=True)

	def _install_efi_packages(self, root: Path, fetch: bool = False) -> None:
		"""Unpack signed EFI debs into root. Network only when fetch is True (--download)."""
		if self._root_file(self.SHIM_FILES, root) and self._root_file(self.GRUB_FILES, root):
			return
		mounted = self._setup_chroot(root)
		try:
			if fetch:
				update = self._cu.popen(
					["chroot", f"{root}", "apt-get", "update"],
					stdout=None,
					stderr=None,
					as_root=True,
				)
				if update.wait() != 0:
					raise ChildProcessError("apt-get update failed in the Debian tree")
				install = self._cu.popen(
					[
						"chroot", f"{root}", "env", "DEBIAN_FRONTEND=noninteractive",
						"apt-get", "install", "-y", "-d", "--no-install-recommends",
						*self.EFI_PACKAGES,
					],
					stdout=None,
					stderr=None,
					as_root=True,
				)
				if install.wait() != 0:
					raise ChildProcessError("apt-get download of EFI bootloader packages failed")
			archives = root / "var" / "cache" / "apt" / "archives"
			wanted = set(self.EFI_PACKAGES)
			extracted = False
			for deb in archives.glob("*.deb"):
				pkg = deb.name.split("_", 1)[0]
				if pkg not in wanted:
					continue
				extract = self._cu.popen(
					["chroot", f"{root}", "dpkg-deb", "-x", f"/var/cache/apt/archives/{deb.name}", "/"],
					stdout=None,
					stderr=None,
					as_root=True,
				)
				if extract.wait() != 0:
					raise ChildProcessError("dpkg-deb -x %s failed" % deb.name)
				extracted = True
			if fetch and not extracted:
				raise ChildProcessError("apt downloaded no EFI bootloader packages")
		finally:
			self._teardown_chroot(mounted)

	def gen_boot(self) -> Path:
		"""Install bootloader (signed shim+grub when present, else unsigned grub)."""
		efi_boot = self.efi_mnt / "EFI" / "BOOT"
		self._cu.mkdir(efi_boot, parents=True, chown=False)
		shim = self._root_file(self.SHIM_FILES)
		grub = self._root_file(self.GRUB_FILES)
		mok = self._root_file(self.MOK_FILES)
		if shim and grub:
			self._cu.cp(shim, efi_boot / "BOOTX64.EFI")
			self._cu.cp(grub, efi_boot / "grubx64.efi")
			if mok:
				self._cu.cp(mok, efi_boot / "mmx64.efi")
		elif grub:
			self._cu.cp(grub, efi_boot / "BOOTX64.EFI")
		else:
			raise FileNotFoundError(
				"No EFI bootloader in the Debian tree (shim or grub). Re-run with --download"
			)
		boot_uuid = self._cu.get_uuid(self.efi_partition)
		root_uuid = self._cu.get_uuid(self.root_partition)
		self._f.write(f"""# FallbackImager grub.cfg
set default=0
set timeout=2
set timeout_style=menu
search --no-floppy --fs-uuid --set=root {boot_uuid}

menuentry "{self.name}" {{
	insmod gzio
	insmod part_gpt
	insmod fat
	search --no-floppy --fs-uuid --set=root {boot_uuid}
	linux /vmlinuz root=UUID={root_uuid} rw
	initrd /initrd.img
}}
""",
			efi_boot / "grub.cfg"
		)
		for name in ("vmlinuz", "initrd.img"):
			src = self._kernel_file(name)
			stdout, stderr = self._cu.run(
				["cp", "-vL", f"{src}", f"{self.efi_mnt / name}"],
				as_root=True,
			)
			if stderr:
				raise ChildProcessError(stderr)
		return self.efi_mnt

	def gen_autostart(self) -> None:
		"""Locale, hostname, root autologin on tty1, blockdevsro, acquire dialog."""
		etc = self.root_mnt / "etc"
		sd = etc / "systemd" / "system"
		self._cu.mkdir(self.root_mnt / "mnt" / "data", parents=True, chown=False)
		self._f.write("LANG=en_US.UTF-8\n", etc / "locale.conf")
		self._f.write(f"{self.name}\n", etc / "hostname")
		getty_dropin = sd / "getty@tty1.service.d"
		self._cu.mkdir(getty_dropin, parents=True, chown=False)
		self._f.write("""[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin root --noclear - $TERM
""", getty_dropin / "autologin.conf")
		self._f.write("""# FallbackImager acquire dialog on tty1
if [ "$(tty)" = "/dev/tty1" ]; then
	export PYTHONPATH=/opt/fallbackimager
	/opt/fallbackimager/blockdevsro
	sleep 2
	while true; do
		python3 /opt/fallbackimager/fallbackup.py
	done
fi
""", self.root_mnt / "root" / ".bash_profile")

	def cp_fallbackimager(self) -> Path:
		"""Copy FallbackImager package and C tools to /opt/fallbackimager."""
		opt_path = self.root_mnt / "opt"
		self._cu.mkdir(opt_path, parents=True, chown=False)
		self._cu.cp(self.PKG_ROOT, opt_path)
		pkg = opt_path / "fallbackimager"
		for name in self.TOOLS:
			src = self.REPO_ROOT / name
			if not src.is_file():
				raise FileNotFoundError("%s not found; run ./make-c.sh first" % name)
			self._cu.cp(src, pkg / name)
			self._cu.run(["chmod", "0755", str(pkg / name)])
		for extra in ("LICENSE", "c/mkewf.c", "c/chckewf.c", "c/blockdevsro.c", "c/blckd.c", "c/fwrite.c"):
			src = self.REPO_ROOT / extra
			if src.is_file():
				self._cu.cp(src, pkg / src.name)
		return pkg

	def gen_settings(self, keymap: str | None = None, examiner: str | None = None) -> Path:
		"""Generate settings file"""
		fb = getattr(self._config, "fallbackup", None)
		raw = getattr(fb, "settings_path", None) or "/etc/fallbackimager/settings.toml"
		settings_path = self.root_mnt / str(raw).strip("/")
		settings = FallbackupSettings(self._config, path=settings_path)
		if keymap:
			settings.keymap = keymap
		if examiner:
			settings.examiner_name = examiner
		self._cu.mkdir(settings_path.parent, parents=True)
		self._f.write(settings.generate_text(), settings_path)
		return settings_path

	def umount(self) -> None:
		"""Unmount EFI, chroot binds, and the system partition.

		Keep /boot/efi on the image (do not rmdir it). The host mountpoint
		/mnt/fallbackimager is removed if empty; a busy rmdir is not fatal.
		"""
		exceptions = list[Exception]()
		if self.root_mnt:
			for rel in ("dev", "sys", "proc"):
				self._cu.run(["umount", "-l", f"{self.root_mnt / rel}"], as_root=True)
		if self.efi_mnt:
			try:
				self._cu.umount(self.efi_mnt, rmdir=False)
			except Exception:
				stdout, stderr = self._cu.run(["umount", "-l", f"{self.efi_mnt}"], as_root=True)
				if stderr and "not mounted" not in stderr.lower():
					exceptions.append(ChildProcessError(stderr))
			self.efi_mnt = None
		if self.root_mnt:
			try:
				self._cu.umount(self.root_mnt, rmdir=False)
			except Exception:
				stdout, stderr = self._cu.run(
					["umount", "-R", "-l", f"{self.root_mnt}"], as_root=True
				)
				if stderr and "not mounted" not in stderr.lower():
					exceptions.append(ChildProcessError(stderr))
			self._cu.run(["rmdir", f"{self.root_mnt}"], as_root=True)
			self.root_mnt = None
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