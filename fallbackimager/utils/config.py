#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from pathlib import Path
from tomllib import loads

class Config:
	"""Configuration from file"""

	def __init__(self, file: Path | str | None = None):
		super().__init__()
		self._path = Path(file) if file else Path().home() / ".config/fallbackimager/config.toml"
		self._fallback_path = Path(__file__).parent.parent / "config.toml"
		try:
			text = self._path.read_text()
			self._objectify(text)
			print(f"Loaded configuration from {self._path}")
		except:
			self.fallback()

	class _SubObject(dict):
		"""For object-like access to dictionary"""

		def __getattr__(self, key):
			return self[key]

		def __setattr__(self, key, value):
			self[key] = value

	def _objectify(self, text: str) -> None:
		"""Text to object attributes"""
		for section_key, section in loads(text).items():
			if isinstance(section, dict):
				for key, value in section.items():
					if section_key not in self.__dict__:
						self.__setattr__(section_key, self._SubObject())
					self.__dict__[section_key].__setattr__(key, value)
			else:
				self.__setattr__(section_key, section)

	def fallback(self, echo: object = print) -> Path | None:
		"""Load fallback configuration and write to self._path"""
		text = self._fallback_path.read_text()
		echo(f"Loaded default configuration from {self._path}")
		self._objectify(text)
		try:
			self._path.parent.mkdir(parents=True, exist_ok=True)
			self._path.write_text(text)
			echo(f"Wrote default configuration to {self._path}")
			return self._path
		except:
			echo(f'Warning: unable to write configuration to {self._path}')

class Settings:
	"""Settings representing user selections"""

	HEAD = "# Settings for FallbackImager\n\n"

	DEFAULT = {
		"theme": "nord",
		"writeblock": False,
		}

	def __init__(self, echo: object = print):
		self._echo = echo
		self._path = Path().home() / ".config/fallbackimager/settings.toml"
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
		for key, value in self.__dict__.items():
			if key[0] != "_":
				text += f'{key} = {repr(value).lower()}\n'
		try:
			self._path.write_text(text)
			self._echo(f"Saved settings to {self._path}")
			return self._path
		except:
			self._echo(f"Warning: unable to write settings to {self._path}")
