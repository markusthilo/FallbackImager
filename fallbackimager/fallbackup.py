#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""On-boot acquire dialog for a FallbackImager portable Debian image.

blockdevsro has already set every unmounted disk read-only. This dialog
images all other disks with mkewf. If a data partition is mounted at
/mnt/data, you can use it as the target or attach another drive.
"""

from pathlib import Path
from time import sleep, strftime
from json import dump
from traceback import format_exc
from __version__ import __version__
from utils import CoreUtils, Size, DetectBlockDevs, Mount
from utils.config import Config, FallbackupSettings, case_from_target_dir
from utils.ewf import EWFImager
from utils.tools import find_tool

DATA_MNT = Path("/mnt/data")


def _boot_disk(cu: CoreUtils) -> Path | None:
	root_part = cu.get_device_of("/")
	if not root_part:
		return None
	return cu.get_rootdev_of(root_part) or root_part


def _ask(prompt: str) -> str:
	return input(prompt).strip()


while __name__ == "__main__":
	coreutils = None
	try:
		coreutils = CoreUtils()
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
		print("Boot media acquire dialog. Ctrl+C returns here.")
		print()
		if boot:
			print("Boot disk (not acquired): %s" % boot)
			print()

		selected = settings.keymap
		keymaps = ", ".join(getattr(getattr(config, "fallbackup", None), "suggested_keymaps", None) or ("us", "uk", "de-latin1"))
		if stderr := coreutils.loadkeys(settings.keymap or "us"):
			selected = None
		while True:
			if selected:
				print("Current keymap: %s. Enter to keep, or pick from %s" % (selected, keymaps))
			else:
				print("Select keymap from %s" % keymaps)
			if inp := _ask("> "):
				if stderr := coreutils.loadkeys(inp):
					print("Invalid keymap: %s" % inp)
					selected = None
				else:
					selected = inp
			elif selected:
				break

		print()
		print("Enter actual date and time including time zone, e.g. %s" % strftime("%Y-%m-%d %H:%M %Z"))
		print("Stored in the info file without checking. You may add a short note.")
		while True:
			try:
				real_date = _ask("> ")
				system_time = strftime("%Y-%m-%d %H:%M:%S %Z")
				hw_clock = coreutils.hwclock()
				print("%s" % hw_clock)
				print("Your entry: %s" % real_date)
				if not _ask("Hit Enter to continue or type anything to repeat: "):
					break
			except KeyboardInterrupt:
				continue

		rootdevs = [
			dev for dev in coreutils.get_not_mounted_rootdevs(no_zram=True, no_loop=True)
			if boot is None or dev != boot
		]
		if not rootdevs:
			raise RuntimeWarning("Did not find block devices to acquire (boot media is skipped)")
		print()
		print("Block devices:\n%s" % coreutils.devtree(no_zram=True, no_loop=True, no_mounted=True))
		if len(rootdevs) == 1:
			sources = list(rootdevs)
			print("This disk will be acquired: %s" % sources[0])
		else:
			while True:
				sources = list(rootdevs)
				print("The following will be acquired: %s" % " ".join(src.name for src in sources))
				if inp := _ask("Hit Enter to continue, or type names to exclude (comma): "):
					exclude = tuple(dev.strip() for dev in inp.split(","))
					sources = [dev for dev in sources if dev.name not in exclude and str(dev) not in exclude]
					print("Still acquiring: %s" % " ".join(src.name for src in sources))
					if _ask("Hit Enter to continue or type anything to repeat: "):
						continue
				if sources:
					break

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
			case_number = _ask("Case number (empty: name of the target directory): ")
			while True:
				if evidence_number := _ask("Evidence number: "):
					break
			segment_size = _ask("Segment size (empty for '%s'): " % (settings.segment_size or "/40"))
			if segment_size:
				try:
					if not str(segment_size).startswith("/"):
						segment_size = Size(segment_size)
				except Exception:
					print("Invalid segment size: %s" % segment_size)
					continue
			else:
				segment_size = settings.segment_size or "/40"
			default = "yes" if getattr(settings, "verify", False) else "no"
			inp = _ask("Run chckewf -w after mkewf? (yes/no, empty for %s): " % default).lower()
			if inp in ("y", "yes"):
				verify = True
			elif inp in ("n", "no"):
				verify = False
			else:
				verify = bool(getattr(settings, "verify", False))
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
			print("Case number: %s" % (case_number or "(from target directory)"))
			print("Evidence number: %s" % evidence_number)
			print("Segment size: %s" % segment_size)
			print("Verify after acquire: %s" % ("yes" if verify else "no"))
			for source in sources:
				print("%s" % coreutils.get_short_infos(source))
				print("    Description: %s" % descriptions[source])
				print("    Notes:       %s" % notes[source])
			if not _ask("Hit Enter to continue or type anything to restart: "):
				break

		settings.examiner_name = examiner_name
		settings.segment_size = segment_size
		settings.verify = verify
		try:
			settings.save()
		except Exception:
			pass

		print()
		print("Target")
		mount = None
		while True:
			dst = None
			data_up = coreutils.get_device_of(DATA_MNT) is not None
			if data_up:
				print("A data partition is mounted at %s on the boot media." % DATA_MNT)
				print("Use this, or attach another drive? (boot/attach)")
				inp = _ask("boot/attach: ").lower()
				if inp in ("b", "boot", "y", "yes"):
					dst = DATA_MNT
				elif inp not in ("a", "attach", "n", "no"):
					continue
			if dst is None:
				blockdevs = DetectBlockDevs()
				print("Attach a drive to write EWF/E01")
				print()
				try:
					while not any(blockdevs.get_new()):
						sleep(1)
				except KeyboardInterrupt:
					raise
				new_devs = blockdevs.get_new()
				new_partitions = [dev for dev in new_devs if coreutils.is_partition(dev)]
				if not new_partitions:
					print("Attached device has no partitions")
					continue
				if len(new_partitions) == 1:
					dst = new_partitions[0]
				else:
					print()
					for part in new_partitions:
						print(coreutils.get_short_infos(part))
					print()
					while True:
						raw = _ask("Target partition (e.g. sdc1), empty to restart: ")
						if not raw:
							dst = None
							break
						if raw.startswith("/dev/"):
							cand = Path(raw)
						else:
							cand = Path("/dev") / raw.lstrip("/")
						if cand in new_partitions:
							dst = cand
							break
						print("Invalid target: %s" % cand)
					if dst is None:
						continue
			try:
				if dst == DATA_MNT:
					class _Mnt:
						mnt = DATA_MNT
						def umount(self):
							pass
					mount = _Mnt()
				else:
					mount = Mount(dst, coreutils, rw=True)
			except Exception as e:
				print("Error mounting target: %s" % e)
				continue
			break

		case = (case_number or "").strip() or case_from_target_dir(mount.mnt)
		if not case:
			raise RuntimeWarning("Case number required (-C or target directory name)")
		if not find_tool("mkewf"):
			raise RuntimeWarning("mkewf not found on this boot media")

		print()
		print("Acquisition")
		print()
		while True:
			inp = _ask("Start mkewf (yes/no): ").lower()
			if inp in ("y", "yes"):
				break
			if inp in ("n", "no"):
				raise KeyboardInterrupt

		errors = []
		fb = getattr(config, "fallbackup", None)
		info_text = getattr(fb, "info_text", None) or "%C_BU/%E_info.txt"
		info_json = getattr(fb, "info_json", None) or "%C_BU/%E_info.json"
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
			imager.start_log()
			try:
				for line in imager.acquire():
					print(line, end="" if line.startswith("...") else "\n", flush=True)
				if verify and find_tool("chckewf"):
					for line in imager.verify(write_report=True):
						print(line, end="" if line.startswith("...") else "\n", flush=True)
				if imager.stderr:
					stderr += imager.stderr
			finally:
				try:
					imager.write_infos()
				finally:
					imager.close_log()
					imager.own_output()
			if stderr:
				errors.append((source, stderr))

		text_file = Path(
			mount.mnt,
			info_text.replace("%C", case).replace("%e", examiner_name).replace("%E", evidence_number),
		)
		json_file = Path(
			mount.mnt,
			info_json.replace("%C", case).replace("%e", examiner_name).replace("%E", evidence_number),
		)
		text = "Case number: %s\nEvidence number: %s\nExaminer name: %s\n" % (
			case, evidence_number, examiner_name,
		)
		text += "Acquisition date: %s\nSystem time: %s\nHardware clock: %s\nDevice:\n\n" % (
			real_date, system_time, hw_clock,
		)
		try:
			text += coreutils.inxi()
		except Exception:
			pass
		error_text = ""
		if errors:
			error_text = "\n\nErrors and warnings while acquiring:\n"
			for dev, err in errors:
				error_text += "\n%s:\n%s\n" % (dev, err)
			text += error_text
		try:
			text_file.parent.mkdir(parents=True, exist_ok=True)
			text_file.write_text(text)
		except Exception:
			pass
		try:
			json_file.parent.mkdir(parents=True, exist_ok=True)
			with json_file.open("w") as fh:
				dump({
					"case_number": case,
					"evidence_number": evidence_number,
					"examiner_name": examiner_name,
					"acquisition_date": real_date,
					"system_time": system_time,
					"hardware_clock": hw_clock,
					"errors": [{"device": str(d), "stderr": e} for d, e in errors] or None,
				}, fh)
		except Exception:
			pass
		try:
			mount.umount()
		except Exception as e:
			error_text += "\n%s: %s" % (type(e).__name__, e)
		print()
		print("Finished")
		if error_text:
			print(error_text)
	except BaseException as e:
		if isinstance(e, Warning):
			print(e)
		elif isinstance(e, KeyboardInterrupt):
			pass
		else:
			print(format_exc())
	print()
	while True:
		inp = _ask("Exit and shutdown or restart acquisition? (exit/restart): ").lower()
		if inp == "exit":
			if coreutils:
				try:
					coreutils.poweroff()
				except Exception:
					pass
			sleep(10)
		elif inp == "restart":
			break
