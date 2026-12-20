#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from json import dumps, loads
from pathlib import Path

class Json(dict):
	"""Write JSON files"""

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

	def write(self, preserve_existing: bool = False) -> None:
		"""Write to JSON file, keeping keys already on disk."""
		payload = dict(self)
		if self.path.is_file():
			try:
				existing = loads(self.path.read_text())
			except (OSError, ValueError):
				existing = None
			if isinstance(existing, dict):
				merged = dict(existing)
				for key, value in payload.items():
					if preserve_existing:
						if key not in merged:
							merged[key] = value
						elif (
							key == "verification"
							and isinstance(merged.get("verification"), dict)
							and not isinstance(value, dict)
							and "verification_status" not in merged
						):
							merged["verification_status"] = value
					elif (
						key == "verification"
						and isinstance(merged.get("verification"), dict)
						and not isinstance(value, dict)
					):
						merged["verification_status"] = value
					else:
						merged[key] = value
				payload = merged
		self.path.write_text(dumps(self.norm(payload), indent=2))
