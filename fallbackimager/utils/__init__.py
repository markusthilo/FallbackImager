#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from subprocess import Popen, PIPE, STDOUT, run
from os import getuid, getenv, getpid
from time import time, strftime
from hashlib import md5
from base64 import b32encode
from pathlib import Path
from os import access, R_OK
from json import loads
from shlex import join as cmd_join, quote
from getpass import getpass
from threading import Thread

class PipedPopen(Popen):
	"""Popen using PIPE for stdin, stdout and stderr"""

	def __init__(self, cmd, repr=None, start_new_session=False):
		"""Generate string from list"""
		self._repr = repr if repr else join_cmd(cmd)
		super().__init__(cmd,
			stdin = PIPE,
			stdout = PIPE,
			stderr = PIPE,
			text = True,
			start_new_session = start_new_session
		)

	def __repr__(self) -> str:
		"""String representation"""
		return self._repr

class CoreUtils:
	"""Wrapper for core utilities"""

	### static methods where no root privileges are required ###

	@staticmethod
	def i_am_root() -> bool:
		"""Return True if python is run as root"""
		return getuid() == 0

	@staticmethod
	def no_pw_sudo() -> bool:
		"""Return True if sudo does not need password"""
		ret = run(["sudo", "-n", "whoami"], capture_output=True, text=True)
		return ret.stderr == ""

	@staticmethod
	def whoami() -> str:
		"""Get username"""
		ret = run(["whoami"], capture_output=True, text=True)
		return ret.stdout.rstrip()

	@staticmethod
	def are_readable(paths) -> bool:
		"""Check if every path is readable"""
		for path in paths:
			if not access(path, R_OK):
				return False
		return True

	@staticmethod
	def get_pid(name) -> tuple[int, ...]:
		"""Find process ids to given program name"""
		ret = run(["ps", "-C", name, "-o", "pid="], capture_output=True, text=True)
		return tuple(int(line.strip()) for line in ret.stdout.split("\n") if line)

	@staticmethod
	def gen_uniq(len=None) -> str:
		"""Generate unique string from md5 of time * pid"""
		string = b32encode(md5(str(time()*getpid()).encode()).digest()).decode().rstrip("=")
		return string[:len] if len else string

	@staticmethod
	def get_blockdevs(no_zram=False, no_loop=False) -> tuple[str, ...]:
		"""Use lsblk with JSON output to get block devices"""
		return tuple(
			dev["path"] for dev in loads(run(["lsblk", "--json", "-o", "PATH"],
				capture_output=True, text=True).stdout)["blockdevices"]
				if ( not no_zram or	not dev["path"].startswith("/dev/zram") )
				and ( not no_loop or not dev["path"].startswith("/dev/loop") )
		)

	@staticmethod
	def lsblk(dev=None, no_zram=False, no_loop=False) -> dict:
		"""Use lsblk"""
		cmd = ["lsblk", "--json", "-o", "PATH,LABEL,TYPE,SIZE,VENDOR,MODEL,REV,SERIAL,FSTYPE,RO,MOUNTPOINTS"]
		if dev:
			cmd.append(dev)
		blkdevs = {	# fill dict with json output from lsblk
			dev["path"]: {
				"label": dev["label"] if dev["label"] else None,
				"type": dev["type"],
				"size": dev["size"],
				"vendor": dev["vendor"] if dev["vendor"] else None,
				"model": dev["model"] if dev["model"] else None,
				"rev": dev["rev"] if dev["rev"] else None,
				"serial": dev["serial"] if dev["serial"] else None,
				"fstype": dev["fstype"],
				"ro": dev["ro"] == "1",
				"mountpoints": dev["mountpoints"]
			} for dev in loads(run(cmd, capture_output=True, text=True).stdout)["blockdevices"]
				if ( not no_zram or	not dev["path"].startswith("/dev/zram") )
				and ( not no_loop or not dev["path"].startswith("/dev/loop") )
		}
		for outer_path in blkdevs:
			blkdevs[outer_path]["parent"] = ""
			for inner_path in blkdevs:
				if outer_path.startswith(inner_path) and outer_path != inner_path:
					blkdevs[outer_path]["parent"] = inner_path
					break
		return blkdevs

	@staticmethod
	def get_rootdevs(no_zram=False, no_loop=False) -> tuple[str, ...]:
		"""Get root devices = block devices without partition"""
		return tuple(
			dev["path"] for dev in loads(run(["lsblk", "--json", "-o", "PATH,TYPE"],
				capture_output=True, text=True).stdout)["blockdevices"]
				if dev["type"] != "part"
				and ( not no_zram or not dev["path"].startswith("/dev/zram") )
				and ( not no_loop or not dev["path"].startswith("/dev/loop") )
		)

	@staticmethod
	def get_rootdev_of(dev) -> str | None:
		"""Root device of given partition"""
		for rootdev in CoreUtils.get_rootdevs():
			if dev.startswith(rootdev):
				return rootdev

	@staticmethod
	def get_partitions_of(dev) -> tuple[str, ...]:
		"""Use lsblk with JSON output to get partitions of given root device"""
		return tuple(
			dev["path"] for dev in loads(run(["lsblk", "--json", "-o", "PATH,TYPE", f"{dev}"],
				capture_output=True, text=True).stdout)["blockdevices"]
				if dev["type"] == "part"
		)

	@staticmethod
	def get_mounted() -> tuple[str, ...]:
		"""Get mounted partitions"""
		ret = run(["mount"], capture_output=True, text=True)
		return tuple(line.split(" ", 1)[0] for line in ret.stdout.split("\n") if line.startswith("/dev/"))

	@staticmethod
	def get_occupied() -> tuple:
		"""Get mounted partition and their root devices"""
		mounted = CoreUtils.get_mounted()
		return tuple({CoreUtils.get_rootdev_of(part) for part in mounted} | set(mounted))

	@staticmethod
	def get_unoccupied(no_zram=False, no_loop=False) -> tuple:
		"""Set types part and disk not mounted to ro except /dev/zram*"""
		mounted = CoreUtils.get_mounted()
		return tuple(
			set(CoreUtils.get_blockdevs(no_zram=no_zram, no_loop=no_loop))
			- {CoreUtils.get_rootdev_of(part) for part in mounted}
			- set(mounted)
		)

	@staticmethod
	def get_uuid(dev) -> str | None:
		"""Return UUID of given device = partition"""
		try:
			return loads(run(["lsblk", "--json", "-o", "UUID", f"{dev}"],
				capture_output=True, text=True).stdout)["blockdevices"][0]["uuid"]
		except IndexError:
			return

	@staticmethod
	def get_label(dev) -> str | None:
		"""Return label of given device = partition"""
		try:
			return loads(run(["lsblk", "--json", "-o", "LABEL", f"{dev}"],
				capture_output=True, text=True).stdout)["blockdevices"][0]["label"]
		except IndexError:
			return

	@staticmethod
	def dev_is_type(dev, tp) -> bool | None:
		"""Use lsblk with JSON output to check if device is of given type"""
		try:
			return loads(run(["lsblk", "--json", "-o", "TYPE", f"{dev}"],
				capture_output=True, text=True).stdout)["blockdevices"][0]["type"] == tp
		except IndexError:
			return

	@staticmethod
	def is_disk(dev) -> bool | None:
		"""Use lsblk with JSON output to check if device is a disk"""
		return CoreUtils.dev_is_type(dev, "disk")

	@staticmethod
	def is_partition(dev) -> bool | None:
		"""Use lsblk with JSON output to check if device is a partition"""
		return CoreUtils.dev_is_type(dev, "part")

	@staticmethod
	def is_ro(dev) -> bool | None:
		"""Return True id device is read only"""
		try:
			return 1 == loads(run(["lsblk", "--json", "-o", "RO", f"{dev}"],
				capture_output=True, text=True).stdout)["blockdevices"][0]["ro"]
		except IndexError:
			return

	@staticmethod
	def get_system_time() -> str:
		"""Give system time in readable form / as string"""
		return strftime("%G-%m-%d %T %Z/%z")

	### root / sudo required ###

	def __init__(self, password=None):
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

	def _gen_cmd(self, cmd) -> list:
		"""Build a command to run as subprocess from args"""
		new_cmd = list()
		if self._sudo:
			new_cmd.extend(["sudo", "-n"])
			if self._password:
				new_cmd.extend(["-S", "-k"])
		new_cmd.extend(cmd)
		return new_cmd

	def popen(self, cmd, start_new_session=False) -> PipedPopen:
		"""Launch process"""
		proc = PipedPopen(self._gen_cmd(cmd), repr=join_cmd(cmd), start_new_session=start_new_session)
		if self._password:
			proc.stdin.write(self._password)
		return proc

	def run(self, cmd) -> tuple[str, str]:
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
		return stderr == ""

	def file(self, path) -> tuple[str, str]:
		"""Get filetype of given path"""
		return self.run(["file", f"{path}"])

	def fdisk_l(self, path=None) -> tuple[str, str]:
		"""Use fdisk -l to read partition table"""
		cmd = ["fdisk", "-l"]
		if path:
			cmd.append(f"{path}")
		return self.run(cmd)

	def chown(self, path) -> None:
		"""Set current user as owner of given file or directory"""
		user = self.whoami()
		stdout, stderr = self.run(["chown", f"{user}:{user}", f"{path}"])
		if stderr:
			raise ChildProcessError(stderr)

	def mkdir(self, path, exists_ok=False) -> Path:
		"""Generate directory with root privileges"""
		cmd = ["mkdir"]
		if exists_ok:
			cmd.append("-p")
		cmd.append(f"{path}")
		stdout, stderr = self.run(cmd)
		if stderr:
			raise ChildProcessError(stderr)
		self.chown(path)
		return Path(path)

	def mount(self, part, mnt=None, ro=True):
		"""Create dir to mount and mount given partition"""
		if not mnt:
			parent = self.mkdir(f"/run/media/{self.whoami()}", exists_ok=True)
			if label := self.get_label(part):
				name = label
			elif uuid := self.get_uuid(part):
				name = uuid
			else:
				name = self.gen_uniq()
			mnt = f"{parent}/{name}"
			try:
				mnt = self.mkdir(mnt)
			except:
				try:
					mnt = self.mkdir(f"{parent}/{self.gen_uniq()}")
				except:
					raise OSError("Cannot create mountpoint")
		else:
			mnt = self.mkdir(mnt, exists_ok=True)
		cmd = ["mount", "-o"]
		if ro:
			cmd.append("ro")
		else:
			cmd.append("rw,umask=0000")
		cmd.extend([part, mnt])
		stdout, stderr = self.run(cmd)
		if stderr:
			raise ChildProcessError(stderr)
		return mnt

	def umount(self, mnt, rmdir=False):
		"""Use umount"""
		if not isinstance(mnt, Path):
			mnt = Path(mnt)
		stdout, stderr = self.run(["umount", f"{mnt}"])
		if stderr:
			raise OSError(stderr)
		if not rmdir:
			return mnt
		stdout, stderr = self.run(["rmdir", f"{mnt}"])
		if stderr:
			raise OSError(stderr)
		return mnt

	def set_ro(self, dev):
		"""Set block device to read only"""
		stdout, stderr = self.run(["blockdev", "--setro", f"{dev}"])
		if stderr:
			raise OSError(stderr)

	def set_rw(self, dev):
		"""Set block device to read and write access"""
		stdout, stderr = self.run(["blockdev", "--setrw", f"{dev}"])
		if stderr:
			raise OSError(stderr)

	def init_blkdev(self, dev, mbr=False, fs=None, name=None):
		"""Create partition table, one big partition, filesystem and mount"""
		table = "msdos" if mbr else "gpt"
		if not fs:
			tp = fs = "ntfs"
		elif fs == "exfat":
			tp = "ntfs"
		else:
			tp = fs = fs.lower()
		if not name:
			name = "Volume"
		stdout, stderr = self._run("parted", "--script", f"{dev}", "mklabel", table)
		if stderr:
			raise OSError(stderr)
		stdout, stderr = self._run("parted", "--script", f"{dev}", "mkpart", "primary", tp, "0%", "100%")
		if stderr:
			raise OSError(stderr)
		part = self.get_partitions(dev)[0]
		cmd = ["mkfs", "-t"]
		if fs == "fat32":
			cmd.extend(["vfat", "-n"])
		elif fs == "exfat":
			cmd.extend(["exfat", "-n"])
		elif fs == "ntfs":
			cmd.extend(["ntfs", "-f", "-L"])
		else:
			cmd.extend([fs.lower(), "-L"])
		cmd.extend([name, part])
		stdout, stderr = self.run(cmd)
		if stderr and not " lowercase labels " in stderr:
			raise OSError(stderr)
		return part

	### future ###

	def poweroff(self):
		"""Poweroff machine"""
		return self.run("shutdown", "--poweroff")

	def get_file_size(self, path):
		"""Return file size in bytes as int"""
		stdout, stderr, cmd_str = self.run(["stat", "-c", "%s", f"{path}"])
		try:
			return int(stdout)
		except:
			return

	def thread(self, cmd, event):
		"""Run command in thread"""
		def _stdout(proc, event):
			for line in proc.stdout:
				event(line.strip())
		proc = self.popen(cmd)
		thread = Thread(target=_stdout, args=(proc, event))
		thread.start()
		return thread, proc