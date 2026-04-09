#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from pathlib import Path
from termcolor import colored
from pyfiglet import Figlet
from time import sleep, strftime
from json import dump
from traceback import format_exc
from __version__ import __version__
from utils import CoreUtils, Size, DetectBlockDevs, Mount
from utils.config import Config
from utils.settings import FBUSettings
from utils.ewf import EWFImager

while __name__ == "__main__":
	while True:
		try:	# catch all errors to restart or shutdown system if script fails
			coreutils = CoreUtils()
			config = Config()
			settings = FBUSettings()
			print(colored(Figlet(font="cyberlarge").renderText("FALLBACKUP"), "yellow"))
			print(colored(f"Forenic Backup Software, Version {__version__}, GPL-3.0", "yellow"))
			print(colored("This is part of the FallbackImager project: https://codeberg.org/markusthilo/FallbackImager", "yellow"))
			print()
			print(colored("Hint: Ctr+C will interrupt and return here to start over.", "blue"))
			print()
			print(colored("Select keymap, use line to test or type help (or anything but a keymap) to show all available.", "cyan"))
			print(f"Suggestions: {', '.join(config.fallbackup.suggested_keymaps)}")
			if not settings.keymap:
				selected = config.fallbackup.default_keymap
			try:
				selected = settings.keymap
				coreutils.loadkeys(settings.keymap)
				print(f"Current	keymap: {selected}, hit enter to keep.")
			except:
				selected = None
			while True:	########## Keymap ##########
				if inp := input("> ").strip().lower():
					try:
						coreutils.loadkeys(inp)
					except:
						print(colored(", ".join(coreutils.get_keymaps()), "cyan"))
						print(colored(f"Invalid keymap: {inp}, see available keymaps above!", "red"))
				elif selected:
					break
			coreutils.cls()
			print(f"Enter actual date and time including time zone, e.g. {strftime('%Y-%m-%d %H:%M %Z')}")
			print("The entry is stored in the info file without being checked for validity You might add other briefinfos.")
			print("The moment you hit Enter the hardware time is read and will also be stored in the info file.")
			while True:	########## Date & Time ##########
				try:
					real_date = input("> ").strip()
					system_time = strftime('%Y-%m-%d %H:%M:%S %Z')
					hw_clock = coreutils.hwclock()
					print(colored(f"{hw_clock}", "cyan"))
					print(colored("Your entry:", "yellow"), f"{real_date}")
					if not input(f"Hit Enter to continue or type anything followed by Enter to repeat: ").strip():
						break
				except KeyboardInterrupt:
					continue
			msg = colored(Figlet(font="chunky").renderText("/dev/"), "cyan")
			msg += colored(coreutils.devtree(no_zram=True, no_loop=True, no_mounted=True), "cyan")
			rootdevs = tuple(coreutils.get_not_mounted_rootdevs(no_zram=True, no_loop=True))
			while True:	########## Source ############
				sources = list(rootdevs)
				coreutils.cls()
				print(msg)
				print("The following block device(s) will be backuped: /dev/...")
				print(" ".join(src.name for src in sources))
				if inp := input("\nHit Enter to continue or type a list to exclude (delimiter: space)\n> ").strip():
					exclude = inp.split(" ")
					sources = [dev for dev in sources if dev.name not in exclude]
					print("The following block device(s) will still be backuped: /dev/...")
					print(" ".join(src.name for src in sources))
					if input(f"\nHit Enter to continue or type anything followed by Enter to repeat: ").strip():
						continue
				if sources:
					break
			if not settings.examiner_name:
				settings.examiner_name = config.fallbackup.default_examiner_name
			while True:	########## Details ##########
				coreutils.cls()
				print(colored(Figlet(font="small").renderText("Details") +
					"Examiner name, case number, evidence number, segment size, description", "yellow"))
				if inp := input(f"\nExaminer name (leave empty for '{settings.examiner_name}'): ").strip():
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
							print(colored(f"Invalid segment size: {segment_size}", "red"))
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
					print(colored(f"\n{coreutils.get_short_infos(source)}", "cyan"))
					while True:
						if inp := input("    Description: ").strip():
							descriptions[source] = inp
							break
					print(f"    Notes (leave empty for '{config.fallbackup.default_notes}')")
					if inp := input("    > ").strip():
						notes[source] = inp
					else:
						notes[source] = config.fallbackup.default_notes
				print(colored("\nSummary:", "yellow"))
				print(f"Examiner name: {examiner_name}")
				print(f"Case number: {case_number}")
				print(f"Evidence number: {evidence_number}")
				print(f"Segment size: {segment_size}")
				print(f"Verify after acquisition: {'yes' if verify else 'no'}")
				for source in sources:
					print(colored(f"{coreutils.get_short_infos(source)}", "cyan"))
					print(f"    Description: {descriptions[source]}")
					print(f"    Notes:       {notes[source]}")
				if not input(f"Hit Enter to continue or type anything to restart settings dialog: ").strip():
					break
			settings.examiner_name = examiner_name
			settings.segment_size = segment_size
			settings.verify = verify
			settings.save()
			coreutils.cls()	########## Target device ##########
			print(colored(Figlet(font="rectangles").renderText("Target"), "yellow"))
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
					if len(new_partitions) == 1:
						dst_partition = new_partitions[0]
					else:
						print()
						for part in new_partitions:
							print(colored(coreutils.get_short_infos(part), "cyan"))
						print()
						while True:
							if inp:= input("Target device/partition (e.g. sdc1), leave empty to restart: /dev/").strip():
								dst_partition = Path("/dev", inp)
								if dst_partition in new_partitions:
									break
								print(colored("Invalid target device:", "red"), f"{dst_partition}")
				try:
					mount = Mount(dst_partition, coreutils, rw=True)
				except Exception as e:
					print(colored(f"Error mounting target device: {e}", "red"))
					continue
				break
			coreutils.cls()	########## Acquisition ##########
			print(colored(Figlet(font="speed").renderText("Acquisition"), "yellow"))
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
			print(colored(Figlet(font="mini").renderText("Finished"), "red" if error_text else "green"))
			if error_text:
				print(colored(error_text, "red"))
		except Exception as e:
			if not isinstance(e, KeyboardInterrupt):
				print(colored(format_exc(), "red"))
		print()
		while True:
			inp = input("Exit and shutdown or restart acquisition? (exit/restart): ").strip().lower()
			if inp == "exit":
				coreutils.shutdown()
			elif inp == "restart":
				break
