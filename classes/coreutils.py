#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from subprocess import Popen, PIPE, STDOUT, run
from os import getuid, getenv, getpid
from time import time
from hashlib import md5
from base64 import b32encode
from pathlib import Path
from os import access, R_OK
from json import loads
from shlex import join as cmd_join, quote
from getpass import getpass
from threading import Thread

class PipedPopen(Popen):
	'''Popen using PIPE for stdin, stdout and stderr'''

	def __init__(self, cmd, repr=None, start_new_session=False):
		'''Generate string from list'''
		self._repr = repr if repr else join_cmd(cmd)
		super().__init__(cmd, stdin=PIPE, stdout=PIPE, stderr=PIPE, text=True, start_new_session=start_new_session)

	def __repr__(self):
		'''String representation'''
		return self._repr

class CoreUtils:
	'Wrapper for shell core utilities'

	### static methods where no root privileges are required ###

	@staticmethod
	def i_am_root():
		'''Return True if python is run as root'''
		return getuid() == 0

	@staticmethod
	def no_pw_sudo():
		'''Return True if sudo does not need password'''
		ret = run(['sudo', '-n', 'whoami'], capture_output=True, text=True)
		return ret.stderr == ''

	@staticmethod
	def whoami():
		'''Get username'''
		ret = run(['whoami'], capture_output=True, text=True)
		return ret.stdout.rstrip()

	@staticmethod
	def are_readable(paths):
		'''Check if every path is readable'''
		for path in paths:
			if not access(path, R_OK):
				return False
		return True

	@staticmethod
	def get_pid(name):
		'''Find process id to given program name'''
		ret = run(['ps', '-C', name, '-o', 'pid='], capture_output=True, text=True)
		return tuple(int(line.strip()) for line in ret.stdout.split('\n') if line)

	@staticmethod
	def gen_uniq(len=None):
		'''Generate unique string from md5 of time * pid'''
		string = b32encode(md5(str(time()*getpid()).encode()).digest()).decode().rstrip('=')
		return string[:len] if len else string

	@staticmethod
	def get_blockdevs(no_zram=False, no_loop=False):
		'''Use lsblk with JSON output to get block devices'''
		return tuple(
			dev['path'] for dev in loads(run(['lsblk', '--json', '-o', 'PATH'],
				capture_output=True, text=True).stdout)['blockdevices']
				if ( not no_zram or	not dev['path'].startswith('/dev/zram') )
				and ( not no_loop or not dev['path'].startswith('/dev/loop') )
		)

	@staticmethod
	def lsblk(dev=None, no_zram=False, no_loop=False):
		'''Use lsblk'''
		cmd = ['lsblk', '--json', '-o', 'PATH,LABEL,TYPE,SIZE,VENDOR,MODEL,REV,SERIAL,FSTYPE,RO,MOUNTPOINTS']
		if dev:
			cmd.append(dev)
		blkdevs = {	# fill dict with json output from lsblk
			dev['path']: {
				'label': dev['label'] if dev['label'] else None,
				'type': dev['type'],
				'size': dev['size'],
				'vendor': dev['vendor'] if dev['vendor'] else None,
				'model': dev['model'] if dev['model'] else None,
				'rev': dev['rev'] if dev['rev'] else None,
				'serial': dev['serial'] if dev['serial'] else None,
				'fstype': dev['fstype'],
				'ro': dev['ro'] == '1',
				'mountpoints': dev['mountpoints']
			} for dev in loads(run(cmd, capture_output=True, text=True).stdout)['blockdevices']
				if ( not no_zram or	not dev['path'].startswith('/dev/zram') )
				and ( not no_loop or not dev['path'].startswith('/dev/loop') )
		}
		for outer_path in blkdevs:
			blkdevs[outer_path]['parent'] = ''
			for inner_path in blkdevs:
				if outer_path.startswith(inner_path) and outer_path != inner_path:
					blkdevs[outer_path]['parent'] = inner_path
					break
		return blkdevs

	@staticmethod
	def get_rootdevs(no_zram=False, no_loop=False):
		'''Get root devices = block devices without partition'''
		return tuple(
			dev['path'] for dev in loads(run(['lsblk', '--json', '-o', 'PATH,TYPE'],
				capture_output=True, text=True).stdout)['blockdevices']
				if dev['type'] != 'part'
				and ( not no_zram or not dev['path'].startswith('/dev/zram') )
				and ( not no_loop or not dev['path'].startswith('/dev/loop') )
		)

	@staticmethod
	def get_rootdev_of(dev):
		'''Root device of given partition'''
		for rootdev in CoreUtils.get_rootdevs():
			if dev.startswith(rootdev):
				return rootdev

	@staticmethod
	def get_partitions_of(dev):
		'''Use lsblk with JSON output to get partitions of given root device'''
		return tuple(
			dev['path'] for dev in loads(run(['lsblk', '--json', '-o', 'PATH,TYPE', f'{dev}'],
				capture_output=True, text=True).stdout)['blockdevices']
				if dev['type'] == 'part'
		)

	@staticmethod
	def get_mounted():
		'''Get mounted partitions'''
		ret = run(['mount'], capture_output=True, text=True)
		return tuple(line.split(' ', 1)[0] for line in ret.stdout.split('\n') if line.startswith('/dev/'))

	@staticmethod
	def get_occupied():
		'''Get mounted partition and their root devices'''
		mounted = CoreUtils.get_mounted()
		return tuple({CoreUtils.get_rootdev_of(part) for part in mounted} | set(mounted))

	@staticmethod
	def get_unoccupied(no_zram=False, no_loop=False):
		'''Set types part and disk not mounted to ro except /dev/zram*'''
		mounted = CoreUtils.get_mounted()
		return tuple(
			set(CoreUtils.get_blockdevs(no_zram=no_zram, no_loop=no_loop))
			- {CoreUtils.get_rootdev_of(part) for part in mounted}
			- set(mounted)
		)

	@staticmethod
	def get_uuid(dev):
		'''Return UUID of given device = partition'''
		try:
			return loads(run(['lsblk', '--json', '-o', 'UUID', f'{dev}'],
				capture_output=True, text=True).stdout)['blockdevices'][0]['uuid']
		except IndexError:
			return

	@staticmethod
	def get_label(dev):
		'''Return label of given device = partition'''
		try:
			return loads(run(['lsblk', '--json', '-o', 'LABEL', f'{dev}'],
				capture_output=True, text=True).stdout)['blockdevices'][0]['label']
		except IndexError:
			return

	@staticmethod
	def dev_is_type(dev, tp):
		'''Use lsblk with JSON output to check if device is of given type'''
		try:
			return loads(run(['lsblk', '--json', '-o', 'TYPE', f'{dev}'],
				capture_output=True, text=True).stdout)['blockdevices'][0]['type'] == tp
		except IndexError:
			return

	@staticmethod
	def is_disk(dev):
		'''Use lsblk with JSON output to check if device is a disk'''
		return CoreUtils.is_type(dev, 'disk')

	@staticmethod
	def is_partition(dev):
		'''Use lsblk with JSON output to check if device is a partition'''
		return CoreUtils.is_type(dev, 'part')

	@staticmethod
	def is_ro(dev):
		'''Return True id device is read only'''
		try:
			return 1 == loads(run(['lsblk', '--json', '-o', 'RO', f'{dev}'],
				capture_output=True, text=True).stdout)['blockdevices'][0]['ro']
		except IndexError:
			return

	@staticmethod
	def get_system_time():
		'''Give system time in readable form / as string'''
		return strftime('%G-%m-%d %T %Z/%z')

	### root / sudo required ###

	def __init__(self, password=None):
		'''Generate object to use shell commands that need root privileges'''
		if self.i_am_root():
			self._i_am_root = True
			self._sudo = False
			self._no_pw_sudo = False
			self._password = None
		else:
			self._i_am_root = False
			self._sudo = True
			if self.no_pw_sudo():
				self._no_pw_sudo = True
				self._password = None
			else:
				self._no_pw_sudo = False
				self._password = password

	def _gen_cmd(self, cmd):
		'''Build a command to run as subprocess from args'''
		new_cmd = list()
		if self._sudo:
			new_cmd.extend(['sudo', '-n'])
			if not self._no_pw_sudo and self._password:
				new_cmd.extend(['-S', '-k'])
		new_cmd.extend(cmd)
		return new_cmd

	def popen(self, cmd, start_new_session=False):
		'''Launch process'''
		proc = PipedPopen(self._gen_cmd(cmd), repr=join_cmd(cmd), start_new_session=start_new_session)
		if self._password:
			proc.stdin.write(password)
		return proc

	def run(self, cmd):
		'''Run command using sudo if password was given'''
		cmd = self._gen_cmd(cmd)
		if self._password:
			ret = run(cmd, input=self.password, capture_output=True, text=True)
		else:
			ret = run(cmd, capture_output=True, text=True)
		return ret.stdout, ret.stderr

	def sudo_works(self):
		'''Return True if given sudo password is correct'''
		stdout, stderr = self.run(['whoami'])
		return stderr == ''

	def set_password(self, password):
		'''Set sudo password'''
		self._password = password
		return self.sudo_works()

	def read_password(self, message='Give password for sudo'):
		'''Get sudo password on command line'''
		print(message)
		self.set_password(getpass())

	def fdisk_l(self, path=None):
		'''Use fdisk -l to read partition table'''
		cmd = ['fdisk', '-l']
		if path:
			cmd.append(f'{path}')
		stdout, stderr = self.run(cmd)
		if stderr:
			raise ChildProcessError(stderr)
		return stdout

	def chown(self, path):
		'''Set current user as owner of given file or directory'''
		user = self.whoami()
		stdout, stderr = self.run(['chown', f'{user}:{user}', f'{path}'])
		if stderr:
			raise ChildProcessError(stderr)

	def mkdir(self, path, exists_ok=False):
		'''Generate directory with root privileges'''
		cmd = ['mkdir']
		if exists_ok:
			cmd.append('-p')
		cmd.append(f'{path}')
		stdout, stderr = self.run(cmd)
		if stderr:
			raise ChildProcessError(stderr)
		self.chown(path)
		return Path(path)

	def mount(self, part, mnt=None, ro=True):
		'''Create dir to mount and mount given partition'''
		if not mnt:
			parent = self.mkdir(f'/run/media/{self.whoami()}', exists_ok=True)
			if label := self.get_label(part):
				name = label
			elif uuid := self.get_uuid(part):
				name = uuid
			else:
				name = self.gen_uniq()
			mnt = f'{parent}/{name}'
			try:
				mnt = self.mkdir(mnt)
			except:
				try:
					mnt = self.mkdir(f'{parent}/{self.gen_uniq()}')
				except:
					raise OSError('Cannot create mountpoint')
		else:
			mnt = self.mkdir(mnt, exists_ok=True)
		cmd = ['mount', '-o']
		if ro:
			cmd.append('ro')
		else:
			cmd.append('rw,umask=0000')
		cmd.extend([part, mnt])
		stdout, stderr = self.run(cmd)
		if stderr:
			raise ChildProcessError(stderr)
		return mnt

	def umount(self, target, rmdir=False):
		'''Use umount'''
		run(['sync'], check=True)
		if rmdir:
			if LinUtils.is_part(target):
				mountpoint = LinUtils.mountpoint(target)
				print(mountpoint)
			else:
				mountpoint = target
		umount_stdout, umount_stderr = self.run('umount', f'{target}')
		if not rmdir:
			return umount_stdout, umount_stderr
		rmdir_stdout, rmdir_stderr = self.run('rmdir', f'{mountpoint}')
		return umount_stdout + rmdir_stdout, umount_stderr + rmdir_stderr

	def init_blkdev(self, dev, mbr=False, fs=None, name=None):
		'''Create partition table, one big partition, filesystem and mount'''
		table = 'msdos' if mbr else 'gpt'
		if not fs:
			tp = fs = 'ntfs'
		elif fs == 'exfat':
			tp = 'ntfs'
		else:
			tp = fs = fs.lower()
		if not name:
			name = 'Volume'
		stdout, stderr = self._run('parted', '--script', f'{dev}', 'mklabel', table)
		if stderr:
			return stdout, stderr
		stdout, stderr = self._run('parted', '--script', f'{dev}', 'mkpart', 'primary', tp, '0%', '100%')
		if stderr:
			return stdout, stderr
		part = self.get_partitions(dev)[0]
		cmd = ['mkfs', '-t']
		if fs == 'fat32':
			cmd.extend(['vfat', '-n'])
		elif fs == 'exfat':
			cmd.extend(['exfat', '-n'])
		elif fs == 'ntfs':
			cmd.extend(['ntfs', '-f', '-L'])
		else:
			cmd.extend([fs.lower(), '-L'])
		cmd.extend([name, part])
		stdout, stderr = self.run(cmd)
		if stderr and not ' lowercase labels ' in stderr:
			return stdout, stderr
		return part, ''

	def set_ro(self, dev):
		'''Set block device to read only'''
		return self.run('blockdev', '--setro', f'{dev}')

	def set_rw(self, dev):
		'''Set block device to read and write access'''
		return self.run('blockdev', '--setrw', f'{dev}')

	def mount_rw(self, part, target):
		'''Set partition and root device to rw and mount'''
		root_stdout, root_stderr = self.set_rw(self.get_rootdev_of(part))
		part_stdout, part_stderr = self.set_rw(part)
		mount_stdout, mount_stderr = self.mount(part, target)
		return root_stdout + part_stdout + mount_stdout, root_stderr + part_stderr + mount_stderr

	def killall(self, name):
		'''Use killall to terminate process'''
		return self.run('killall', name)

	def poweroff(self):
		'''Poweroff machine'''
		return self.run('shutdown', '--poweroff')

	### future ###

	def get_file_size(self, path):
		'''Return file size in bytes as int'''
		stdout, stderr, cmd_str = self.run(['stat', '-c', '%s', f'{path}'])
		try:
			return int(stdout)
		except:
			return

	def thread(self, cmd, event):
		'''Run command in thread'''
		def _stdout(proc, event):
			for line in proc.stdout:
				event(line.strip())
		proc = self.popen(cmd)
		thread = Thread(target=_stdout, args=(proc, event))
		thread.start()
		return thread, proc