#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from pathlib import Path
from getpass import getuser
from platform import node, system, release, machine
from tomllib import loads

class Settings:
	"""Settings representing user selections"""

	HEAD = "# Settings for FallbackImager\n\n"

	DEFAULT = {
		"theme": "nord",
		"writeblock": False,
		"destination": f"{Path.home()}",
		"examiner_name": f"{getuser().upper()}",
		"notes": f"Acquired on host {node()} ({system()} {release()} {machine()})",
		"segment_size": "/40*1GiB"
		}

	def __init__(self, echo: object = print):
		self._echo = echo
		self._path = Path.home() / ".config/fallbackimager/settings.toml"
		try:
			settings = loads(self._path.read_text())
			self._echo(f"Loaded settings from {self._path}")
		except:
			settings = dict()
		for key in self.DEFAULT:
			try:
				self.__setattr__(key, settings[key])
			except KeyError:
				self.__setattr__(key, self.DEFAULT[key])

	def save(self) -> Path:
		"""Save settings to file"""
		text = self.HEAD
		for key in self.DEFAULT:
			text += f"{key} = "
			text += f'"{self.__dict__[key]}"' if isinstance(self.__dict__[key], str) else f"{repr(self.__dict__[key]).lower()}"
			text += "\n"
		return
		try:
			self._path.write_text(text)
			self._echo(f"Saved settings to {self._path}")
			return self._path
		except:
			self._echo(f"Warning: unable to write settings to {self._path}")
