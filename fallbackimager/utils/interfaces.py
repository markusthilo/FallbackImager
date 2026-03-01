#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from pathlib import Path
class BlckD:
	"""Interface for the software writeblocker blckd"""
	
	def __init__(self, core_utils: CoreUtils):
		self._core_utils = core_utils
		for self._path in (
			Path(__file__).parent.parent.joinpath('bin/blckd'),
			Path('/usr/bin/blckd'),
			Path('/usr/local/bin/blckd')
		):
			if self._path.is_file():
				return
		raise FileNotFoundError("blckd not found")

	def start(self) -> Popen:
		"""Start blckd in read-only mode"""
		self._proc = self._core_utils.popen([self._path], start_new_session=True)
		return self._proc
	
	def get_pid(self) -> int:
		"""Execute command and return output"""
		return self._proc.pid
	
	def is_alive(self) -> bool:
		"""Check if process is alive"""
		try:
			return self._proc.poll() is None
		except AttributeError:
			return False

	def stop(self) -> None:
		"""Stop blckd"""
		self._proc.terminate()
