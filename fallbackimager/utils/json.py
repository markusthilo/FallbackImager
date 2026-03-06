#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from json import dumps
from pathlib import Path

class Json(dict):
	"""Read and write JSON files"""

	@staticmethod
	def _norm(arg):
		if type(arg).__name__ in ("str", "int", "float", "bool", "None", "list", "dict"):
			return arg, type(arg).__name__
		return f"{arg}", "str"

	@staticmethod
	def _list(old):
		new = list()
		for value in old:
			value_n, value_t = Json._norm(value)
			if value_t == "list":
				new.append(Json._list(value_n))
			if value_t == "dict":
				new.append(Json._dict(value_n))
			else:
				new.append(value_n)
		return new

	@staticmethod
	def _dict(old):
		new = dict()
		for key, value in old.items():
			key_n, key_t = Json._norm(key)
			value_n, value_t = Json._norm(value)
			if value_t == "list":
				new[key_n] = Json._list(value_n)
			if value_t == "dict":
				new[key_n] = Json._dict(value_n)
			else:
				new[key_n] = value_n
		return new

	def __init__(self, path: Path):
		self._path = Path(path)
		super().__init__()

	def __repr__(self):
		"""String representation"""
		return dumps(self._dict(self), indent=2)

	def write(self) -> None:
		"""Write to JSON file"""
		self._path.write_text(self.__repr__())
