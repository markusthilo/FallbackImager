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

	def __init__(self):
		self.path = Path.home() / ".config/fallbackimager/settings.toml"
		self.load()

	def load(self) -> None:
		"""Load settings from file"""
		try:
			settings = loads(self.path.read_text())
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
		self.path.write_text(text)
		return self.path

	def __repr__(self) -> str:
		"""String representation"""
		string = ""
		for key in self.DEFAULT:
			string += f"{key}: {self.__dict__[key]}\n"
		return string

class FBUSettings(Settings):
	"""Settings for FALLBACKUP"""

	HEAD = "# Settings for FALLBACKUP\n\n"

	DEFAULT = {
		"examiner_name": "Anonymous",
		"default_notes": "Backuped with ewfacquire / FALLBACKUP (FallbackImager Project)",
		"segment_size": EWFImager.DEFAULT_SEGMENT_SIZE,
		"verify": False
	}

	def __init__(self):
		self.path = Path.home() / "fallbackup_settings.toml"
		self.load()