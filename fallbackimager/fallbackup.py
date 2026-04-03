#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from pathlib import Path
from termcolor import colored
from pyfiglet import Figlet
from time import sleep
from getpass import getpass
from __version__ import __version__
from utils import CoreUtils, Size, DetectBlockDevs, Mount
from utils.interfaces import BlckD
from utils.config import Config
from utils.settings import FBUSettings
from utils.ewf import EWFImager

if __name__ == "__main__":
	#try:	catch all kinds of errors to shutdown system if script fails
	while True:	### DEBUG ###
		coreutils = CoreUtils()
		config = Config()
		print(colored(Figlet(font="cyberlarge").renderText("FALLBACKUP"), "yellow"))
		print(colored(f"Forenic Backup Software, Version {__version__}, GPL-3.0", "yellow"))
		print(colored("This is part of the FallbackImager project: https://codeberg.org/markusthilo/FallbackImager", "yellow"))
		print()
		print(colored("Hint: Ctr+C will interrupt at any point and return here to start over.", "blue"))
		print()
		print("Select keymap, use line to test, type 'keep' or '+' to keep current or hit Enter with empty field to show all available.")
		print(f"Suggestions: {', '.join(config.fallbackup.suggested_keymaps)}")
		#while True:
		while False:	### DEBUG ###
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
		#while True:
		while False:	### DEBUG ###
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
		while True:
		#while False:	### DEBUG ###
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
		settings = FBUSettings()
		while True:
			coreutils.cls()
			examiner_name = settings.examiner_name
			print(colored(Figlet(font="small").renderText("Details") +
				"Examiner name, case number, evidence number, segment size, description", "yellow"))
			if inp := input(f"\nExaminer name (leave empty for '{settings.examiner_name}'): ").strip():
				settings.examiner_name = inp
			while True:
				if case_number := input("Case number: ").strip():
					break
			while True:
				if evidence_number := input("Evidence number: ").strip():
					break
			descriptions = dict()
			notes = dict()
			for source in sources:
				print(colored(f"\n{source}", "cyan"))
				while True:
					if inp := input("    Description: ").strip():
						descriptions[source] = inp
						break
				print(f"    Notes (leave empty for '{settings.default_notes}')")
				if inp := input("  > ").strip():
					notes[source] = inp
			break



		#inxi = coreutils.inxi()
		#print(colored(inxi, "cyan"))
		break	### DEBUG ###
	"""
		blockdevs = DetectBlockDevs()
		print("Attach source drive or press Ctrl+C to abort")
		try:
			while not any(blockdevs.get_new()):
				sleep(1)
			print()
			print(blockdevs)
			while True:
				source = Path("/dev", input("Source block device (e.g. sdb): /dev/"))
				if source in blockdevs.get_new():
					break
				print(colored("Invalid source device:", "red"), f"{source}")
				print(colored("Try again or press Ctrl+C to abort", "red"))
		except KeyboardInterrupt:
			raise SystemExit("\rAborted by user, no source was given or selected\n")
		sources = [source]
		if blckd.is_alive():
			blckd.stop()
			print()
			print(colored(warning, "red"))
			print(colored("Write block daemon has been disabled, already attached will remain ro!", "red"))
			print()
	destination = None
	mount = None
	if args.destination:
		destination = args.destination
	else:
		blockdevs = DetectBlockDevs()
		print("Attach destination drive or press Ctrl+C to abort")
		try:
			while not any(blockdevs.get_new()):
				sleep(1)
			print()
			print(colored(blockdevs), "yellow")
			while True:
				destination = Path("/dev", input("Destination block device (e.g. sdc1), Enter to abort: /dev/"))
				if destination in blockdevs.get_new():
					break
				print(colored("Invalid destination device:", "red"), f"{destination}")
				print(colored("Try again or press Ctrl+C to abort", "red"))
		except KeyboardInterrupt:
			raise SystemExit("\rAborted by user, no target was given or selected\n")
	if destination.is_block_device():
		if mountpoints := coreutils.get_mountpoints_of(destination):
			destination = mountpoints[0]
			mount = None
		else:
			if coreutils.is_ro(destination):
				if not args.force_rw_mount:
					print()
					print(colored(warning, "red"))
					print(colored("Device", "red"), f"{destination}", colored("is currently read-only", "red"))
					print()
					if input(f"Do you want to continue and mount with read-write access? (yes/no): ").strip().lower() == "yes":
						mount = Mount(destination, coreutils, rw="force")
					else:
						raise SystemExit("Operation cancelled by user.")
			else:
				mount = Mount(destination, coreutils, rw=True)
			destination = mount.mnt
	elif not destination.is_dir():
		raise ValueError(f"Destination '{args.destination}' is neither a directory nor a block device")
	imager = EWFImager(sources, destination,
		case_number = args.case_number,
		evidence_number = args.evidence_number,
		description = args.description,
		examiner_name = args.examiner_name,
		notes = args.notes,
		media_type = args.media_type,
		media_flags = args.media_flags,
		segment_size = args.segment_size,
		add_options = add_options,
		config = Config(args.config),
		coreutils = coreutils
	)
	imager.start_log()
	for line in imager.ewfacquire():
		print(line)
	if imager.sterr:
		raise ChildProcessError(imager.sterr)
	if args.verify:
		for line in imager.ewfverify():
			print(line)
		if imager.sterr:
			raise ChildProcessError(imager.sterr)
	imager.infos.write()
	imager.close_log()
	imager.chown_target()
	if mount:
		print(colored(f"Finished writing to {args.destination}", "green"))
		if input(f"Do you want to Unmount?  (yes/no): ").strip().lower() in ("y", "yes"):
			mount.umount()
    """
