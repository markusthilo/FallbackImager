#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Locate FallbackImager C tools (mkewf, chckewf, blckd). Stdlib only."""

from datetime import datetime
from os import access, X_OK
from pathlib import Path
from shutil import which
from zipfile import ZIP_STORED, ZipFile, ZipInfo

_REPO_ROOT = Path(__file__).resolve().parents[2]
_PKG_ROOT = Path(__file__).resolve().parents[1]


def find_tool(name: str) -> str | None:
	"""Return an executable path for name, or None."""
	for root in (_REPO_ROOT, _PKG_ROOT, Path.cwd()):
		for cand in (root / name, root / "bin" / name):
			if cand.is_file() and access(cand, X_OK):
				return str(cand)
	return which(name)


def _first_readable(*cands: Path) -> Path | None:
	for cand in cands:
		if cand.is_file():
			return cand
	return None


def deposit_tool_proof(tool: str, target: Path | str, exe: str | None = None) -> list[str]:
	"""Write tool binary, source and LICENSE into <target>.progs.zip with original names."""
	exe_path = Path(exe) if exe else None
	if exe_path is None or not exe_path.is_file():
		found = find_tool(tool)
		if not found:
			raise FileNotFoundError(f"{tool} not found (next to FallbackImager or in PATH)")
		exe_path = Path(found)
	exe_dir = exe_path.resolve().parent
	src_names = (f"{tool}.c", f"{tool}_win.c")
	src = _first_readable(
		*(exe_dir / n for n in src_names),
		*(exe_dir / "c" / n for n in src_names),
		*(_REPO_ROOT / n for n in src_names),
		*(_REPO_ROOT / "c" / n for n in src_names),
		*(_PKG_ROOT / n for n in src_names),
		*(Path.cwd() / n for n in src_names),
	)
	if src is None:
		raise FileNotFoundError(f"{tool}.c not found next to {exe_path} or in the FallbackImager tree")
	license_path = _first_readable(
		exe_dir / "LICENSE",
		_REPO_ROOT / "LICENSE",
		_PKG_ROOT / "LICENSE",
		Path.cwd() / "LICENSE",
	)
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
