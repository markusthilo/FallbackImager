#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from pathlib import Path
from tomllib import loads
from .ewf import EWFImager

class Settings:
	"""Settings representing user selections"""

	HEAD = "# Settings for FallbackImager\n\n"

	DEFAULT = {
		"theme": "textual-dark",
		"writeblock": False,
		"destination": f"{Path.home()}",
		"examiner_name": EWFImager.DEFAULT_EXAMINER_NAME,
		"notes": EWFImager.DEFAULT_NOTES,
		"segment_size": EWFImager.DEFAULT_SEGMENT_SIZE,
		"verify": True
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
