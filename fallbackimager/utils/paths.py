#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Install and development locations for FallbackImager.

Config files are looked up in this order:
  1. $HOME/.config/fallbackimager
  2. /etc/fallbackimager
  3. the project root (development, no system install)
"""

from os import access, X_OK
from pathlib import Path
from shutil import which

ETC_DIR = Path("/etc/fallbackimager")
SHARE_DIR = Path("/usr/share/fallbackimager")
LIB_DIR = Path("/usr/lib/fallbackimager")
USER_DIR = Path.home() / ".config/fallbackimager"

CONFIG_TOML = "config.toml"
MAKE_FBIMAGE_TOML = "make-fbimage.config.toml"


def package_dir() -> Path:
	"""Directory with __main__.py, utils/, and the bundled config.toml."""
	return Path(__file__).resolve().parents[1]


def repo_root() -> Path | None:
	"""Checkout root when running from the source tree, else None."""
	pkg = package_dir()
	parent = pkg.parent
	if parent.joinpath("fallbackimager").resolve() != pkg.resolve():
		return
	if any(
		p.is_file()
		for p in (
			parent / "make-fbimage.py",
			parent / "make-fbimage.config.toml",
			parent / "make-bin.sh",
			parent / "c" / "mkewf.c",
		)
	):
		return parent
	return


def _under(path: Path, parent: Path) -> bool:
	try:
		path.resolve().relative_to(parent.resolve())
		return True
	except Exception:
		return False


def normalize_config_arg(path: Path | str, name: str) -> Path:
	p = Path(path).expanduser()
	if p.is_dir() or p.suffix.lower() != ".toml":
		return p / name
	return p


def config_candidates(name: str) -> list[Path]:
	"""Lookup order: home, /etc, project root, bundled copy."""
	out: list[Path] = [USER_DIR / name, ETC_DIR / name]
	root = repo_root()
	if root:
		out.append(root / name)
		out.append(root / "fallbackimager" / name)
	pkg = package_dir() / name
	if pkg not in out:
		out.append(pkg)
	return out


def find_config(name: str, explicit: Path | str | None = None) -> Path | None:
	"""First existing config, or the explicit path (which may not exist yet)."""
	if explicit is not None:
		return normalize_config_arg(explicit, name)
	for cand in config_candidates(name):
		if cand.is_file():
			return cand
	return


def config_template(name: str) -> Path | None:
	"""File to copy when creating a new user config."""
	root = repo_root()
	if root:
		for cand in (root / name, root / "fallbackimager" / name):
			if cand.is_file():
				return cand
	for cand in (package_dir() / name, ETC_DIR / name):
		if cand.is_file():
			return cand
	return


def config_save_path(
	name: str,
	loaded: Path | None = None,
	explicit: Path | str | None = None,
) -> Path:
	"""Where to write. -c/--config wins. Do not write /etc as a user.

	Development: write make-fbimage.config.toml back to the project file.
	TUI config.toml is always written to ~/.config so the template stays clean.
	"""
	if explicit is not None:
		return normalize_config_arg(explicit, name)
	if loaded:
		if _under(loaded, USER_DIR):
			return loaded
		root = repo_root()
		if root and name == MAKE_FBIMAGE_TOML and _under(loaded, root) and not _under(loaded, ETC_DIR):
			return loaded
	return USER_DIR / name


def find_data(rel: str) -> Path | None:
	"""LICENSE or C source next to the tools, in the tree, or in /usr/share."""
	rel = str(rel).lstrip("/")
	base = Path(rel).name
	cands: list[Path] = []
	root = repo_root()
	if root:
		cands.extend((root / "c" / base, root / rel, root / base))
	pkg = package_dir()
	cands.extend((pkg / "c" / base, pkg / rel, pkg / base))
	cands.extend((SHARE_DIR / "c" / base, SHARE_DIR / rel, SHARE_DIR / base))
	cands.extend((Path.cwd() / "c" / base, Path.cwd() / rel, Path.cwd() / base))
	seen: set[Path] = set()
	for cand in cands:
		key = cand
		if key in seen:
			continue
		seen.add(key)
		if cand.is_file():
			return cand
	return


def tool_search_dirs() -> list[Path]:
	dirs: list[Path] = []
	root = repo_root()
	if root:
		dirs.extend((root, root / "bin"))
	pkg = package_dir()
	dirs.extend((pkg, pkg / "bin"))
	dirs.extend((
		Path.cwd(),
		Path("/usr/bin"),
		Path("/usr/sbin"),
		Path("/usr/local/bin"),
		Path("/usr/local/sbin"),
		LIB_DIR,
		Path("/opt/fallbackimager"),
		Path("/opt/fallbackimager/bin"),
	))
	out: list[Path] = []
	seen: set[Path] = set()
	for d in dirs:
		key = d
		if key in seen:
			continue
		seen.add(key)
		out.append(d)
	return out


def find_tool(name: str) -> str | None:
	"""Return an executable path for name, or None."""
	for root in tool_search_dirs():
		for cand in (root / name, root / "bin" / name):
			if cand.is_file() and access(cand, X_OK):
				return str(cand)
	return which(name)
