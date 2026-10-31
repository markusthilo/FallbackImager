#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from pathlib import Path
from time import sleep, strftime
from json import dump
from traceback import format_exc
from __version__ import __version__
from utils import CoreUtils, Size, DetectBlockDevs, Mount
from utils.config import Config, FallbackupSettings
from utils.ewf import EWFImager

while __name__ == "__main__":
	try:	# catch all errors to restart or shutdown system if script fails
		coreutils = CoreUtils()
		config = Config()
		settings = FallbackupSettings(config)
		print()
		print()
		print(" _____ _    _     _     ____    _    ____ _  ___   _ ____")
		print("|  ___/ \\  | |   | |   | __ )  / \\  / ___| |/ / | | |  _ \\")
		print("| |_ / _ \\ | |   | |   |  _ \\ / _ \\| |   | ' /| | | | |_) |")
		print("|  _/ ___ \\| |___| |___| |_) / ___ \\ |___| . \\| |_| |  __/")
		print("|_|/_/   \\_\\_____|_____|____/_/   \\_\\____|_|\\_\\____/|_|")
		print()
		print(f"Forenic Backup Software, Version {__version__}, MIT License")
		print("This is part of the FallbackImager project: https://codeberg.org/markusthilo/FallbackImager")
		print()
		print("Hint: Ctr+C will interrupt and return here to start over.")
		print()
		selected = settings.keymap
		keymaps = ", ".join(config.fallbackup.suggested_keymaps)
		if stderr := coreutils.loadkeys(settings.keymap):
			selected = None
		while True:	########## Keymap ##########
			if selected:
				print(f"Current keymap: {selected}, hit enter to keep or select another from {keymaps} - use line to test")
			else:
				print(f"Select keymap from {keymaps} - use line to test")
			if inp := input("> ").strip().lower():
				if stderr := coreutils.loadkeys(inp):
					print(f"Invalid keymap: {inp}")
					selected = None
				else:
					selected = inp
			elif selected:
				break
		print()
		rootdevs = tuple(coreutils.get_not_mounted_rootdevs(no_zram=True, no_loop=True))
		if not rootdevs:
			raise RuntimeWarning("Did not find block devices to backup")
		print(f"Enter actual date and time including time zone, e.g. {strftime('%Y-%m-%d %H:%M %Z')}")
		print("The entry is stored in the info file without being checked for validity. You might add other brief infos.")
		print("The moment you hit Enter the hardware time is read and will also be stored in the info file.")
		while True:	########## Date & Time ##########
			try:
				real_date = input("> ").strip()
				system_time = strftime('%Y-%m-%d %H:%M:%S %Z')
				hw_clock = coreutils.hwclock()
				print(f"{hw_clock}")
				print(f"Your entry: {real_date}")
				if not input(f"Hit Enter to continue or type anything followed by Enter to repeat: ").strip():
					break
			except KeyboardInterrupt:
				continue
		print()
		devtree = coreutils.devtree(no_zram=True, no_loop=True, no_mounted=True)
		if len(rootdevs) == 1:
			sources = [rootdevs[0]]
			print(f"The following block device will be backuped:\n/dev/{devtree}")
		else:
			while True:	########## Source ############
				sources = list(rootdevs)
				print(f"Block devices: /dev/...\n{coreutils.devtree(no_zram=True, no_loop=True, no_mounted=True)}")
				print()
				print("The following will be backuped: ", " ".join(src.name for src in sources))
				if inp := input("\nHit Enter to continue or type a list to exclude (delimiter: ',')\n> ").strip():
					exclude = tuple(dev.strip() for dev in inp.split(","))
					sources = [dev for dev in sources if dev.name not in exclude]
					print("The following block device(s) will still be backuped: ", " ".join(src.name for src in sources))
					if input(f"\nHit Enter to continue or type anything followed by Enter to repeat: ").strip():
						continue
				if sources:
					break
		while True:	########## Details ##########
			print()
			print("Details:")
			print("Examiner name, case number, evidence number, segment size, description")
			question = "\nExaminer name" + f" (leave empty for '{settings.examiner_name}'): " if settings.examiner_name else ": "
			if inp := input(question).strip():
				examiner_name = inp
			else:
				examiner_name = settings.examiner_name
			while True:
				if case_number := input("Case number: ").strip():
					break
			while True:
				if evidence_number := input("Evidence number: ").strip():
					break
			while True:
				if segment_size := input(f"Segment size (leave empty for '{settings.segment_size}'): ").strip():
					try:
						if inp.startswith('/'):
							quot, size_step = segment_size[1:].split(':', 1)
							if Size(size_step) < Size("1MiB"):
								raise ValueError("Size step must be at least 1MiB")
							if int(quot) <= 0:
								raise ValueError("Quotient must be greater than 0")
							break
						segment_size = Size(segment_size)
						break
					except:
						print(f"Invalid segment size: {segment_size}")
						continue
				else:
					segment_size = settings.segment_size
					break
			default = "yes" if settings.verify else "no"
			inp = input(f"Run ewfverify after acquisition? (yes/no, just hit Enter for {default}): ").strip().lower()
			if inp in ("y", "yes"):
				verify = True
			elif inp in ("n", "no"):
				verify = False
			else:
				verify = settings.verify
			descriptions = dict()
			notes = dict()
			for source in sources:
				print(f"\n{coreutils.get_short_infos(source)}")
				while True:
					if inp := input("    Description: ").strip():
						descriptions[source] = inp
						break
				print(f"    Notes (leave empty for '{settings.notes}')")
				if inp := input("    > ").strip():
					notes[source] = inp
				else:
					notes[source] = settings.notes
			print("\nSummary:")
			print(f"Examiner name: {examiner_name}")
			print(f"Case number: {case_number}")
			print(f"Evidence number: {evidence_number}")
			print(f"Segment size: {segment_size}")
			print(f"Verify after acquisition: {'yes' if verify else 'no'}")
			for source in sources:
				print(f"{coreutils.get_short_infos(source)}")
				print(f"    Description: {descriptions[source]}")
				print(f"    Notes:       {notes[source]}")
			if not input(f"\nHit Enter to continue or type anything to restart settings dialog: ").strip():
				break
		settings.examiner_name = examiner_name
		settings.segment_size = segment_size
		settings.verify = verify
		settings.save()
		print()	########## Target device ##########
		print("Target")
		while True:
			dst_partition = None
			if coreutils.is_mounted("/mnt"):
				print("Do you want to use the data partition on the boot drive? (yes/no)")
				inp = input("yes/no: ").strip().lower()
				if inp in ("y", "yes"):
					dst_partition = Path("/mnt")
				elif inp in ("n", "no"):
					dst_partition = None
				else:
					continue
			if not dst_partition:
				blockdevs = DetectBlockDevs()
				print("Attach drive to write EWF/E01\n")
				while not any(blockdevs.get_new()):
					sleep(1)
				new_partitions = [dev for dev in blockdevs.get_new() if coreutils.is_partition(dev)]
				if not new_partitions:
					print("Attached device has no partitions")
					continue
				if len(new_partitions) == 1:
					dst_partition = new_partitions[0]
				else:
					print()
					for part in new_partitions:
						print(coreutils.get_short_infos(part))
					print()
					while True:
						if inp:= input("Target device/partition (e.g. sdc1), leave empty to restart: /dev/").strip():
							dst_partition = Path("/dev", inp)
							if dst_partition in new_partitions:
								break
							print(f"Invalid target device: {dst_partition}")
			try:
				mount = Mount(dst_partition, coreutils, rw=True)
			except Exception as e:
				print(f"Error mounting target device: {e}")
				continue
			break
		print()	########## Acquisition ##########
		print("Acquisition")
		print()
		while True:
			inp = input("Start ewfacquire (yes/no): ").strip().lower()
			if inp in ("y", "yes"):
				break
			elif inp in ("n", "no"):
				raise KeyboardInterrupt
		errors = list()
		for source in sources:
			stderr = ""
			imager = EWFImager([source], mount.mnt,
				case_number = case_number,
				evidence_number = evidence_number,
				description = descriptions[source],
				examiner_name = settings.examiner_name,
				notes = notes[source],
				segment_size = settings.segment_size,
				config = config,
				coreutils = coreutils
			)
			imager.start_log()
			for line in imager.ewfacquire():
				print(line)
			if imager.stderr:
				stderr += imager.stderr
			if settings.verify:
				for line in imager.ewfverify():
					print(line)
				if imager.stderr:
					stderr += imager.stderr
			imager.infos.write()
			imager.close_log()
			if stderr:
				errors.append(source, stderr)
		text_file = Path(mount.mnt, config.fallbackup.info_text.replace("%C", case_number).replace("%e", examiner_name).replace("%E", evidence_number))
		json_file = Path(mount.mnt, config.fallbackup.info_json.replace("%C", case_number).replace("%e", examiner_name).replace("%E", evidence_number))
		text = f"Case number: {case_number}\nEvidence number: {evidence_number}\nExaminer name: {settings.examiner_name}\n"
		text += f"Acquisition date: {real_date}\nSystem time: {system_time}\nHardware clock: {hw_clock}\nDevice:\n\n"
		text += coreutils.inxi()
		if errors:
			error_text = "\n\nErrors and warnings while acquiring:\n"
			for dev, stderr in errors:
				error_text += f"\n{dev}:\n{stderr}\n"
			text += error_text
		else:
			error_text = ""
		try:
			text_file.parent.mkdir(parents=True, exist_ok=True)
			text_file.write_text(text)
		except:
			pass
		try:
			json_file.parent.mkdir(parents=True, exist_ok=True)
			with json_file.open('w') as fh:
				dump({
					"case_number": case_number,
					"evidence_number": evidence_number,
					"examiner_name": settings.examiner_name,
					"acquisition_date": real_date,
					"system_time": system_time,
					"hardware_clock": hw_clock,
					"hardware_details": coreutils.inxi(json=True),
					"errors": errors if errors else None
				}, fh)
		except:
			pass
		try:
			mount.umount()
		except Exception as e:
			error_text += f"\n{type(e).__name__}: {e}"
		print()	########## Finished ##########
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
		inp = input("Exit and shutdown or restart acquisition? (exit/restart): ").strip().lower()
		if inp == "exit":
			coreutils.poweroff()
			sleep(10)
		elif inp == "restart":
			break
