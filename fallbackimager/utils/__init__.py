#!/usr/bin/env python3
# -*- coding: utf-8 -*-

__author__ = "Markus Thilo"
__license__ = "GPL-3"
__email__ = "markus.thilo@proton.me"
__description__ = "Basic utilities for FallbackImager"

from subprocess import Popen, PIPE, STDOUT, run
from platform import node, system, release, machine
from os import getuid, getlogin, getpid
from time import time
from hashlib import md5
from base64 import b32encode
from pathlib import Path
from os import access, R_OK
from json import loads
from shlex import join as join_cmd
from getpass import getpass
from typing import Generator
from .size import Size

class PipedPopen(Popen):
	"""Popen using PIPE for stdin, stdout and stderr"""

	def __init__(self,
			cmd: list[str, ...],
			repr: str | None = None,
			merge_stderr: bool = False,
			start_new_session: bool = False
		):
		"""Generate string from list"""
		self._repr = repr
		super().__init__(cmd,
			stdin = PIPE,
			stdout = PIPE,
			stderr = STDOUT if merge_stderr else PIPE,
			text = True,
			start_new_session = start_new_session
		)

	def __repr__(self) -> str:
		"""String representation"""
		return self._repr if self._repr else join_cmd(f"{arg}" for arg in self.args)

class CoreUtils:
	"""Wrapper for core utilities"""

	### static methods where no root privileges are required ###

	@staticmethod
	def cls() -> None:
		"""Clear screen"""
		run(["clear"])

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
	def get_pid(name: str) -> Generator[int, ...]:
		"""Find process ids to given program name"""
		ret = run(["ps", "-C", name, "-o", "pid="], capture_output=True, text=True)
		return (int(line.strip()) for line in ret.stdout.split("\n") if line)

	@staticmethod
	def gen_uniq(len: int | None = None) -> str:
		"""Generate unique string from md5 of time * pid"""
		string = b32encode(md5(str(time()*getpid()).encode()).digest()).decode().rstrip("=")
		return string[:len] if len else string

	@staticmethod
	def pathable(arg: str) -> Path:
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
			no_loop: bool = False
		) -> dict[Path, dict]:
		"""Use lsblk"""
		cmd = [
			"lsblk",
			"--json", "-b",
			"-o", "PATH,LABEL,TYPE,SIZE,VENDOR,MODEL,REV,SERIAL,FSTYPE,RO,MOUNTPOINTS"
		]
		if dev:
			cmd.append(f'{dev}')
		blkdevs = {	# fill dict with json output from lsblk
			Path(dev["path"]): {
				"label": dev["label"] if dev["label"] else None,
				"type": dev["type"],
				"size": Size(dev["size"]),
				"vendor": dev["vendor"] if dev["vendor"] else None,
				"model": dev["model"] if dev["model"] else None,
				"rev": dev["rev"] if dev["rev"] else None,
				"serial": dev["serial"] if dev["serial"] else None,
				"fstype": dev["fstype"],
				"ro": dev["ro"] == 1,
				"mountpoints": tuple(Path(mp) for mp in dev["mountpoints"])
			} for dev in loads(run(cmd, capture_output=True, text=True).stdout)["blockdevices"]
				if ( not no_zram or	not dev["path"].startswith("/dev/zram") )
				and ( not no_loop or not dev["type"] == "loop" )
		}
		for outer_path in blkdevs:
			blkdevs[outer_path]["parent"] = ""
			for inner_path in blkdevs:
				if outer_path.is_relative_to(inner_path) and outer_path != inner_path:
					blkdevs[outer_path]["parent"] = inner_path
					break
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
		for rootdev in CoreUtils.get_rootdevs():
			if f'{dev}'.startswith(f'{rootdev}'):
				return rootdev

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
			for part in CoreUtils.get_partitions_of(rootdev):
				yielded = False
				if part in mounted_partitions:
					if yielded:
						yield part
					else:
						yield rootdev
						yield part
						yielded = True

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
	def devtree(no_zram: bool = False, no_loop: bool = False, no_mounted: bool = False) -> Generator[Path, ...]:
		"""Get device tree"""
		exclude = list()
		if no_zram:
			exclude.append("/dev/zram")
		if no_loop:
			exclude.append("/dev/loop")
		if no_mounted:
			exclude.extend(CoreUtils.get_mounted())
		string = ""
		proc = PipedPopen(["lsblk", "-o", "PATH,NAME,SIZE,TYPE", "-T=NAME", "-n"])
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
		"""Return label of given device = partition"""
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
	def get_mountpoints_of(dev: Path | str) -> list[Path, ...]:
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
			if mnt in dev["mountpoints"]:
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
	def get_keymaps() -> list[str, ...]:
		"""Get available keymaps"""
		return run(["localectl", "list-keymaps"], capture_output=True, text=True).stdout.strip().split("\n")

	@staticmethod
	def loadkeys(keymap: str) -> None:
		"""Load keymap"""
		stdout, stderr = run(["loadkeys", f"{keymap}"], capture_output=True, text=True)
		if stderr:
			raise ChildProcessError(stderr)
		return stdout

	### root / sudo required ###

	def __init__(self, password: str | None = None):
		"""Generate object to use shell commands that need root privileges"""
		self._sudo = True
		self._password = None
		if self.i_am_root():
			self._sudo = False
			return
		if self._sudo_works():
			self._password = None
			return
		if not password:
			raise OSError("Password for sudo is required")
		self._password = password
		if self._sudo_works():
			return
		raise OSError("Password for sudo does not work")

	def _gen_cmd(self, cmd: list[str, ...]) -> list[str, ...]:
		"""Build a command to run as subprocess from args"""
		popen_cmd = list()
		if self._sudo:
			popen_cmd.extend(["sudo", "-n"])
			if self._password:
				popen_cmd.extend(["-S", "-k"])
		for arg in cmd:
			popen_cmd.append(f"{arg}")
		return popen_cmd

	def gen_repr(self, cmd: list[str, ...]) -> str:
		"""Generate readable command from args"""
		repr = ['sudo'] if self._sudo else []
		repr.extend(f"{arg}" for arg in cmd)
		return join_cmd(repr)

	def popen(self, cmd: list[str, ...],
			merge_stderr: bool = False,
			start_new_session: bool | False = False
		) -> PipedPopen:
		"""Launch process"""
		proc = PipedPopen(self._gen_cmd(cmd),
			repr = self.gen_repr(cmd),
			merge_stderr = merge_stderr,
			start_new_session = start_new_session
		)
		if self._password:
			proc.stdin.write(self._password)
		return proc

	def run(self, cmd: list[str, ...]) -> tuple[str, str]:
		"""Run command using sudo if password was given"""
		cmd = self._gen_cmd(cmd)
		if self._password:
			ret = run(cmd, input=self._password, capture_output=True, text=True)
		else:
			ret = run(cmd, capture_output=True, text=True)
		return ret.stdout, ret.stderr

	def _sudo_works(self) -> bool:
		"""Return True if given sudo password is correct"""
		stdout, stderr = self.run(["whoami"])
		return not stderr

	def poweroff(self) -> None:
		"""Poweroff machine"""
		ret = self.run("shutdown", "--poweroff")
		return ret.stdout, ret.stderr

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
		"""Use hwclock -rv to set hardware clock"""
		stdout, stderr = self.run(["hwclock", "-rv"])
		return stdout + stderr

	def inxi(self, json: bool = False) -> str:
		"""Use inxi to get infos about host hardware"""
		cmd = ["inxi", "-MGmdLluoJnEBRA"]
		if json:
			cmd.extend(["--output", "json", "--output-file", "print"])
		stdout, stderr = self.run(cmd)
		return stdout + stderr

	def chown(self, path: Path | str) -> None:
		"""Set current user as owner of given file or directory"""
		user = getlogin()
		stdout, stderr = self.run(["chown", f"{user}:{user}", f"{path}"])
		if stderr:
			raise ChildProcessError(stderr)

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

	def mount(self, part: Path | str, mnt: Path | str | None = None, ro: bool = False) -> Path:
		"""Create dir to mount and mount given partition"""
		part = Path(part)
		if part in self.get_mounted_partitions():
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
			if not self.is_empty_dir(mnt):
				try:
					mnt = self.mkdir(mnt)
				except:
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
		if rmdir:
			mnt = Path(target)
			if mnt.is_block_device():
				mntpts = self.get_mountpoints_of(target)
				if not mntpts:
					raise OSError(f"Unable to unmount and remove dir - '{target}' is not mounted")
				if len(mntpts) > 1:
					raise OSError(f"Unable to unmount and remove dirs - '{target}' is mounted multiple times")
				mnt = mntpts[0]
			elif not mnt.is_dir():
				raise OSError(f"Unable to unmount - '{target}' is not a directory nor a block device")
		for _ in range(retries):
			stdout, stderr = self.run(["umount", f"{target}"])
			if not stderr:
				break
		if stderr:
			raise ChildProcessError(stderr)
		if not rmdir:
			return mnt
		stdout, stderr = self.run(["rmdir", f"{mnt}"])
		if stderr:
			raise ChildProcessError(stderr)
		return mnt

	def set_ro(self, dev: Path | str) -> Path:
		"""Set block device to read only"""
		dev = Path(dev)
		parent = self.get_rootdev_of(dev)
		if parent != dev:
			stdout, stderr = self.run(["blockdev", "--setro", f"{parent}"])
			if stderr:
				raise ChildProcessError(stderr)
		stdout, stderr = self.run(["blockdev", "--setro", f"{dev}"])
		if stderr:
			raise ChildProcessError(stderr)
		return dev

	def set_rw(self, dev: Path | str) -> Path:
		"""Set block device to read and write access"""
		dev = Path(dev)
		parent = self.get_rootdev_of(dev)
		if parent != dev:
			stdout, stderr = self.run(["blockdev", "--setrw", f"{parent}"])
			if stderr:
				raise ChildProcessError(stderr)
		stdout, stderr = self.run(["blockdev", "--setrw", f"{dev}"])
		if stderr:
			raise ChildProcessError(stderr)
		return dev

	def get_file_size(self, path: Path | str) -> Size:
		"""Return file size"""
		stdout, stderr = self.run(["stat", "-c", "%s", f"{path}"])
		if stderr:
			raise ChildProcessError(stderr)
		return Size(stdout)

	def get_blockdev_size(self, path: Path | str) -> Size:
		"""Return file size"""
		stdout, stderr = self.run(["blockdev", "--getsize64", f"{path}"])
		if stderr:
			raise ChildProcessError(stderr)
		return Size(stdout.strip())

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

	def __init__(self, dev: Path | str, coreutils: CoreUtils = CoreUtils(), rw: bool | str = True):
		self._cu = coreutils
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

	def __init__(self, image: Path | str, coreutils: CoreUtils = CoreUtils()):
		self.image = Path(image).resolve()
		self._cu = coreutils
		self.dev = self._cu.losetup(self.image)
	
	def detach(self) -> None:
		"""Unmount loop device"""
		self._cu.lodetach(self.dev)

class DetectBlockDevs:
	"""Detect plug in of block devices"""

	def __init__(self):
		self._old_devs = list(CoreUtils.get_blockdevs())

	def get_new(self) -> Generator[Path, ...]:
		"""Get block devices attached after object was generated"""
		devices = list(CoreUtils.get_blockdevs())
		for dev in devices:
			if dev not in self._old_devs:
				yield dev

	def get_missing(self) -> Generator[Path, ...]:
		"""Get block devices detached after object was generated"""
		devices = list(CoreUtils.get_blockdevs())
		for dev in self._old_devs:
			if dev not in devices:
				yield dev

	def get_new_items(self) -> Generator[(Path, dict), ...]:
		"""Get new devices with infos from lsblk"""
		lsblk = CoreUtils.lsblk(no_loop=True, no_zram=True)
		for dev in self.get_new():
			try:
				yield dev, lsblk[dev]
			except:
				pass

	def list_new(self) -> Generator[(str, str), ...]:
		"""Get new devices in printable form"""
		for dev, infos in self.get_new_items():
			yield f"{dev}", ", ".join(f"{value}" for value in infos.values() if value)

	def __repr__(self) -> str:
		"""Nice list as string"""
		if new_devs := dict(self.list_new()):
			max_dev_len = len(max(new_devs, key=len))
			string = ""
			for dev, infos in new_devs.items():
				string += dev + ( " " * (max_dev_len - len(dev)) + f" : {infos}\n" ) if infos else "\n"
			return string
		return ""
