#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from pathlib import Path
from tomllib import loads

class Config:
	"""Configuration from file"""

	def __init__(self, file: Path | str | None = None):
		super().__init__()
		self.path = Path(file) if file else Path().home() / ".config/fallbackimager/config.toml"
		self._fallback_path = Path(__file__).parent.parent / "config.toml"
		try:
			text = self.path.read_text()
			self._objectify(text)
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

	def fallback(self) -> Path | None:
		"""Load fallback configuration and write to self.path"""
		text = self._fallback_path.read_text()
		self._objectify(text)
		try:
			self.path.parent.mkdir(parents=True, exist_ok=True)
			self.path.write_text(text)
			return self.path
		except:
			return
