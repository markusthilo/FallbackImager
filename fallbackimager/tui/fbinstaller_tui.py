#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from collections.abc import Iterator
from getpass import getuser
from pathlib import Path

from textual.app import ComposeResult
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, Input, Label, Select

from utils import CoreUtils, Size
from utils.config import Config, Settings
from utils.interfaces import Installer
from tui.ewfimager_tui import PlugInDialog, SelectSourceDialog

__user__ = getuser()


def install_steps(installer: Installer, params: dict) -> Iterator[str]:
	"""Run fbinstaller steps, yielding status lines for the output screen."""
	if params.get("download"):
		yield "--- debootstrap ---"
		for line in installer.debootstrap(
			path=params.get("local"),
			release=params.get("release"),
			url=params.get("url"),
		):
			if line:
				yield line
	image = params.get("image")
	target = params.get("target")
	size = params.get("size")
	if not image and not target:
		if params.get("download"):
			yield "Debootstrap finished (no image or target selected)."
		else:
			yield "Nothing to do: set an image file and/or target device, or enable Download Debian."
		return
	try:
		if image:
			yield f"Creating image {image}"
			loop = installer.init_image(image, image_size=size, disk=target)
			yield f"Using loop device {loop}"
		else:
			yield f"Partitioning {target}"
			yield f"Layout on {installer.init_disk(target)}"
		efi, root = installer.mount()
		yield f"Mounted root {root} and EFI {efi}"
		if params.get("local"):
			installer.debian_path = params["local"]
		yield f"Copying Debian base to {installer.cp_root(path=params.get('local'))}"
		yield f"Generated fstab:\n{installer.gen_fstab()}"
		yield f"Generated bootloader in {installer.gen_boot()}"
		installer.gen_autostart()
		yield "Generated autostart configuration"
		yield f"Copied FallbackImager to {installer.cp_fallbackimager()}"
		yield f"Generated settings in {installer.gen_settings(keymap=params.get('keymap'), examiner=params.get('examiner'))}"
		installer.umount()
		yield "Unmounted partitions"
		if image and target and params.get("write_to_target"):
			yield f"--- writing image to {target} ---"
			for line in installer.dd():
				if line:
					yield line
			yield f"Finished writing to {target}"
		yield "All done."
	except Exception as e:
		yield f"{type(e).__name__}: {e}"
		try:
			installer.umount()
			yield "Cleaned up mounts after error."
		except Exception as umount_err:
			yield f"Umount after error: {umount_err}"
		raise


class FBInstallerDialog(ModalScreen):
	"""Modal dialog for FALLBACKUP / FBInstaller parameters."""

	CSS_PATH = "styles.tcss"

	def __init__(
		self,
		target: str,
		image: str,
		config: Config,
		settings: Settings,
		params: dict,
		coreutils: CoreUtils,
	):
		super().__init__()
		self._config = config
		self._settings = settings
		self._params = params
		self._cu = coreutils
		fb = config.fallbackup
		fbs = config.fallbackup_settings
		self._target = target.strip()
		self._image = image.strip() if image else f"{Installer.DEFAULT_IMAGE_PATH}"
		self._defaults = {
			"name": fb.root_name,
			"rootsize": fb.root_size,
			"efisize": fb.efi_size,
			"buname": fb.bu_name,
			"fs": fb.bu_fs,
			"local": fb.local_debootstrap,
			"release": fb.release,
			"url": fb.url,
			"keymap": fbs.keymap,
			"examiner": settings.examiner_name or fbs.examiner_name or __user__.upper(),
		}
		self._keymap_options = [(km, km) for km in fb.suggested_keymaps]

	def on_mount(self) -> None:
		for field_id, value in (
			("target", self._target),
			("image", self._image),
		):
			if value:
				self.query_one(f"#{field_id}", Input).value = value

	def compose(self) -> ComposeResult:
		fb = self._config.fallbackup
		with VerticalScroll(id="fbinstaller_dialog"):
			yield Label("FBInstaller — FALLBACKUP image", classes="dialog_title")
			with Horizontal(classes="input_row"):
				yield Label("Target device:")
				yield Input(placeholder="e.g. /dev/sdb (optional)", id="target")
			with Horizontal(classes="input_row"):
				yield Label("Image file:")
				yield Input(placeholder="Path to disk image file", value=self._image, id="image")
			with Horizontal(classes="input_row"):
				yield Label("Image size:")
				yield Input(placeholder="Empty = size of target device", id="size")
			with Horizontal(classes="input_row"):
				yield Label("System name:")
				yield Input(value=self._defaults["name"], id="name")
			with Horizontal(classes="input_row"):
				yield Label("Root size:")
				yield Input(value=self._defaults["rootsize"], id="rootsize")
			with Horizontal(classes="input_row"):
				yield Label("EFI size:")
				yield Input(value=self._defaults["efisize"], id="efisize")
			with Horizontal(classes="input_row"):
				yield Label("Backup part. name:")
				yield Input(value=self._defaults["buname"], id="buname")
			with Horizontal(classes="input_row"):
				yield Label("Backup filesystem:")
				yield Input(value=self._defaults["fs"], id="fs")
			with Horizontal(classes="input_row"):
				yield Label("Examiner:")
				yield Input(value=self._defaults["examiner"], id="examiner")
			with Horizontal(classes="input_row"):
				yield Label("Keymap:")
				yield Select(self._keymap_options, value=self._defaults["keymap"], id="keymap")
			with Horizontal(classes="input_row"):
				yield Label("Debian local path:")
				yield Input(value=self._defaults["local"], id="local")
			with Horizontal(classes="input_row"):
				yield Label("Debian release:")
				yield Input(value=self._defaults["release"], id="release")
			with Horizontal(classes="input_row"):
				yield Label("Debian URL:")
				yield Input(value=self._defaults["url"], id="url")
			with Horizontal(classes="input_row"):
				yield Label("")
				yield Checkbox("Download Debian (debootstrap)", id="download")
			with Horizontal(classes="input_row"):
				yield Label("")
				yield Checkbox("Write image to target after install", True, id="write_to_target")
			with Horizontal(id="button_container"):
				yield Button("Start", variant="primary", id="start_btn")
				yield Button("Cancel", variant="default", id="cancel_btn")

	def on_button_pressed(self, event: Button.Pressed) -> None:
		if event.button.id == "start_btn":
			self._params["target"] = None
			if target := self.query_one("#target", Input).value.strip():
				self._params["target"] = Path(target)
			elif not self.query_one("#image", Input).value.strip() and not self.query_one("#download", Checkbox).value:
				self.wait_plugged_target()
				return
			self.finish()
		else:
			self.dismiss(False)

	def wait_plugged_target(self) -> None:
		self.app.push_screen(PlugInDialog("Please plug in the target device!"), self.select_plugged_target)

	def select_plugged_target(self, new_blockdevs: list[Path | str] | None) -> None:
		if new_blockdevs:
			self.app.push_screen(SelectSourceDialog(new_blockdevs), self.handle_plugged_target)

	def handle_plugged_target(self, selected: Path | str | None) -> None:
		if selected:
			self._params["target"] = Path(selected)
			self.finish()

	def finish(self) -> None:
		image_val = self.query_one("#image", Input).value.strip()
		self._params["image"] = Path(image_val) if image_val else None
		if self._params.get("target") is None:
			target_str = self.query_one("#target", Input).value.strip()
			self._params["target"] = Path(target_str) if target_str else None
		size_val = self.query_one("#size", Input).value.strip()
		self._params["size"] = Size(size_val) if size_val else None
		self._params["name"] = self.query_one("#name", Input).value.strip() or None
		self._params["rootsize"] = self.query_one("#rootsize", Input).value.strip() or None
		self._params["efisize"] = self.query_one("#efisize", Input).value.strip() or None
		self._params["buname"] = self.query_one("#buname", Input).value.strip() or None
		self._params["fs"] = self.query_one("#fs", Input).value.strip() or None
		self._params["examiner"] = self.query_one("#examiner", Input).value.strip() or None
		self._params["keymap"] = self.query_one("#keymap", Select).value
		local_val = self.query_one("#local", Input).value.strip()
		self._params["local"] = Path(local_val) if local_val else None
		self._params["release"] = self.query_one("#release", Input).value.strip() or None
		self._params["url"] = self.query_one("#url", Input).value.strip() or None
		self._params["download"] = self.query_one("#download", Checkbox).value
		self._params["write_to_target"] = self.query_one("#write_to_target", Checkbox).value
		if not self._params.get("image") and not self._params.get("target") and not self._params["download"]:
			self.notify("Set image file, target device, or enable Download Debian.", severity="warning", timeout=8)
			return
		self.dismiss(True)
