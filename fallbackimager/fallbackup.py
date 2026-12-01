#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""On-boot acquire dialog for a FallbackImager portable Debian image.

blockdevsro has already set every unmounted disk read-only. This dialog
images all other disks with mkewf. If a data partition is mounted at
/mnt/data, you can use it as the target or attach another drive.
"""

import sys
from pathlib import Path
from time import sleep, strftime
from json import dump
from traceback import format_exc

if sys.version_info < (3, 13):
	raise SystemExit("FallbackImager needs Python 3.13 or newer (Debian stable).")

from __version__ import __version__
from utils import CoreUtils, DetectBlockDevs, Mount
from utils.config import Config, FallbackupSettings
from utils.ewf import EWFImager
from utils.pick import pick, pick_yes_no
from utils.tools import find_tool

DATA_MNT = Path("/mnt/data")
_DEFAULT_KEYMAPS = ("us", "uk", "de-latin1", "fr", "es", "it", "ru", "dk")
_DEFAULT_BLOCK_SIZES = (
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
)


def _boot_disk(cu: CoreUtils) -> Path | None:
	root_part = cu.get_device_of("/")
	if not root_part:
		return None
	return cu.get_rootdev_of(root_part) or root_part


def _ask(prompt: str) -> str:
	return input(prompt).strip()


def _show_job(lines) -> None:
	"""Print job progress. Skip command lines and proof notes that name the tools."""
	for line in lines:
		low = line.lower()
		if line.startswith("Forensic proof") or "mkewf" in low or "chckewf" in low:
			continue
		print(line, end="\r" if line.startswith("...") else "\n", flush=True)


def _print_blockdevs(cu: CoreUtils) -> None:
	"""Print disks in aligned columns."""
	header = ("Device", "Size", "Type", "FS", "Label / model", "Mount", "Access")
	lines = [header]
	try:
		blk = cu.lsblk(no_zram=True, no_loop=True, no_zero_size=True)
	except Exception:
		blk = {}
	for path, info in blk.items():
		parent = info.get("parent") or ""
		dev = ("  " + path.name) if parent else str(path)
		label = info.get("label") or ""
		vendor = info.get("vendor") or ""
		model = info.get("model") or ""
		name = " ".join(x for x in (vendor, model) if x)
		if label and name:
			label_model = "%s / %s" % (label, name)
		else:
			label_model = label or name
		mps = info.get("mountpoints") or ()
		mount = str(mps[0]) if mps else ""
		size = info.get("size")
		size_s = size.string() if hasattr(size, "string") else str(size or "")
		lines.append((
			dev,
			size_s,
			info.get("type") or "",
			info.get("fstype") or "",
			label_model,
			mount,
			"RO" if info.get("ro") else "RW",
		))
	widths = [max(len(row[i]) for row in lines) for i in range(len(header))]
	for row in lines:
		print("  ".join(row[i].ljust(widths[i]) for i in range(len(header))).rstrip())


while __name__ == "__main__":
	coreutils = None
	mount = None
	try:
		try:
			coreutils = CoreUtils.with_root()
		except OSError as e:
			raise RuntimeWarning("%s" % e)
		config = Config()
		settings = FallbackupSettings(config)
		boot = _boot_disk(coreutils)
		print()
		print()
		print(r"""
 _____     _ _ _                _    ___
|  ___|_ _| | | |__   __ _  ___| | _|_ _|_ __ ___   __ _  __ _  ___ _ __
| |_ / _` | | | '_ \ / _` |/ __| |/ /| || '_ ` _ \ / _` |/ _` |/ _ \ '__|
|  _| (_| | | | |_) | (_| | (__|   < | || | | | | | (_| | (_| |  __/ |
|_|  \__,_|_|_|_.__/ \__,_|\___|_|\_\___|_| |_| |_|\__,_|\__, |\___|_|
                                                         |___/""")
		print()
		print("FallbackImager %s, MIT License" % __version__)
		print("Stable release. Provided AS IS, without warranty. Use at your own risk.")
		print("See DISCLAIMER and LICENSE.")
		print()
		if boot:
			print("Boot disk: %s" % boot)
			print()
		_print_blockdevs(coreutils)
		print()

		fb = getattr(config, "fallbackup", None)
		keymaps = list(getattr(fb, "suggested_keymaps", None) or _DEFAULT_KEYMAPS)
		if not keymaps:
			keymaps = list(_DEFAULT_KEYMAPS)
		selected = settings.keymap or "us"
		if selected not in keymaps:
			keymaps.insert(0, selected)
		while True:
			idx = pick(
				keymaps,
				title="Select keymap (Up/Down, Enter)",
				cursor=keymaps.index(selected),
				on_cursor=lambda i: coreutils.loadkeys(keymaps[i]),
			)
			selected = keymaps[idx]
			if stderr := coreutils.loadkeys(selected):
				print("Invalid keymap: %s" % selected)
				continue
			break
		settings.keymap = selected
		print("Keymap: %s" % selected)

		print()
		print("Enter the real date and time, including time zone, e.g. %s" % strftime("%Y-%m-%d %H:%M %Z"))
		print("This is stored as you type it. You may add a short note.")
		while True:
			real_date = _ask("> ")
			system_time = strftime("%Y-%m-%d %H:%M:%S %Z")
			hw_clock = coreutils.hwclock()
			print("%s" % hw_clock)
			print("Your entry: %s" % real_date)
			if pick(("Continue", "Repeat"), title="Date and time") == 0:
				break

		rootdevs = [
			dev for dev in coreutils.get_not_mounted_rootdevs(no_zram=True, no_loop=True)
			if boot is None or dev != boot
		]
		if not rootdevs:
			raise RuntimeWarning("No disks found to image (boot drive is skipped)")
		print()
		print("Disks:\n%s" % coreutils.devtree(no_zram=True, no_loop=True, no_mounted=True))
		labels = [coreutils.get_short_infos(dev) or str(dev) for dev in rootdevs]
		chosen = pick(
			labels,
			title="Select disks to image (Up/Down, Space to toggle, Enter)",
			checked=[True] * len(rootdevs),
		)
		sources = [rootdevs[i] for i in chosen]
		print("Disks to image: %s" % " ".join(src.name for src in sources))

		while True:
			print()
			print("Case, evidence, examiner, description")
			question = "Examiner name"
			if settings.examiner_name:
				question += " (empty for '%s')" % settings.examiner_name
			question += ": "
			examiner_name = _ask(question) or (settings.examiner_name or "")
			if not examiner_name:
				print("Examiner name required")
				continue
			while True:
				if case_number := _ask("Case number: "):
					break
			while True:
				if evidence_number := _ask("Evidence number: "):
					break
			seg_choices = [str(x) for x in (
				getattr(fb, "suggested_block_sizes", None) or _DEFAULT_BLOCK_SIZES
			)]
			if not seg_choices:
				seg_choices = list(_DEFAULT_BLOCK_SIZES)
			seg_default = str(settings.segment_size or "/40")
			seg_default_arg = EWFImager.segment_arg(seg_default)
			cursor = 0
			for i, label in enumerate(seg_choices):
				if label == seg_default or EWFImager.segment_arg(label) == seg_default_arg:
					cursor = i
					break
			else:
				seg_choices.insert(0, seg_default)
			seg_label = seg_choices[pick(
				seg_choices,
				title="Split image into files of (Up/Down, Enter)",
				cursor=cursor,
			)]
			segment_size = EWFImager.segment_arg(seg_label)
			verify = pick_yes_no(
				"Verify image after acquisition?",
				default=bool(getattr(settings, "verify", False)),
			)
			descriptions = {}
			notes = {}
			for source in sources:
				print()
				print("%s" % coreutils.get_short_infos(source))
				while True:
					if inp := _ask("    Description: "):
						descriptions[source] = inp
						break
				print("    Notes (empty for '%s')" % (settings.notes or ""))
				notes[source] = _ask("    > ") or (settings.notes or "")
			print()
			print("Summary:")
			print("Examiner name: %s" % examiner_name)
			print("Case number: %s" % case_number)
			print("Evidence number: %s" % evidence_number)
			print("Split image into files of: %s" % seg_label)
			print("Verify image after acquisition: %s" % ("yes" if verify else "no"))
			for source in sources:
				print("%s" % coreutils.get_short_infos(source))
				print("    Description: %s" % descriptions[source])
				print("    Notes:       %s" % notes[source])
			if pick(("Continue", "Restart"), title="Summary") == 0:
				break

		settings.examiner_name = examiner_name
		settings.segment_size = segment_size
		settings.verify = verify
		try:
			settings.save()
		except Exception:
			pass

		print()
		print("Where to save the image")
		while True:
			dst = None
			data_up = coreutils.get_device_of(DATA_MNT) is not None
			if data_up:
				print("This boot drive has space for images.")
				if pick(
					("Save on this boot drive", "Use another drive"),
					title="Save the image (Up/Down, Enter)",
				) == 0:
					dst = DATA_MNT
			if dst is None:
				blockdevs = DetectBlockDevs()
				print("Plug in a drive for the image")
				print()
				while not any(blockdevs.get_new()):
					sleep(1)
				new_devs = blockdevs.get_new()
				new_partitions = [dev for dev in new_devs if coreutils.is_partition(dev)]
				if not new_partitions:
					print("That drive has no partitions")
					continue
				part_labels = [coreutils.get_short_infos(part) or str(part) for part in new_partitions]
				dst = new_partitions[pick(part_labels, title="Select where to save (Up/Down, Enter)")]
			try:
				if dst == DATA_MNT:
					class _Mnt:
						mnt = DATA_MNT
						def umount(self):
							pass
					mount = _Mnt()
				else:
					mount = Mount(dst, coreutils, rw="force")
			except Exception as e:
				print("Could not use that drive: %s" % e)
				continue
			break

		case = (case_number or "").strip()
		if not case:
			raise RuntimeWarning("Case number required")
		if not find_tool("mkewf"):
			raise RuntimeWarning("Cannot start imaging (tool missing on this boot drive)")

		print()
		if not pick_yes_no("Start imaging?", default=True):
			raise KeyboardInterrupt

		errors = []
		jobs = []
		fb = getattr(config, "fallbackup", None)
		info_text = getattr(fb, "info_text", None) or "%C/%E.info.txt"
		info_json = getattr(fb, "info_json", None) or "%C/%E.info.json"
		for source in sources:
			stderr = ""
			imager = EWFImager(
				source,
				case_number=case,
				evidence_number=evidence_number,
				description=descriptions[source],
				examiner_name=examiner_name,
				notes=notes[source],
				segment_size=segment_size,
				target_dir=mount.mnt,
				config=config,
				coreutils=coreutils,
			)
			print("Imaging %s" % source)
			_show_job(imager.acquire())
			if verify:
				if find_tool("chckewf"):
					print("Verifying image")
					_show_job(imager.verify(write_report=True))
				else:
					print("Could not verify: verification tool missing")
			if imager.stderr:
				stderr += imager.stderr
			jobs.append({
				"device": str(source),
				"description": descriptions[source],
				"notes": notes[source],
				"target": str(imager.target_file),
			})
			if stderr:
				errors.append((source, stderr))

		desc_one = descriptions[sources[0]] if sources else ""
		def _info_path(template: str) -> Path:
			return Path(
				mount.mnt,
				template.replace("%C", case).replace("%e", examiner_name)
				.replace("%E", evidence_number).replace("%D", desc_one).replace("%d", desc_one),
			)
		text_file = _info_path(info_text)
		json_file = _info_path(info_json)
		text = "Case number: %s\nEvidence number: %s\nExaminer name: %s\n" % (
			case, evidence_number, examiner_name,
		)
		text += "Acquisition date: %s\nSystem time: %s\nHardware clock: %s\n" % (
			real_date, system_time, hw_clock,
		)
		for job in jobs:
			text += "\n%s\n    Description: %s\n    Notes: %s\n    Target: %s\n" % (
				job["device"], job["description"], job["notes"], job["target"],
			)
		error_text = ""
		if errors:
			error_text = "Errors:\n"
			for dev, err in errors:
				error_text += "%s:\n%s\n" % (dev, err.strip())
			text += "\n" + error_text
		else:
			text += "\nErrors: none\n"
		written = set()
		def _write_once(path: Path, writer) -> None:
			try:
				key = path.resolve()
			except OSError:
				key = path
			if key in written:
				return
			written.add(key)
			path.parent.mkdir(parents=True, exist_ok=True)
			writer(path)
		try:
			_write_once(text_file, lambda p: p.write_text(text))
		except Exception:
			pass
		def _write_json(path: Path) -> None:
			with path.open("w") as fh:
				dump({
					"case_number": case,
					"evidence_number": evidence_number,
					"examiner_name": examiner_name,
					"acquisition_date": real_date,
					"system_time": system_time,
					"hardware_clock": hw_clock,
					"jobs": jobs,
					"errors": [{"device": str(d), "stderr": e} for d, e in errors] or None,
				}, fh, indent=2)
		try:
			_write_once(json_file, _write_json)
		except Exception:
			pass
		try:
			mount.umount()
			mount = None
		except Exception as e:
			error_text += "\n%s: %s" % (type(e).__name__, e)
		print()
		print("Finished")
		if error_text:
			print(error_text)
	except KeyboardInterrupt:
		print()
	except Warning as e:
		print(e)
	except BaseException:
		print(format_exc())
	finally:
		if mount:
			try:
				mount.umount()
			except Exception:
				pass
	print()
	while True:
		try:
			choice = pick(
				("Exit and shutdown", "Start over"),
				title="Finished (Up/Down, Enter)",
			)
			if choice == 1:
				break
			if coreutils:
				try:
					coreutils.poweroff()
				except Exception:
					pass
			sleep(10)
		except KeyboardInterrupt:
			print()
