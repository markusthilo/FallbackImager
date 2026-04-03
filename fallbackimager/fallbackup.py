#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from pathlib import Path
from termcolor import colored
from pyfiglet import Figlet
from time import sleep
from __version__ import __version__
from utils import CoreUtils, Size, DetectBlockDevs, Mount
from utils.config import Config
from utils.settings import FBUSettings
from utils.ewf import EWFImager

while __name__ == "__main__":
	try:	# catch all errors to restart or shutdown system if script fails
	#while True:	### DEBUG ###
		coreutils = CoreUtils()
		config = Config()
		settings = FBUSettings()
		print(colored(Figlet(font="cyberlarge").renderText("FALLBACKUP"), "yellow"))
		print(colored(f"Forenic Backup Software, Version {__version__}, GPL-3.0", "yellow"))
		print(colored("This is part of the FallbackImager project: https://codeberg.org/markusthilo/FallbackImager", "yellow"))
		print()
		print(colored("Hint: Ctr+C will interrupt at any point and return here to start over.", "blue"))
		print()
		print("Select keymap, use line to test, type 'keep' or '+' to keep current or hit Enter with empty field to show all available.")
		print(f"Suggestions: {', '.join(config.fallbackup.suggested_keymaps)}")
		while True:	########## Keymap ##########
			if inp := input("> ").strip().lower():
				if inp.lower() in ("keep", "+"):
					break
				try:
					coreutils.loadkeys(inp)
				except:
					print(colored("Invalid keymap:", "red"), f"{inp}")
					continue
				if not input(f"Hit Enter to accept or type anything followed by Enter to repeat: ").strip():
					break
			print(colored("Available keymaps:", "red"))
			print(colored(", ".join(coreutils.get_keymaps()), "cyan"))
		coreutils.cls()
		print("Enter actual date and time including time zone, e.g. 2026-10-31 16:00 UTC+1/CET.")
		print("The entry is stored in the info file without being checked for validity You might add other briefinfos.")
		print("The moment you hit Enter the hardware time is read and will also be stored in the info file.")
		while True:	########## Date & Time ##########
			try:
				real_date = input("> ").strip()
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
				print(colored(f"\n{source}", "cyan"))
				while True:
					if inp := input("    Description: ").strip():
						descriptions[source] = inp
						break
				print(f"    Notes (leave empty for '{config.fallbackup.default_notes}')")
				if inp := input("  > ").strip():
					notes[source] = inp
				else:
					notes[source] = config.fallbackup.default_notes
			print(colored("Summary:", "yellow"))
			print(f"Examiner name: {examiner_name}")
			print(f"Case number: {case_number}")
			print(f"Evidence number: {evidence_number}")
			print(f"Segment size: {segment_size}")
			print(f"Verify after acquisition: {'yes' if verify else 'no'}")
			for source in sources:
				print(colored(f"{source}", "cyan"))
				print(f"    Description: {descriptions[source]}")
				print(f"    Notes:       {notes[source]}")
			if input(f"Hit Enter to continue or type anything to restart settings dialog: ").strip():
				break
		settings.examiner_name = examiner_name
		settings.segment_size = segment_size
		settings.verify = verify
		settings.save()
		coreutils.cls()	########## Target device ##########
		print(colored(Figlet(font="rectangles").renderText("Target"), "yellow"))
		while True:
			blockdevs = DetectBlockDevs()
			print("Attach drive to write EWF/E01\n")
			while not any(blockdevs.get_new()):
				sleep(1)
			new_partitions = [dev for dev in blockdevs.get_new() if coreutils.is_partition(dev)]
			if len(new_partitions) == 1:
				destination = new_partitions[0]
				break
			print()
			print(colored(blockdevs), "yellow")
			while True:
				if inp:= input("Destination block device (e.g. sdc1), leave empty to restart: /dev/").strip():
					destination = Path("/dev", inp)
					if not destination in new_partitions:
						print(colored("Invalid destination device:", "red"), f"{destination}")
						continue
					break
			try:
				mount = Mount(destination, coreutils, rw=True)
			except Exception as e:
				print(colored(f"Error mounting target device: {e}", "red"))
				continue
			destination = mount.mnt
			break
		coreutils.cls()	########## Acquisition ##########
		errors = list()
		for source in sources:
			stderr = ""
			imager = EWFImager([source], destination,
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
		text_file = Path(config.fallbackup.info_text.replace("%C", case_number).replace("%e", examiner_name).replace("%E", evidence_number))
		text = f"Case number: {case_number}\nEvidence number: {evidence_number}\nExaminer name: {settings.examiner_name}\n"
		text += f"Acquisition date: {real_date}\nHardware clock: {hw_clock}\nDevice:\n\n"
		text += coreutils.inxi()
		if errors:
			error_text = "\n\nErrors and warnings while acquiring:\n"
			for dev, stderr in errors:
				error_text += f"\n{dev}:\n{stderr}\n"
			text += error_text
		else:
			error_text = ""
		text_file.write_text(text)
		json_file = Path(config.fallbackup.info_json.replace("%C", case_number).replace("%e", examiner_name).replace("%E", evidence_number))
		inxi = coreutils.inxi(json_file)
		coreutils.cls()	########## Fiished ##########
		print(colored(Figlet(font="stop").renderText("Finished"), "yellow"))
		if error_text:
			print(colored(error_text, "red"))
	except Exception as e:
		print(colored(f"{type(e).__name__}: {e}", "red"))
	print()
	while True:
		inp = input("Exit and shutdown or restart acquisition? (exit/restart): ").strip().lower()
		if inp == "exit":
			exit(0) ### DEBUG ###
			#coreutils.shutdown()
		elif inp == "restart":
			continue