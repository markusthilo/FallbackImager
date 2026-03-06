#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from json import dumps, loads
from pathlib import Path

class Json(dict):
	"""Read and write JSON files"""

	@staticmethod
	def norm(value: str | int | float | bool | list | set | tuple | dict | Path | None
	) -> str | int | float | bool | list | dict | None:
		"""Normalize value for JSON serialization"""
		if type(value).__name__ in ("str", "int", "float", "bool", "NoneType"):
			return value
		if type(value).__name__ in ("list", "set", "tuple"):
			return [Json.norm(v) for v in value]
		if type(value).__name__ == "dict":
			return {Json.norm(k): Json.norm(v) for k, v in value.items()}
		return f"{value}"

	def __init__(self, path: Path):
		self.path = Path(path)
		super().__init__()

	def __repr__(self) -> str:
		"""String representation"""
		return dumps(self.norm(dict(self)), indent=2)

	def write(self) -> None:
		"""Write to JSON file"""
		self.path.write_text(self.__repr__())

	def read(self) -> None:
		"""Read from JSON file"""
		super().clear()
		self.update(loads(self.path.read_text()))
