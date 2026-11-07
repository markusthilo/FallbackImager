#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Locate FallbackImager C tools (mkewf, chckewf, blckd). Stdlib only."""

from datetime import datetime
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile, ZipInfo
from .paths import find_data, find_tool

__all__ = ["find_tool", "deposit_tool_proof"]


def deposit_tool_proof(tool: str, target: Path | str, exe: str | None = None) -> list[str]:
	"""Write tool binary, source and LICENSE into <target>.progs.zip with original names."""
	exe_path = Path(exe) if exe else None
	if exe_path is None or not exe_path.is_file():
		found = find_tool(tool)
		if not found:
			raise FileNotFoundError(f"{tool} not found (next to FallbackImager or in PATH)")
		exe_path = Path(found)
	exe_dir = exe_path.resolve().parent
	src = None
	for name in (f"{tool}.c", f"{tool}_win.c"):
		src = find_data(name)
		if src is None:
			cand = exe_dir / name
			if cand.is_file():
				src = cand
		if src is not None:
			break
	if src is None:
		raise FileNotFoundError(f"{tool}.c not found in c/, next to {exe_path}, or in the FallbackImager tree")
	license_path = find_data("LICENSE")
	if license_path is None:
		cand = exe_dir / "LICENSE"
		if cand.is_file():
			license_path = cand
	if license_path is None:
		raise FileNotFoundError(f"LICENSE not found next to {exe_path} or in the FallbackImager tree")
	base = Path(target)
	zip_path = Path(f"{base}.progs.zip")
	members: dict[str, bytes] = {}
	if zip_path.is_file():
		with ZipFile(zip_path, "r") as zf:
			for info in zf.infolist():
				members[info.filename] = zf.read(info)
	members[exe_path.name] = exe_path.read_bytes()
	members[src.name] = src.read_bytes()
	members["LICENSE"] = license_path.read_bytes()
	zip_path.parent.mkdir(parents=True, exist_ok=True)
	tmp = zip_path.with_name(zip_path.name + ".tmp")
	now = datetime.now()
	stamp = (now.year, now.month, now.day, now.hour, now.minute, now.second)
	with ZipFile(tmp, "w", compression=ZIP_STORED) as zf:
		for name, data in members.items():
			info = ZipInfo(filename=name, date_time=stamp)
			zf.writestr(info, data)
	tmp.replace(zip_path)
	return [str(zip_path)]
