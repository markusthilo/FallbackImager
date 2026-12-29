#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from pathlib import Path
from tomllib import loads
from .paths import (
	CONFIG_TOML,
	ETC_DIR,
	MAKE_FBIMAGE_TOML,
	USER_DIR,
	config_save_path,
	config_template,
	find_config,
	normalize_config_arg,
	package_dir,
	repo_root,
)

USER_CONFIG = USER_DIR / CONFIG_TOML
BUNDLE_CONFIG = package_dir() / CONFIG_TOML
MAKE_FBIMAGE_USER_CONFIG = USER_DIR / MAKE_FBIMAGE_TOML
MAKE_FBIMAGE_CONFIG = (
	(repo_root() / MAKE_FBIMAGE_TOML) if repo_root() else ETC_DIR / MAKE_FBIMAGE_TOML
)

CONFIG_HEAD = """\
# Settings for FallbackImager
# Looked up in this order:
#   ~/.config/fallbackimager/config.toml
#   /etc/fallbackimager/config.toml
#   the copy in the source tree (development)
# [settings] is written to ~/.config/fallbackimager/config.toml.
#
# [definitions] is not changed by the application.
#
#   target_path
#     Used when Target is an existing directory. That directory name is
#     the case number. This template is created under it (no .E01).
#     Slashes make extra folders.
#     Placeholders:
#       %C        case number
#       %E        evidence number
#       %D or %d  description
#       %e        examiner name
#       %%        a literal %
#     Example: "%E_%D_backup/%E_%D"
#
#   start_writeblocker
#     true   TUI and --mkewf start with blckd on (sudo if you are not root)
#     false  start with blckd off
#     The TUI bottom switch can change this for the session only.
#     Leaving the TUI always stops blckd. --mkewf stops blckd when the
#     job ends. This is not a hardware write-blocker. New disks and
#     partitions are set read-only while it is on. Devices already
#     attached stay as they are.
#
# [settings] is updated when a task starts and when the app closes.
# Case number, evidence number, description, source and target paths
# are not stored. mkewf stores physical for disks and partitions,
# logical only for files.
#
#   examiner_name
#     Examiner stored in the EWF header (-e). Empty string: the TUI
#     uses the login name in uppercase.
#
#   notes
#     Optional notes in the EWF header (-N), for example the write
#     blocker used. Empty string is allowed.
#
#   compression
#     mkewf libdeflate level (-c): integer 0 to 12.
#     0     none: store uncompressed data
#     1     fastest: maximum speed, lowest ratio
#     2-5   fast: steps that scale up compression effort
#     6     default: trade-off of speed and file size
#     7-9   high: zlib's upper range; faster, often denser
#     10-12 ultra / slowest: level 12 is near Zopfli density,
#           but much faster
#
#   jobs
#     Worker threads for mkewf and chckewf (-j).
#     0     auto: half the CPU threads, but at least 3
#     N     that many threads (positive integer)
#     /n    CPU threads divided by n
#
#   sectors_per_chunk
#     Sectors per compressed chunk (-b). Default 64.
#     Allowed: 16, 32, 64, 128, 256, 512, 1024, 2048, 4096, 8192,
#     16384, 32768. 0 omits -b (mkewf then uses 64).
#
#   bytes_per_sector
#     Bytes per sector (-P). Default 512. 0 omits -P (mkewf detects,
#     then 512).
#
#   segment_size
#     E01 segment size (-S).
#     /n     split the image into n segments (default /40)
#     /1     one segment
#     1GiB, 2GiB, 4GiB, or bytes / KiB / MiB / GiB / TiB
#     Size is rounded to a multiple of 1 GiB. Minimum is 1 GiB, or
#     the whole image if it is smaller.
#
#   read_error_retries
#     Read retries after a source error (-r). Default 2. 0 means do
#     not retry.
#
#   media
#     Media type in the EWF header (mkewf -m, FallbackImager
#     --media_type; CLI short -m is --mkewf):
#     fixed, removable, optical, memory
#     The TUI sets optical for CD/DVD and fixed for disks and
#     partitions when you pick a source; you can still change it.
#
"""

DEFAULT_DEFINITIONS = {
	"target_path": "%E_%D_backup/%E_%D",
	"start_writeblocker": True,
}

DEFAULT_SETTINGS = {
	"examiner_name": "",
	"notes": "",
	"compression": 6,
	"jobs": 0,
	"sectors_per_chunk": 64,
	"bytes_per_sector": 512,
	"segment_size": "/40",
	"read_error_retries": 2,
	"media": "fixed",
}


def _as_bool(value, default: bool = False) -> bool:
	if isinstance(value, bool):
		return value
	if value is None:
		return default
	if isinstance(value, (int, float)):
		return value != 0
	s = str(value).strip().lower()
	if s in ("1", "true", "yes", "on"):
		return True
	if s in ("0", "false", "no", "off", ""):
		return False
	return default


def _toml_value(value) -> str:
	if isinstance(value, bool):
		return "true" if value else "false"
	if isinstance(value, (list, tuple)):
		return "[" + ", ".join(_toml_value(v) for v in value) + "]"
	if isinstance(value, int) and not isinstance(value, bool):
		return str(value)
	if isinstance(value, float):
		return repr(value)
	text = "" if value is None else str(value)
	return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _toml_list_lines(value, indent: str = "\t") -> list[str]:
	"""TOML array with one item per line."""
	inner = indent + "\t"
	lines = ["["]
	for item in value:
		lines.append(f"{inner}{_toml_value(item)},")
	lines.append(f"{indent}]")
	return lines


def _as_dict(obj) -> dict:
	if obj is None:
		return {}
	if isinstance(obj, dict):
		return {k: v for k, v in obj.items() if not str(k).startswith("_")}
	return {k: v for k, v in getattr(obj, "__dict__", {}).items() if not str(k).startswith("_")}


def format_target_path(tmpl: str, case: str, evidence: str, description: str, examiner: str = "") -> Path:
	"""Expand [definitions] target_path. Slashes stay as directories."""
	def san(s: str) -> str:
		out = s or ""
		for char in " <>:'\"\\|!?=$*%()[]{}":
			out = out.replace(char, "_")
		return "".join(ch if ord(ch) >= 32 else "_" for ch in out)

	fmt = tmpl or "%E_%D"
	out = []
	i = 0
	while i < len(fmt):
		if fmt[i] == "%" and i + 1 < len(fmt):
			code = fmt[i + 1]
			if code == "%":
				out.append("%")
			elif code == "C":
				out.append(san(case))
			elif code == "E":
				out.append(san(evidence))
			elif code in ("D", "d"):
				out.append(san(description))
			elif code == "e":
				out.append(san(examiner))
			else:
				out.append(fmt[i])
				i += 1
				continue
			i += 2
			continue
		out.append("/" if fmt[i] == "\\" else fmt[i])
		i += 1
	rel = "".join(out).strip("/")
	parts = [p for p in rel.split("/") if p and p != "."]
	return Path(*parts) if parts else Path("%E_%D")


def _is_ewf_suffix(path: Path) -> bool:
	suf = path.suffix
	return (
		len(suf) == 4
		and suf[1] in "Ee"
		and suf[2].isalnum()
		and suf[3].isalnum()
	)


def case_from_target_dir(dest: Path | str | None) -> str:
	"""Case number from the target directory name when -C is omitted.

	Existing directory or block device: that name.
	Existing file or *.E01 path: the parent directory name.
	A path that does not exist yet: the last component (the case folder).
	"""
	p = Path(dest).expanduser() if dest else Path.cwd()
	try:
		p = p.resolve()
	except OSError:
		pass
	try:
		if p.exists() and p.is_file():
			p = p.parent
		elif not p.exists() and _is_ewf_suffix(p):
			p = p.parent
	except OSError:
		if p.parent and p.parent != p:
			p = p.parent
	name = p.name
	if name in (".", ".."):
		name = ""
	return name or ""


class Config:
	"""config.toml: [definitions] (fixed) and [settings] (last-run), like winfi."""

	class _SubObject:
		def __getattr__(self, key):
			return self.__dict__[key] if key in self.__dict__ else None

	def __init__(self, path: Path | str | None = None):
		explicit = path is not None
		found = find_config(CONFIG_TOML, path if explicit else None)
		self.path = config_save_path(
			CONFIG_TOML,
			loaded=found if found and found.is_file() else None,
			explicit=path if explicit else None,
		)
		self._fallback_path = (
			found if found and found.is_file() else config_template(CONFIG_TOML) or BUNDLE_CONFIG
		)
		self.definitions = self._SubObject()
		self.settings = self._SubObject()
		self.default_settings = self.settings
		self.ewf = self._SubObject()
		read_from = found if found and found.is_file() else None
		if read_from is None:
			self._install()
			read_from = self.path if self.path.is_file() else None
		try:
			self._objectify((read_from or self.path).read_text())
		except Exception:
			self._load_fallback()
		self._apply_defaults()
		self._refresh_ewf()

	@staticmethod
	def _resolve_path(path: Path | str | None) -> Path:
		if path is None:
			found = find_config(CONFIG_TOML)
			if found and found.is_file():
				return found
			return USER_CONFIG
		return normalize_config_arg(path, CONFIG_TOML)

	def __getattr__(self, key):
		return self.__dict__[key] if key in self.__dict__ else None

	def _objectify(self, text: str) -> None:
		data = loads(text)
		for section_key, section in data.items():
			if section_key in ("defnitions",):
				section_key = "definitions"
			if isinstance(section, dict):
				obj = self._SubObject()
				for key, value in section.items():
					setattr(obj, key, value)
				setattr(self, section_key, obj)
			else:
				setattr(self, section_key, section)
		if getattr(self, "default_settings", None) is None:
			self.default_settings = self.settings

	def _apply_defaults(self) -> None:
		if not getattr(self, "definitions", None):
			self.definitions = self._SubObject()
		if not getattr(self, "settings", None):
			self.settings = self._SubObject()
		defs = self.definitions
		if not getattr(defs, "target_path", None) and getattr(defs, "filename", None):
			defs.target_path = defs.filename
		for key, value in DEFAULT_DEFINITIONS.items():
			if getattr(defs, key, None) in (None, ""):
				setattr(defs, key, value)
		defs.start_writeblocker = _as_bool(
			getattr(defs, "start_writeblocker", None),
			DEFAULT_DEFINITIONS["start_writeblocker"],
		)
		sets = self.settings
		src = dict(DEFAULT_SETTINGS)
		src.update(_as_dict(getattr(self, "default_settings", None)))
		src.update(_as_dict(sets))
		for key, value in DEFAULT_SETTINGS.items():
			if getattr(sets, key, None) is None:
				setattr(sets, key, src.get(key, value))
		self.default_settings = sets

	def _refresh_ewf(self) -> None:
		ewf = self.ewf if getattr(self, "ewf", None) else self._SubObject()
		sets = self.settings
		defs = self.definitions
		if not getattr(ewf, "acquire_executable", None):
			ewf.acquire_executable = "mkewf"
		if not getattr(ewf, "verify_executable", None):
			ewf.verify_executable = "chckewf"
		ewf.sectors_per_chunk = getattr(sets, "sectors_per_chunk", 64) or 0
		ewf.bytes_per_sector = getattr(sets, "bytes_per_sector", 512) or 0
		ewf.read_error_retries = getattr(sets, "read_error_retries", 2) or 0
		tp = getattr(defs, "target_path", None) or "%E_%D"
		parts = str(tp).replace("\\", "/").split("/")
		parts = [p for p in parts if p]
		ewf.filename = parts[-1] if parts else "%E_%D"
		ewf.directory = "/".join(parts[:-1])
		if not getattr(ewf, "log_file", None):
			ewf.log_file = "%E_%D_log.txt"
		if not getattr(ewf, "json_file", None):
			ewf.json_file = "%E_%D_info.json"
		self.ewf = ewf

	def _install(self) -> None:
		self.path.parent.mkdir(parents=True, exist_ok=True)
		src = self._fallback_path
		if src.is_file():
			self.path.write_text(src.read_text())
			return
		self.path.write_text(self._default_text())

	def _load_fallback(self) -> None:
		src = self._fallback_path
		text = src.read_text() if src.is_file() else self._default_text()
		self._objectify(text)
		self.path.parent.mkdir(parents=True, exist_ok=True)
		if not self.path.is_file():
			self.path.write_text(text)

	def _default_text(self) -> str:
		return CONFIG_HEAD + (
			"[definitions]\n"
			'target_path = "%E_%D_backup/%E_%D"\n'
			"start_writeblocker = true\n"
			"\n"
			"[settings]\n"
			'examiner_name = ""\n'
			'notes = ""\n'
			"compression = 6\n"
			"jobs = 0\n"
			"sectors_per_chunk = 64\n"
			"bytes_per_sector = 512\n"
			'segment_size = "/40"\n'
			"read_error_retries = 2\n"
			'media = "fixed"\n'
		)

	def target_path_template(self) -> str:
		defs = getattr(self, "definitions", None)
		return (
			getattr(defs, "target_path", None)
			or getattr(defs, "filename", None)
			or "%E_%D_backup/%E_%D"
		)

	def start_writeblocker(self) -> bool:
		defs = getattr(self, "definitions", None)
		return _as_bool(
			getattr(defs, "start_writeblocker", None),
			DEFAULT_DEFINITIONS["start_writeblocker"],
		)


class Settings:
	"""Last-run [settings] in the user config.toml. Does not rewrite [definitions]."""

	def __init__(self, config: Config):
		self._config = config
		self.path = Path(config.path)
		self._definitions = dict(DEFAULT_DEFINITIONS)
		self._definitions.update(_as_dict(getattr(config, "definitions", None)))
		if not self._definitions.get("target_path") and self._definitions.get("filename"):
			self._definitions["target_path"] = self._definitions["filename"]
		self._definitions["start_writeblocker"] = _as_bool(
			self._definitions.get("start_writeblocker"),
			DEFAULT_DEFINITIONS["start_writeblocker"],
		)
		src = dict(DEFAULT_SETTINGS)
		src.update(_as_dict(getattr(config, "default_settings", None)))
		src.update(_as_dict(getattr(config, "settings", None)))
		for key, value in DEFAULT_SETTINGS.items():
			setattr(self, key, src.get(key, value))

	def __getattr__(self, key):
		return self.__dict__[key] if key in self.__dict__ else None

	def __setattr__(self, key, value):
		self.__dict__[key] = value

	def generate_text(self) -> str:
		lines = [CONFIG_HEAD.rstrip(), "", "[definitions]"]
		defs = self._definitions or dict(DEFAULT_DEFINITIONS)
		if "target_path" not in defs and "filename" in defs:
			defs = dict(defs)
			defs["target_path"] = defs["filename"]
		order = ["min_window", "target_path", "start_writeblocker"]
		keys = [k for k in order if k in defs] + [k for k in defs if k not in order]
		for key in keys:
			if key == "filename":
				continue
			lines.append(f"{key} = {_toml_value(defs[key])}")
		lines += ["", "[settings]"]
		for key in DEFAULT_SETTINGS:
			value = getattr(self, key, DEFAULT_SETTINGS[key])
			if key == "jobs":
				s = str(value).strip().lower() if value is not None else "0"
				value = 0 if s in ("", "auto", "0") else value
				try:
					value = int(value)
				except (TypeError, ValueError):
					pass
			elif key in ("compression", "sectors_per_chunk", "bytes_per_sector", "read_error_retries"):
				try:
					value = int(str(value).strip().split(None, 1)[0])
				except (TypeError, ValueError, IndexError):
					value = DEFAULT_SETTINGS[key]
			lines.append(f"{key} = {_toml_value(value)}")
		for extra in ("fallbackup", "fallbackup_settings"):
			obj = getattr(self._config, extra, None)
			data = _as_dict(obj)
			if not data:
				continue
			lines += ["", f"[{extra}]"]
			for key, value in data.items():
				lines.append(f"{key} = {_toml_value(value)}")
		lines.append("")
		return "\n".join(lines)

	def save(self) -> None:
		self.path.parent.mkdir(parents=True, exist_ok=True)
		self.path.write_text(self.generate_text())
		sets = getattr(self._config, "settings", None) or self._config._SubObject()
		for key in DEFAULT_SETTINGS:
			setattr(sets, key, getattr(self, key, DEFAULT_SETTINGS[key]))
		self._config.settings = sets
		self._config.default_settings = sets
		self._config._refresh_ewf()


class FallbackupSettings(Settings):
	"""Settings for FALLBACKUP"""

	def __init__(self, config: Config, path: Path | str | None = None):
		self._config = config
		fb = getattr(config, "fallbackup", None)
		fbs = getattr(config, "fallbackup_settings", None)
		raw = getattr(fb, "settings_path", None) if fb else None
		self.path = Path(path) if path else Path(str(raw or "/etc/fallbackimager/settings.toml").rstrip("/"))
		self._definitions = {}
		self._default = _as_dict(fbs)
		self._head = getattr(fb, "settings_head", None) or "# Settings for FALLBACKUP\n\n"
		for key, value in self._default.items():
			setattr(self, key, value)
		try:
			settings = loads(self.path.read_text())
		except Exception:
			return
		self.__dict__.update(settings)

	def generate_text(self) -> str:
		text = self._head
		for key in self._default.keys():
			value = getattr(self, key, self._default.get(key))
			if isinstance(value, Path):
				value = f"{value}"
			elif type(value).__name__ == "Size":
				value = value.string(precision=0)
			text += f"{key} = "
			text += f'"{value}"' if isinstance(value, str) else f"{repr(value).lower()}"
			text += "\n"
		return text

	def save(self) -> None:
		self.path.parent.mkdir(parents=True, exist_ok=True)
		self.path.write_text(self.generate_text())


MAKE_FBIMAGE_HEAD = """\
# Defaults for make-fbimage
# CLI flags override these values and are written back to this file.
# The target (image file or whole disk, not a partition) is a positional
# argument and is not stored. A data partition is offered only for a disk.
# Looked up in this order:
#   ~/.config/fallbackimager/make-fbimage.config.toml
#   /etc/fallbackimager/make-fbimage.config.toml
#   make-fbimage.config.toml in the project directory (development)
#
# [defaults] Debian tree, GPT layout, debootstrap cache
# [mkewf]    acquire defaults stored on the boot image
# [chckewf]  verify after mkewf (fallbackup.py)
"""
MAKE_FBIMAGE_DEFAULTS = {
	"root_name": "FALLBACKIMAGER",
	"efi_size": "1GiB",
	"root_size": "1GiB",
	"bu_name": "DATA",
	"bu_fs": "ntfs",
	"url": "http://deb.debian.org/debian",
	"release": "stable",
	"arch": "amd64",
	"local_debootstrap": "/var/cache/debootstrap",
	"keymap": "us",
	"suggested_keymaps": ["us", "uk", "de-latin1", "fr", "es", "it", "ru", "dk"],
	"suggested_block_sizes": [
		"0 - one file",
		"/40 - source size / 40",
		"/20 - source size / 20",
		"/10 - source size / 10",
		"1GiB",
		"2GiB",
		"4GiB",
		"8GiB",
		"16GiB",
		"32GiB",
		"64GiB",
		"128GiB",
		"256GiB",
		"512GiB",
	],
	"info_text": "%C/%E.info.txt",
	"info_json": "%C/%E.info.json",
	"settings_path": "/etc/fallbackimager/settings.toml",
	"debootstrap_include": [
		"linux-image-amd64", "initramfs-tools", "systemd-sysv", "coreutils",
		"bash", "util-linux", "util-linux-extra", "fdisk", "kmod", "kbd", "console-data",
		"python3", "e2fsprogs", "ntfs-3g", "exfatprogs",
		"dosfstools", "locales", "ca-certificates",
		"file", "procps", "udev",
	],
}
MAKE_FBIMAGE_MKEWF_DEFAULTS = {
	"examiner_name": "",
	"notes": "Backup created with FallbackImager",
	"segment_size": "/40",
	"compression": "6",
	"block_size": "512",
	"jobs": "0",
	"target_path": "%E_%D_backup/%E_%D",
}
MAKE_FBIMAGE_CHCKEWF_DEFAULTS = {
	"run": True,
	"jobs": 0,
}


class MakeFbimageConfig:
	"""make-fbimage.config.toml: [defaults], [mkewf], [chckewf]."""

	@staticmethod
	def resolve_path(explicit: Path | str | None = None) -> Path:
		"""Home, then /etc, then the project file. -c wins."""
		if explicit:
			return normalize_config_arg(explicit, MAKE_FBIMAGE_TOML)
		found = find_config(MAKE_FBIMAGE_TOML)
		if found and found.is_file():
			return found
		root = repo_root()
		if root:
			return root / MAKE_FBIMAGE_TOML
		return USER_DIR / MAKE_FBIMAGE_TOML

	@classmethod
	def load(cls, path: Path | str | None = None) -> "MakeFbimageConfig":
		path = Path(path) if path else cls.resolve_path()
		obj = cls.__new__(cls)
		obj.path = path
		obj.defaults = dict(MAKE_FBIMAGE_DEFAULTS)
		obj.mkewf = dict(MAKE_FBIMAGE_MKEWF_DEFAULTS)
		obj.chckewf = dict(MAKE_FBIMAGE_CHCKEWF_DEFAULTS)
		if path.is_file():
			data = loads(path.read_text())
			obj.defaults.update(data.get("defaults") or data.get("install") or {})
			for drop in ("target", "image", "image_size", "bu_size"):
				obj.defaults.pop(drop, None)
			obj.mkewf.update(data.get("mkewf") or {})
			obj.chckewf.update(data.get("chckewf") or {})
		include = list(obj.defaults.get("debootstrap_include") or [])
		for pkg in MAKE_FBIMAGE_DEFAULTS["debootstrap_include"]:
			if pkg not in include:
				include.append(pkg)
		obj.defaults["debootstrap_include"] = include
		obj.install = obj.defaults
		return obj

	def __init__(self, path: Path | str | None = None):
		loaded = type(self).load(self.resolve_path(path) if path else None)
		self.path = loaded.path
		self.defaults = loaded.defaults
		self.install = self.defaults
		self.mkewf = loaded.mkewf
		self.chckewf = loaded.chckewf

	def inst(self, key: str, default=None):
		value = self.defaults.get(key, default)
		return default if value in (None, "") else value

	def mk(self, key: str, default=None):
		value = self.mkewf.get(key, default)
		return default if value in (None, "") else value

	def ck(self, key: str, default=None):
		value = self.chckewf.get(key, default)
		return default if value in (None, "") else value

	def image_bundle_toml(self, keymap: str, examiner: str) -> str:
		"""config.toml copied onto the boot image for fallbackup.py."""
		verify = self.ck("run", True)
		if isinstance(verify, str):
			verify = verify.strip().lower() in ("1", "true", "yes", "on")
		jobs = self.mk("jobs", 0)
		try:
			jobs = int(jobs)
		except (TypeError, ValueError):
			jobs = 0
		compression = self.mk("compression", 6)
		try:
			compression = int(compression)
		except (TypeError, ValueError):
			compression = 6
		block_size = self.mk("block_size", 512)
		try:
			block_size = int(str(block_size).strip())
		except (TypeError, ValueError):
			block_size = 512
		lines = [
			"# Settings for FallbackImager boot media",
			"",
			"[definitions]",
			"target_path = " + _toml_value(self.mk("target_path", "%E_%D_backup/%E_%D")),
			"start_writeblocker = false",
			"",
			"[settings]",
			"examiner_name = " + _toml_value(examiner),
			"notes = " + _toml_value(self.mk("notes", "")),
			"compression = " + _toml_value(compression),
			"jobs = " + _toml_value(jobs),
			"sectors_per_chunk = 64",
			"bytes_per_sector = " + _toml_value(block_size),
			"segment_size = " + _toml_value(self.mk("segment_size", "/40")),
			"read_error_retries = 2",
			'media = "fixed"',
			"",
			"[fallbackup]",
			"suggested_keymaps = " + _toml_value(
				self.inst("suggested_keymaps", ["us", "uk", "de-latin1", "fr", "es", "it", "ru", "dk"])
			),
		]
		block_sizes = self.inst(
			"suggested_block_sizes",
			MAKE_FBIMAGE_DEFAULTS["suggested_block_sizes"],
		)
		arr = _toml_list_lines(block_sizes, indent="")
		lines.append("suggested_block_sizes = " + arr[0])
		lines.extend(arr[1:])
		lines += [
			"info_text = " + _toml_value(self.inst("info_text", "%C/%E.info.txt")),
			"info_json = " + _toml_value(self.inst("info_json", "%C/%E.info.json")),
			'settings_path = "/etc/fallbackimager/settings.toml"',
			'settings_head = "# Settings for FallbackImager boot media\\n\\n"',
			"",
			"[fallbackup_settings]",
			"keymap = " + _toml_value(keymap),
			"examiner_name = " + _toml_value(examiner),
			"notes = " + _toml_value(self.mk("notes", "")),
			"segment_size = " + _toml_value(self.mk("segment_size", "/40")),
			"verify = " + _toml_value(bool(verify)),
			"",
		]
		return "\n".join(lines)

	def boot_settings_toml(self, keymap: str, examiner: str) -> str:
		verify = self.ck("run", True)
		if isinstance(verify, str):
			verify = verify.strip().lower() in ("1", "true", "yes", "on")
		return "".join((
			"# Settings for FallbackImager boot media\n\n",
			"keymap = " + _toml_value(keymap) + "\n",
			"examiner_name = " + _toml_value(examiner) + "\n",
			"notes = " + _toml_value(self.mk("notes", "")) + "\n",
			"segment_size = " + _toml_value(self.mk("segment_size", "/40")) + "\n",
			"verify = " + _toml_value(bool(verify)) + "\n",
		))

	@staticmethod
	def _store_value(value):
		if isinstance(value, Path):
			return str(value)
		if type(value).__name__ == "Size":
			return value.string(precision=0)
		return value

	def apply_cli(self, args) -> None:
		"""Merge flags actually passed to make-fbimage.py into this config."""
		install_map = {
			"buname": "bu_name",
			"fs": "bu_fs",
			"local": "local_debootstrap",
			"keymap": "keymap",
			"name": "root_name",
			"rootsize": "root_size",
			"release": "release",
			"url": "url",
			"efisize": "efi_size",
		}
		for arg_name, key in install_map.items():
			value = getattr(args, arg_name, None)
			if value is not None:
				self.defaults[key] = self._store_value(value)
		if getattr(args, "examiner", None) is not None:
			self.mkewf["examiner_name"] = args.examiner

	def generate_text(self) -> str:
		lines = [MAKE_FBIMAGE_HEAD.rstrip(), "", "[defaults]", ""]
		keys = list(MAKE_FBIMAGE_DEFAULTS) + [
			k for k in self.defaults if k not in MAKE_FBIMAGE_DEFAULTS
		]
		for key in keys:
			if key not in self.defaults or key in ("target", "image", "image_size", "bu_size"):
				continue
			if key == "debootstrap_include":
				lines.append("	# minbase extras for fallbackup.py. Signed shim/grub are")
				lines.append("	# fetched during --download, not listed here.")
			value = self.defaults[key]
			if key in ("debootstrap_include", "suggested_block_sizes") and isinstance(value, (list, tuple)):
				arr = _toml_list_lines(value, indent="\t")
				lines.append(f"	{key} = {arr[0]}")
				lines.extend(arr[1:])
			else:
				lines.append(f"	{key} = {_toml_value(value)}")
		lines += ["", "[mkewf]", ""]
		for key in list(MAKE_FBIMAGE_MKEWF_DEFAULTS) + [
			k for k in self.mkewf if k not in MAKE_FBIMAGE_MKEWF_DEFAULTS
		]:
			if key in self.mkewf:
				lines.append(f"	{key} = {_toml_value(self.mkewf[key])}")
		lines += ["", "[chckewf]", ""]
		for key in list(MAKE_FBIMAGE_CHCKEWF_DEFAULTS) + [
			k for k in self.chckewf if k not in MAKE_FBIMAGE_CHCKEWF_DEFAULTS
		]:
			if key in self.chckewf:
				lines.append(f"	{key} = {_toml_value(self.chckewf[key])}")
		lines.append("")
		return "\n".join(lines)

	def save(self) -> Path:
		self.path = config_save_path(MAKE_FBIMAGE_TOML, loaded=self.path)
		self.path.parent.mkdir(parents=True, exist_ok=True)
		self.path.write_text(self.generate_text())
		return self.path

