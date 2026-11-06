#!/usr/bin/env python3
# -*- coding: utf-8 -*-

__author__ = "Markus Thilo"
__license__ = "MIT"
__email__ = "markus.thilo@proton.me"
__description__ = "Basic utilities for FallbackImager"

from subprocess import Popen, PIPE, run
from platform import node, system, release, machine
from threading import Thread
from os import environ, getuid, getlogin, getpid
from time import time
from hashlib import md5
from base64 import b32encode
from pathlib import Path
from os import access, R_OK
from json import loads
from shlex import join as join_cmd
from typing import Generator
from .size import Size

class CoreUtils:
	"""Wrapper for core utilities"""

	### static methods where no root privileges are required ###

	@staticmethod
	def get_host() -> str:
		return f"{node()} ({system()} {release()} {machine()})"

	@staticmethod
	def i_am_root() -> bool:
		"""Return True if python is run as root"""
		return getuid() == 0

	@staticmethod
	def no_pw_sudo() -> bool:
		"""Return True if sudo does not need password"""
		ret = run(["sudo", "-n", "whoami"], capture_output=True, text=True)
		return not ret.stderr

	@staticmethod
	def are_readable(paths: list[Path | str, ...]) -> bool:
		"""Check if every path is readable"""
		for path in paths:
			if not access(path, R_OK):
				return False
		return True

	@staticmethod
	def login_user() -> str:
		"""User who started FallbackImager (euid), not the tty or project-dir owner.

		sudo python → SUDO_USER. su / normal run → getuid(). Never os.getlogin().
		"""
		if CoreUtils.i_am_root():
			sudo_user = environ.get("SUDO_USER")
			if sudo_user and sudo_user != "root":
				return sudo_user
		try:
			from pwd import getpwuid
			name = getpwuid(getuid()).pw_name
			if name:
				return name
		except Exception:
			pass
		if env := environ.get("SUDO_USER"):
			return env
		return environ.get("USER") or environ.get("LOGNAME") or (
			"root" if CoreUtils.i_am_root() else "nobody"
		)

	@staticmethod
	def get_pid(name: str) -> Generator[int, ...]:
		"""Find process ids to given program name"""
		ret = run(["ps", "-C", name, "-o", "pid="], capture_output=True, text=True)
		return (int(line.strip()) for line in ret.stdout.split("\n") if line)

	@staticmethod
	def nproc() -> int:
		"""Get number of CPU threads"""
		return int(run(["nproc"], capture_output=True, text=True).stdout.strip())

	@staticmethod
	def gen_uniq(len: int | None = None) -> str:
		"""Generate unique string from md5 of time * pid"""
		string = b32encode(md5(str(time()*getpid()).encode()).digest()).decode().rstrip("=")
		return string[:len] if len else string

	@staticmethod
	def pathable(arg: str) -> str:
		"""Replace chars not suitable for paths by _"""
		for char in " <>:'\"\\|!?=$*%()[]{}":
			arg = arg.replace(char, '_')
		return ''.join(char if ord(char) >= 32 else '_' for char in arg)

	@staticmethod
	def get_blockdevs(no_zram: bool = False, no_loop: bool = False) -> Generator[Path, ...]:
		"""Use lsblk with JSON output to get block devices"""
		return (
			Path(dev["path"]) for dev in loads(run(["lsblk", "--json", "-o", "PATH"],
				capture_output=True, text=True).stdout)["blockdevices"]
				if ( not no_zram or	not dev["path"].startswith("/dev/zram") )
				and ( not no_loop or not dev["path"].startswith("/dev/loop") )
		)

	@staticmethod
	def lsblk(
			dev: Path | str = None,
			no_zram: bool = False,
			no_loop: bool = False,
			no_zero_size: bool = False
		) -> dict[Path, dict]:
		"""Use lsblk"""
		cmd = [
			"lsblk",
			"--json", "-b",
			"-o", "PATH,LABEL,TYPE,SIZE,VENDOR,MODEL,REV,SERIAL,FSTYPE,RO,MOUNTPOINTS,PKNAME"
		]
		if dev:
			cmd.append(f'{dev}')
		blkdevs = {	# fill dict with json output from lsblk
			Path(dev["path"]): {
				"label": dev["label"] if dev["label"] else None,
				"type": dev["type"],
				"size": Size(dev["size"]),
				"vendor": dev["vendor"].strip() if dev["vendor"] else None,
				"model": dev["model"].strip() if dev["model"] else None,
				"rev": dev["rev"].strip() if dev["rev"] else None,
				"serial": dev["serial"].strip() if dev["serial"] else None,
				"fstype": dev["fstype"],
				"ro": dev["ro"] == 1,
				"mountpoints": tuple(Path(mp) for mp in (dev["mountpoints"] or []) if mp),
				"parent": Path("/dev") / dev["pkname"] if dev["pkname"] else ""
			} for dev in loads(run(cmd, capture_output=True, text=True).stdout)["blockdevices"]
				if ( not no_zram or	not dev["path"].startswith("/dev/zram") )
				and ( not no_loop or not dev["type"] == "loop" )
				and ( not no_zero_size or int(dev["size"] or 0) != 0 )
		}
		return blkdevs

	@staticmethod
	def get_rootdevs(no_zram: bool = False, no_loop: bool = False) -> Generator[Path, ...]:
		"""Get root devices = block devices without partition"""
		return (
			Path(dev["path"]) for dev in loads(run(["lsblk", "--json", "-d", "-o", "PATH,TYPE"],
				capture_output=True, text=True).stdout)["blockdevices"]
				if ( not no_zram or not dev["path"].startswith("/dev/zram") )
				and ( not no_loop or not dev["path"].startswith("/dev/loop") )
		)

	@staticmethod
	def get_rootdev_of(dev: Path | str) -> Path | None:
		"""Root device of given partition"""
		try:
			info = loads(run(["lsblk", "--json", "-o", "PATH,PKNAME", f"{dev}"],
				capture_output=True, text=True).stdout)["blockdevices"][0]
		except (IndexError, KeyError, TypeError, ValueError):
			return
		if pkname := info.get("pkname"):
			return Path("/dev") / pkname
		if path := info.get("path"):
			return Path(path)

	@staticmethod
	def get_partitions_of(rootdev: Path | str) -> Generator[Path, ...]:
		"""Use lsblk with JSON output to get partitions of given root device"""
		return (
			Path(dev["path"]) for dev in loads(run(["lsblk", "--json", "-o", "PATH,TYPE", f"{rootdev}"],
				capture_output=True, text=True).stdout)["blockdevices"]
				if dev["type"] == "part"
		)

	@staticmethod
	def get_mounted_partitions() -> Generator[Path, ...]:
		"""Get mounted partitions"""
		return (
			Path(dev["path"]) for dev in loads(run(["lsblk", "--json", "-o", "PATH,MOUNTPOINT"],
				capture_output=True, text=True).stdout)["blockdevices"]
				if dev["mountpoint"]
		)

	@staticmethod
	def get_mounted() -> Generator[Path, ...]:
		"""Get mounted partitions and their root devices"""
		mounted_partitions = tuple(CoreUtils.get_mounted_partitions())
		for rootdev in CoreUtils.get_rootdevs():
			yielded = False
			for part in CoreUtils.get_partitions_of(rootdev):
				if part in mounted_partitions:
					if not yielded:
						yield rootdev
						yielded = True
					yield part

	@staticmethod
	def get_not_mounted_rootdevs(no_zram: bool = False, no_loop: bool = False) -> Generator[Path, ...]:
		"""Get root devices that are not mounted"""
		mounted = tuple(CoreUtils.get_mounted())
		for dev in CoreUtils.get_rootdevs(no_zram, no_loop):
			if dev not in mounted:
				yield dev

	@staticmethod
	def starts_with(dev: str, prefixes: list[Path | str, ...]) -> bool:
		"""Return True if line starts with any of the prefixes"""
		prefixes = tuple(f"{prefix}" for prefix in prefixes)
		dev = f"{dev}"
		for prefix in prefixes:
			if dev.startswith(prefix):
				return True
		return False

	@staticmethod
	def devtree(no_zram: bool = False, no_loop: bool = False, no_mounted: bool = False) -> str:
		"""Get device tree"""
		exclude = list()
		if no_zram:
			exclude.append("/dev/zram")
		if no_loop:
			exclude.append("/dev/loop")
		if no_mounted:
			exclude.extend(CoreUtils.get_mounted())
		string = ""
		proc = Popen(["lsblk", "-o", "PATH,NAME,SIZE,TYPE", "-T=NAME", "-n"], stdout=PIPE, text=True)
		for raw in proc.stdout:
			if line := raw.strip():
				if CoreUtils.starts_with(line, exclude):
					continue
				try:
					string += line.split(" ", 1)[1].strip() + "\n"
				except IndexError:
					string += line + "\n"
		return string

	@staticmethod
	def is_mounted(dev: Path | str) -> bool:
		"""Return True if device is mounted"""
		return Path(dev) in tuple(CoreUtils.get_mounted_partitions())

	@staticmethod
	def get_uuid(dev: Path | str) -> str | None:
		"""Return UUID of given device = partition"""
		try:
			return loads(run(["lsblk", "--json", "-o", "UUID", f"{dev}"],
				capture_output=True, text=True).stdout)["blockdevices"][0]["uuid"]
		except IndexError:
			return

	@staticmethod
	def get_label(dev: Path | str) -> str | None:
		"""Return label of given device = block device or partition"""
		try:
			return loads(run(["lsblk", "--json", "-o", "LABEL", f"{dev}"],
				capture_output=True, text=True).stdout)["blockdevices"][0]["label"]
		except IndexError:
			return

	@staticmethod
	def get_short_infos(dev: Path | str) -> str | None:
		"""Return shrt one line infos about given device"""
		msg = ["lsblk", "-d", "-n", "-o"]
		if CoreUtils.is_partition(dev):
			msg.append("PATH,TYPE,SIZE,LABEL,FSTYPE")
		else:
			msg.append("PATH,TYPE,SIZE,VENDOR,MODEL")
		msg.append(f"{dev}")
		try:
			return run(msg, capture_output=True, text=True).stdout.strip()
		except:
			return

	@staticmethod
	def dev_type(dev: Path | str) -> str | None:
		"""Use lsblk with JSON output to get type"""
		try:
			return loads(run(["lsblk", "--json", "-o", "TYPE", f"{dev}"],
				capture_output=True, text=True).stdout)["blockdevices"][0]["type"]
		except IndexError:
			return	# -> None if dev is not found by lsblk

	@staticmethod
	def is_disk(dev: Path | str) -> bool | None:
		"""Use lsblk with JSON output to check if device is a disk"""
		return CoreUtils.dev_type(dev) == "disk"

	@staticmethod
	def is_partition(dev: Path | str) -> bool | None:
		"""Use lsblk with JSON output to check if device is a partition"""
		return CoreUtils.dev_type(dev) == "part"

	@staticmethod
	def is_ro(dev: Path | str) -> bool | None:
		"""Return True if device is read only"""
		try:
			return loads(run(["lsblk", "--json", "-o", "RO", f"{dev}"],
				capture_output=True, text=True).stdout)["blockdevices"][0]["ro"] == 1
		except IndexError:
			return	# -> None if dev is not found by lsblk

	@staticmethod
	def get_mountpoints_of(dev: Path | str) -> Generator[Path, None, None]:
		"""Get mointpoints of given device"""
		for mountpoint in run(["lsblk", "-n", "-o", "MOUNTPOINTS", f"{dev}"],
			capture_output=True, text=True).stdout.strip().split("\n"):
			if mountpoint:
				yield Path(mountpoint)

	@staticmethod
	def get_device_of(mnt: Path | str) -> Path | None:
		"""Get device of given mountpoint"""
		mnt = f"{mnt}"
		if mnt != "/":
			mnt = mnt.rstrip("/")
		for dev in loads(run(["lsblk", "--json", "-o", "PATH,MOUNTPOINTS"],
				capture_output=True, text=True).stdout)["blockdevices"]:
			if mnt in (dev.get("mountpoints") or []):
				return Path(dev["path"])

	@staticmethod
	def get_fs(dev: Path | str) -> str | None:
		"""Get filesystem type of given device"""
		return run(["lsblk", "-n", "-o", "FSTYPE", f"{dev}"],
			capture_output=True, text=True).stdout.strip()

	@staticmethod
	def is_empty_dir(path: Path | str) -> bool | None:
		"""Return True if directory is empty, False if populated, None if not a directory"""
		path = Path(path)
		if not path.is_dir():
			return
		return not any(path.iterdir())

	@staticmethod
	def loadkeys(keymap: str) -> str:
		"""Load keymap"""
		return run(["loadkeys", f"{keymap}"], capture_output=True, text=True).stderr.strip()

	### root / sudo required ###

	def __init__(self, password: str | None = None, sudo: bool = True):
		"""Generate object to use shell commands that may need root privileges.

		sudo=False keeps every command as the current user. sudo=True uses sudo
		when the process is not already root (password unless NOPASSWD).
		The TUI password is taken at most once; later sudo uses a cached ticket.
		"""
		self._sudo = False
		self._password = None
		self._sudo_cached = False
		if self.i_am_root():
			return
		if not sudo:
			return
		self._sudo = True
		if self._sudo_works():
			self._password = None
			self._sudo_cached = True
			return
		if not password:
			raise OSError("Password for sudo is required")
		self._password = password
		if self._sudo_works():
			self._sudo_cached = True
			return
		raise OSError("Password for sudo does not work")

	def has_sudo(self) -> bool:
		"""True if commands can run as root (already root, or sudo is enabled)."""
		return self.i_am_root() or bool(self._sudo)

	def set_sudo(self, password: str | None = None) -> None:
		"""Enable sudo. Raises OSError if a password is required and wrong."""
		if self.i_am_root():
			self._sudo = False
			self._password = None
			self._sudo_cached = False
			return
		prev = (self._sudo, self._password, self._sudo_cached)
		self._sudo = True
		self._password = password
		self._sudo_cached = False
		if self._sudo_works():
			self._sudo_cached = True
			if not password:
				self._password = None
			return
		self._sudo, self._password, self._sudo_cached = prev
		if not password:
			raise OSError("Password for sudo is required")
		raise OSError("Password for sudo does not work")

	def _use_root(self, as_root: bool | None) -> bool:
		"""Whether to prefix sudo. Already-root never uses a sudo wrapper."""
		if self.i_am_root():
			return False
		if as_root is False:
			return False
		if as_root is True:
			return True
		return bool(self._sudo)

	def _root_argv(self, cmd: list[str, ...], feed_password: bool) -> list[str, ...]:
		"""sudo argv. Cached ticket uses -n. Password is fed with -S, never -k."""
		argv = ["sudo"]
		if feed_password and self._password:
			argv.append("-S")
		else:
			argv.append("-n")
		argv.extend(f"{arg}" for arg in cmd)
		return argv

	def _gen_cmd(self, cmd: list[str, ...], as_root: bool | None = None) -> list[str, ...]:
		"""Build a command to run as subprocess from args"""
		plain = [f"{arg}" for arg in cmd]
		if not self._use_root(as_root):
			return plain
		feed = bool(self._password) and not self._sudo_cached
		return self._root_argv(plain, feed)

	def gen_repr(self, cmd: list[str, ...], as_root: bool | None = None) -> str:
		"""Generate readable command from args"""
		repr = ['sudo'] if self._use_root(as_root) else []
		repr.extend(f"{arg}" for arg in cmd)
		return join_cmd(repr)

	def popen(self, cmd: list[str, ...],
			stdout: int | None = PIPE,
			stderr: int | None = PIPE,
			stdin = None,
			text: bool = True,
			start_new_session: bool = False,
			as_root: bool | None = None,
			cwd: Path | str | None = None
		) -> Popen:
		"""Launch process. as_root=False never uses sudo.

		A new session has no TTY, so sudo -n cannot use a tty timestamp.
		If a password is stored, it is fed with -S in that case.
		"""
		plain = [f"{arg}" for arg in cmd]
		use_root = self._use_root(as_root)
		feed = bool(use_root and self._password and (
			not self._sudo_cached or start_new_session
		))
		argv = self._root_argv(plain, feed) if use_root else plain
		proc = Popen(
			argv,
			stdin = PIPE if feed else stdin,
			stdout = stdout,
			stderr = stderr,
			text = text,
			start_new_session = start_new_session,
			cwd = f"{cwd}" if cwd else None
		)
		if feed:
			secret = f"{self._password}\n"
			try:
				proc.stdin.write(secret if text else secret.encode())
				proc.stdin.flush()
				proc.stdin.close()
			except Exception:
				pass
			self._sudo_cached = True
		return proc

	def run(self, cmd: list[str, ...], as_root: bool | None = None) -> tuple[str, str]:
		"""Run command. as_root=False never uses sudo."""
		plain = [f"{arg}" for arg in cmd]
		if not self._use_root(as_root):
			ret = run(plain, capture_output=True, text=True)
			return ret.stdout, ret.stderr
		feed = bool(self._password) and not self._sudo_cached
		if feed:
			ret = run(
				self._root_argv(plain, True),
				input=f"{self._password}\n",
				capture_output=True,
				text=True,
			)
			if ret.returncode == 0:
				self._sudo_cached = True
			return ret.stdout, ret.stderr
		ret = run(self._root_argv(plain, False), capture_output=True, text=True)
		if ret.returncode != 0 and self._password:
			ret = run(
				self._root_argv(plain, True),
				input=f"{self._password}\n",
				capture_output=True,
				text=True,
			)
			if ret.returncode == 0:
				self._sudo_cached = True
		return ret.stdout, ret.stderr

	def _sudo_works(self) -> bool:
		"""Return True if given sudo password is correct"""
		stdout, _ = self.run(["whoami"], as_root=True)
		return stdout.strip() == "root"

	def poweroff(self) -> tuple[str, str]:
		"""Poweroff machine"""
		return self.run(["shutdown", "--poweroff", "now"])

	def cp(self, src: Path | str, dst: Path | str) -> str:
		"""Copy file or directory"""
		options = "-rv" if Path(src).is_dir() else "-v"
		stdout, stderr = self.run(["cp", options, f"{src}", f"{dst}"])
		if stderr:
			raise ChildProcessError(stderr)
		return stdout

	def cp_into(self, src: Path | str, dst: Path | str) -> str:
		"""Copy file or directory"""
		src_path = Path(src)
		if src_path.is_dir():
			options = "-rv"
			src_string = f"{src_path}".rstrip('/') + "/."
		else:
			options = "-v"
			src_string = f"{src_path}"
		stdout, stderr = self.run(["cp", options, src_string, f"{dst}"])
		if stderr:
			raise ChildProcessError(stderr)
		return stdout

	def ln(self, src: Path | str, dst: Path | str) -> str:
		"""Create symlink"""
		stdout, stderr = self.run(["ln", "-sf", f"{src}", f"{dst}"])
		if stderr:
			raise ChildProcessError(stderr)
		return stdout

	def file(self, path: Path | str) -> str | None:
		"""Get filetype of given path"""
		stdout, stderr = self.run(["file", f"{path}"])
		stdout = stdout.strip()
		if stdout.endswith("(No such file or directory)"):
			return	# -> None if path is not found
		try:
			return stdout.split(':', 1)[1].strip()
		except IndexError:
			return "undetected"

	def fdisk_l(self, path: Path | str = None) -> str | None:
		"""Use fdisk -l to read partition table"""
		cmd = ["fdisk", "-l"]
		if path:
			cmd.append(f"{path}")
		stdout, stderr = self.run(cmd)
		if stderr:
			return	# -> None if no partition table found
		return stdout

	def hwclock(self) -> str:
		"""Read hardware clock (hwclock -rv)"""
		stdout, stderr = self.run(["hwclock", "-rv"])
		return stdout + stderr

	def inxi(self, json: bool = False) -> str:
		"""Use inxi to get infos about host hardware"""
		cmd = ["inxi", "-MGmdLluoJnEBRA"]
		if json:
			cmd.extend(["--output", "json", "--output-file", "print"])
		stdout, stderr = self.run(cmd)
		return stdout + stderr

	def chown(self, path: Path | str, as_root: bool | None = None, recursive: bool = False) -> None:
		"""Give path to the user who started FallbackImager (sudo chown after root mkewf)."""
		user = self.login_user()
		cmd = ["chown"]
		if recursive:
			cmd.append("-R")
		cmd.extend([f"{user}:{user}", f"{path}"])
		stdout, stderr = self.run(cmd, as_root=as_root)
		if stderr:
			raise ChildProcessError(stderr)

	def chmod(self, path: Path | str, mode: int | str, as_root: bool | None = None) -> None:
		"""Set permission bits. mode is 0o644 / 0o755 or a chmod string such as 644."""
		mode_s = format(mode, "o") if isinstance(mode, int) else str(mode)
		stdout, stderr = self.run(["chmod", mode_s, f"{path}"], as_root=as_root)
		if stderr:
			raise ChildProcessError(stderr)

	def ls(self, path: Path | str) -> Generator[str, None, None]:
		"""List directory"""
		proc = self.popen(["ls", f"{path}"])
		for line in proc.stdout:
			if line := line.strip():
				yield line
		if proc.wait() != 0:
			raise ChildProcessError(proc.stderr.read())

	def mkdir(self, path: Path | str, parents: bool = False, chown: bool = True) -> Path:
		"""Generate directory with root privileges"""
		cmd = ["mkdir"]
		if parents:
			cmd.append("-p")
		cmd.append(f"{path}")
		stdout, stderr = self.run(cmd)
		if stderr:
			raise ChildProcessError(stderr)
		if chown:
			self.chown(path)
		return Path(path)

	def unmount_if_mounted(self, part: Path | str, lazy: bool = True) -> None:
		"""Drop every mount of part (udisks automounts after mkfs)."""
		part = Path(part)
		for mp in tuple(self.get_mountpoints_of(part)):
			try:
				self.umount(mp, rmdir=False)
			except Exception:
				if not lazy:
					raise
				stdout, stderr = self.run(["umount", "-l", f"{mp}"], as_root=True)
				if stderr:
					raise ChildProcessError(stderr)

	def mount(self, part: Path | str, mnt: Path | str | None = None, ro: bool = False) -> Path:
		"""Create dir to mount and mount given partition"""
		part = Path(part)
		if part in self.get_mounted_partitions():
			if mnt:
				mnt_path = Path(mnt)
				if mnt_path in tuple(self.get_mountpoints_of(part)):
					return mnt_path
				self.unmount_if_mounted(part)
			else:
				raise OSError(f"Unable to mount - '{part}' is already mounted")
		if not mnt:
			parent = self.mkdir(f"/run/media/{getlogin()}", parents=True)
			if label := self.get_label(part):
				name = label
			elif uuid := self.get_uuid(part):
				name = uuid
			else:
				name = self.gen_uniq()
			mnt = parent / name
			try:
				populated = any(self.ls(mnt))
				exists = True
			except ChildProcessError:
				populated = False
				exists = False
			if not exists:
				try:
					mnt = self.mkdir(mnt)
				except:
					try:
						mnt = self.mkdir(f"{parent}/{self.gen_uniq()}")
					except:
						raise OSError("Cannot create mountpoint")
			elif populated:
				try:
					mnt = self.mkdir(f"{parent}/{self.gen_uniq()}")
				except:
					raise OSError("Cannot create mountpoint")
		else:
			mnt = self.mkdir(mnt, parents=True)
		cmd = ["mount", "-o"]
		if self.get_fs(part) in ("ntfs", "exfat", "vfat"):
			cmd.append("ro,umask=0222" if ro else "rw,umask=0000")
		else:
			cmd.append("ro" if ro else "rw")
		cmd.extend([f"{part}", f"{mnt}"])
		stdout, stderr = self.run(cmd)
		if stderr:
			raise ChildProcessError(stderr)
		return mnt

	def umount(self, target: Path | str, rmdir: bool = True, retries: int = 10) -> Path:
		"""Use umount"""
		target = Path(target)
		mnt = target
		if rmdir:
			if target.is_block_device():
				mntpts = tuple(self.get_mountpoints_of(target))
				if not mntpts:
					raise OSError(f"Unable to unmount and remove dir - '{target}' is not mounted")
				if len(mntpts) > 1:
					raise OSError(f"Unable to unmount and remove dirs - '{target}' is mounted multiple times")
				mnt = mntpts[0]
			elif not target.is_dir():
				raise OSError(f"Unable to unmount - '{target}' is not a directory nor a block device")
		for _ in range(retries):
			stdout, stderr = self.run(["umount", f"{target}"])
			if not stderr:
				break
		if stderr:
			raise ChildProcessError(stderr)
		if rmdir:
			stdout, stderr = self.run(["rmdir", f"{mnt}"])
			if stderr:
				raise ChildProcessError(stderr)
		return mnt

	def set_ro(self, dev: Path | str) -> Path:
		"""Set block device to read only"""
		dev = Path(dev)
		parent = self.get_rootdev_of(dev)
		if parent and parent != dev:
			stdout, stderr = self.run(["blockdev", "--setro", f"{parent}"], as_root=True)
			if stderr:
				raise ChildProcessError(stderr)
		stdout, stderr = self.run(["blockdev", "--setro", f"{dev}"], as_root=True)
		if stderr:
			raise ChildProcessError(stderr)
		return dev

	def set_rw(self, dev: Path | str) -> Path:
		"""Set block device to read and write access.

		A partition also sets its parent disk RW first.
		"""
		dev = Path(dev)
		parent = self.get_rootdev_of(dev)
		if parent and parent != dev:
			stdout, stderr = self.run(["blockdev", "--setrw", f"{parent}"], as_root=True)
			if stderr:
				raise ChildProcessError(stderr)
		stdout, stderr = self.run(["blockdev", "--setrw", f"{dev}"], as_root=True)
		if stderr:
			raise ChildProcessError(stderr)
		return dev

	def get_blockdev_size(self, disk: Path | str) -> Size:
		"""Size of a block device in bytes."""
		return Size(Path(disk))

	def losetup(self, path: Path | str) -> Path:
		"""Create loop device and mount it"""
		stdout, stderr = self.run(["losetup", "--find", "--show", f"{path}"])
		if stderr:
			raise ChildProcessError(stderr)
		return Path(stdout.strip())

	def lodetach(self, path: Path | str) -> None:
		"""Detach loop device"""
		stdout, stderr = self.run(["losetup", "--detach", f"{path}"])
		if stderr:
			raise ChildProcessError(stderr)

	def rmrf(self, path: Path | str) -> None:
		"""Remove file or directory (rm -rf)"""
		stdout, stderr = self.run(["rm", "-rf", f"{path}"])
		if stderr:
			raise ChildProcessError(stderr)

class Mount:
	"""Mount and keep while objet exists, set rw to 'force' to mount ro as rw"""

	def __init__(self, dev: Path | str, coreutils: CoreUtils = None, rw: bool | str = True):
		self._cu = coreutils if coreutils else CoreUtils()
		if self._cu.is_mounted(dev):
			if mnt := next(self._cu.get_mountpoints_of(dev)):
				if rw and self._cu.is_ro(mnt):
					raise OSError(f"Device {dev} is mounted read only on {mnt}")
				self.mnt = mnt
				self.dev = Path(dev).resolve()
				self.rootdev = self._cu.get_rootdev_of(self.dev)
				return
			raise OSError(f"Unable to mount {dev}")
		if self._cu.is_partition(dev):
			self.dev = Path(dev).resolve()
		else:
			if partitions := list(self._cu.get_partitions_of(dev)):
				if len(partitions) > 1:
					raise OSError(f"Device {dev} does not have a unique partition")
				self.dev = partitions[0]
			else:
				self.dev = Path(dev).resolve()
		self.rootdev = self._cu.get_rootdev_of(self.dev)
		if not rw:
			self.mnt = self._cu.mount(self.dev, ro=True)
			return
		dev_is_ro = self._cu.is_ro(self.dev)
		rootdev_is_ro = self._cu.is_ro(self.rootdev)
		if dev_is_ro or rootdev_is_ro:
			if rw is True:
				raise OSError(f"Device is read only, use rw='force' to set {self.dev} to rw")
			self._cu.set_rw(self.dev)
		self.mnt = self._cu.mount(self.dev, ro=False)

	def umount(self) -> None:
		"""Unmount"""
		self._cu.umount(self.mnt, rmdir=True)

class LoopDevice:
	"""Loop device"""

	def __init__(self, image: Path | str, coreutils: CoreUtils | None = None):
		self.image = Path(image).resolve()
		self._cu = coreutils if coreutils else CoreUtils()
		self.dev = self._cu.losetup(self.image)
	
	def detach(self) -> None:
		"""Unmount loop device"""
		self._cu.lodetach(self.dev)

class DetectBlockDevs:
	"""Detect plug in of block devices"""

	def __init__(self):
		#self._old_devs = tuple(dev for dev, infos in CoreUtils.lsblk(no_loop=True, no_zram=True).items() if infos["size"] > 0)
		self._old_devs = tuple(CoreUtils.get_blockdevs(no_loop=True, no_zram=True))
		self._new_devs = dict()

	def get_new(self) -> dict[Path, dict]:
		"""Check if new block devices are attached"""
		self._new_devs = {
			dev: infos for dev, infos in CoreUtils.lsblk(no_loop=True, no_zram=True, no_zero_size=True).items()
			if dev not in self._old_devs
		}
		return self._new_devs

	def __repr__(self) -> str:
		string = ""
		for dev, infos in self._new_devs.items():
			string += f"{dev} ("
			string += ", ".join(f"{value}" for value in infos.values() if value )
			string += ")\n"
		return string

class ProcThread(Thread):
	"""Thread to read stderr of a process"""

	def __init__(self, proc: Popen):
		super().__init__()
		self.proc = proc
		self.stderr = ""
		self.returncode = None
	
	def run(self):
		"""Read stderr of process"""
		for stderr in self.proc.stderr:
			self.stderr += stderr.decode('utf-8')
		self.returncode = self.proc.wait()

	def get_stderr(self) -> str:
		"""Get stderr of process"""
		if stderr := self.stderr.strip():
			self.stderr = ""
			return stderr
