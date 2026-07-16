#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from pathlib import Path
from tomllib import loads

class Config:
	"""Configuration from file"""

	def __init__(self, path: Path | str | None = None):
		self.path = Path(path) if path else Path.home() / ".config/fallbackimager/config.toml"
		self._fallback_path = Path(__file__).parent.parent / "config.toml"
		try:
			text = self.path.read_text()
			self._objectify(text)
		except:
			self._load_fallback()

	class _SubObject(dict):
		"""For object-like access to dictionary"""

		def __getattr__(self, key):
			return self.__dict__[key] if key in self.__dict__ else None

	def __getattr__(self, key):
		return self.__dict__[key] if key in self.__dict__ else None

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

	def _load_fallback(self) -> Path | None:
		"""Load fallback configuration and write to self.path"""
		text = Path(__file__).parent.parent.joinpath("config.toml").read_text()
		self._objectify(text)
		self.path.parent.mkdir(parents=True, exist_ok=True)
		self.path.write_text(text)
		return text

class Settings:
	"""Settings representing user selections"""

	def __init__(self, config: Config):
		self.path = Path.home().joinpath(config.settings.path)
		self._default = config.default_settings.__dict__
		self._head = config.settings.head
		self.load()

	def load(self) -> dict:
		"""Load settings from file"""
		try:
			settings = loads(self.path.read_text())
		except:
			return
		self.__dict__.update(settings)
		return settings

	def __getattr__(self, key):
		return self.__dict__[key] if key in self.__dict__ else self._default[key] if key in self._default else None

	def __setattr__(self, key, value):
		self.__dict__[key] = value

	def generate_text(self) -> str:
		"""Generate text for settings file"""
		text = self._head
		for key in self._default.__dict__:
			value = self.__getattr__(key) if key in self.__dict__ else self._default.__getattr__(key)
			if isinstance(value, Path):
				value = f"{value}"
			text += f"{key} = "
			text += f'"{value}"' if isinstance(value, str) else f"{repr(value).lower()}"
			text += "\n"
		return text

	def save(self) -> None:
		"""Save settings to file"""
		self.path.parent.mkdir(parents=True, exist_ok=True)
		self.path.write_text(self.generate_text())

class FallbackupSettings(Settings):
	"""Settings for FALLBACKUP"""

	def __init__(self, config: Config, path: Path | str | None = None):
		self.path = Path(path) if path else Path(config.fallbackup.settings_path.rstrip("/"))
		self._default_settings = config.fallbackup_settings
		self._head = config.fallbackup.settings_head
		self.load()
