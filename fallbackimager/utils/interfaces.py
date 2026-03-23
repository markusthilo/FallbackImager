#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from pathlib import Path

class BlckD:
	"""Interface for the software writeblocker blckd"""
	
	def __init__(self, core_utils: CoreUtils):
		self._core_utils = core_utils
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
			self._proc = self._core_utils.popen([self._path], start_new_session=True)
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
