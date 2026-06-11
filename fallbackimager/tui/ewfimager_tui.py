#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from textual.app import ComposeResult
from textual.containers import Horizontal, Container
from textual.widgets import Button, Input, Label, Select, Checkbox, Static
from textual.screen import ModalScreen
from pathlib import Path
from getpass import getuser
from time import sleep
from shlex import split as sh_split
from utils import CoreUtils, DetectBlockDevs
from utils.config import Config, Settings

__user__ = getuser()

class PlugInDialog(ModalScreen):
	"""Modal dialog waiting for a new block device to be plugged in"""

	CSS_PATH = "styles.tcss"

	def __init__(self, title: str, *, warning: bool = False):
		super().__init__()
		self._title = title
		self._warning = warning
		self._blockdevs = DetectBlockDevs()

	def compose(self) -> ComposeResult:
		with Container(id="plug_dialog"):
			yield Label(self._title, classes="dialog_title")
			with Horizontal(id="button_container"):
				yield Button("Cancel", variant="default", id="cancel_btn")

	def on_mount(self) -> None:
		self.set_interval(1, self._poll)

	def _poll(self) -> None:
		if self._blockdevs.get_new():
			sleep(2)
			if new_devs := self._blockdevs.get_new():
				self.dismiss(new_devs)

	def on_button_pressed(self, event: Button.Pressed) -> None:
		self.dismiss(None)

class SelectSourceDialog(ModalScreen):
	"""Modal dialog to select source from given list"""

	CSS_PATH = "styles.tcss"

	def __init__(self, devs: dict[Path, dict]):
		super().__init__()
		self._devs = devs

	def compose(self) -> ComposeResult:
		with Container(id="source_dialog"):
			yield Label("Select source to create EWF image from", classes="dialog_title")
			for n, (dev, infos) in enumerate(self._devs.items()):
				label = f"{dev} ({infos['type']})\n{infos['size']}"
				for key in ("fstype", "label", "vendor", "model"):
					if infos[key]:
						label += f", {infos[key]}"
				yield Button(label, variant="primary", id=f"path_{n}_btn", classes="full_row")
			yield Button("Cancel", variant="default", id="cancel_btn", classes="full_row")

	def on_button_pressed(self, event: Button.Pressed) -> None:
		try:
			devs = list(self._devs.keys())
			self.dismiss(devs[int(event.button.id.split('_')[1])])
		except:
			self.dismiss(None)

class SelectDestinationDialog(SelectSourceDialog):
	"""Modal dialog to select destination from given list"""

	CSS_PATH = "styles.tcss"

	def compose(self) -> ComposeResult:
		with Container(id="destination_dialog"):
			yield Label("Select destination partition/volume to write EWF image", classes="dialog_title")
			yield Label("WARNING: Selected partition will be mounted!", classes="warning_label")
			for n, path in enumerate(self._devs.keys()):
				yield Button(f"{path}", variant="warning", id=f"path_{n}_btn", classes="full_row")
			yield Button("Cancel", variant="default", id="cancel_btn")

class EWFImagerDialog(ModalScreen):
	"""Modal dialog for EWF Imager parameters"""

	CSS_PATH = "styles.tcss"

	def __init__(self, source: Path | str | None, destination: Path | None, config: Config, settings: Settings, params: dict, coreutils: CoreUtils):
		super().__init__()
		self._config = config
		self._settings = settings
		self._params = params
		self._cu = coreutils
		ds = config.default_settings
		self._source = f"{source}".strip() if source else ""
		self._destination = (
			f"{destination}" if destination
			else getattr(settings, "destination", None) or getattr(ds, "destination", "") or f"{Path.home()}"
		)
		self._defaults = {
			"examiner_name": getattr(settings, "examiner_name", None) or getattr(ds, "examiner_name", "") or __user__.upper(),
			"notes": getattr(settings, "notes", None) or getattr(ds, "notes", ""),
			"segment_size": getattr(settings, "segment_size", None) or getattr(ds, "segment_size", ""),
			"verify": getattr(settings, "verify", getattr(ds, "verify", True)),
		}

	def on_mount(self) -> None:
		if self._source:
			self.query_one("#source", Input).value = self._source

	def compose(self) -> ComposeResult:
		with Container(id="ewfimager_dialog"):
			yield Label("EWF Imager Parameters", classes="dialog_title")
			with Horizontal(classes="input_row"):
				yield Label("Source:")
				yield Input(placeholder="Leave empty to plug in source drive", id="source")
			with Horizontal(classes="input_row"):
				yield Label("Destination:")
				yield Input(placeholder="Leave empty to plug in destination drive", value=self._destination, id="destination")
			with Horizontal(classes="input_row"):
				yield Label("Case Number:")
				yield Input(placeholder="Case number (required)", id="case_number")
			with Horizontal(classes="input_row"):
				yield Label("Evidence Number:")
				yield Input(placeholder="Evidence number (required)", id="evidence_number")
			with Horizontal(classes="input_row"):
				yield Label("Description:")
				yield Input(placeholder="Description of the source (required)", id="description")
			with Horizontal(classes="input_row"):
				yield Label("Examiner Name:")
				yield Input(placeholder="Put your name or ID here"
					+ (f"e.g.: {self._config.default_settings.examiner_name}" if self._config.default_settings.examiner_name else ""),
					value=self._defaults["examiner_name"], id="examiner_name")
			with Horizontal(classes="input_row"):
				yield Label("Notes:")
				yield Input(placeholder=f"E.g.: {self._config.default_settings.notes}",
					value=self._defaults["notes"], id="notes")
			with Horizontal(classes="input_row"):
				yield Label("Segment Size:")
				yield Input(placeholder=f"E.g.: {self._config.default_settings.segment_size}",
					value=self._defaults["segment_size"], id="segment_size")
			with Horizontal(classes="input_row"):
				yield Label("Media Type:")
				yield Select([("fixed", "fixed"), ("removable", "removable"), ("optical", "optical"), ("memory", "memory")],
					value="fixed", id="media_type")
			with Horizontal(classes="input_row"):
				yield Label("Media Flags:")
				yield Select([("auto", "auto"), ("physical", "physical"), ("logical", "logical")], value="auto", id="media_flags")
			with Horizontal(classes="input_row"):
				yield Label("Additional Parameters:")
				yield Input(placeholder="Run 'python ewfimager -h' to learn about", id="add_parameters")
			with Horizontal(classes="input_row"):
				yield Label("")
				yield Checkbox("Verify after acquisition", self._defaults["verify"], id="verify")
			with Horizontal(id="button_container"):
				yield Button("Start", variant="primary", id="start_btn")
				yield Button("Cancel", variant="default", id="cancel_btn")

	def on_button_pressed(self, event: Button.Pressed) -> None:
		if event.button.id == "start_btn":
			if source := self.query_one("#source", Input).value.strip():
				self._params["source"] = Path(source)
				self._params["source"] = Path(source)
			else:
				self._params["source"] = None
			if destination := self.query_one("#destination", Input).value.strip():
				self._params["destination"] = Path(destination)
			else:
				self._params["destination"] = None

			if case_number := self.query_one("#case_number", Input).value.strip():
				self._params["case_number"] = case_number
			else:
				return
			if evidence_number := self.query_one("#evidence_number", Input).value.strip():
				self._params["evidence_number"] = evidence_number
			else:
				return
			if description := self.query_one("#description", Input).value.strip():
				self._params["description"] = description
			else:
				return
			if media_type := self.query_one("#media_type", Select).value.strip():
				self._params["media_type"] = media_type
			else:
				return
			if media_flags := self.query_one("#media_flags", Select).value.strip():
				self._params["media_flags"] = media_flags
			else:
				return
			if add_parameters := self.query_one("#add_parameters", Input).value.strip():
				self._params["add_parameters"] = sh_split(add_parameters)
			else:
				self._params["add_parameters"] = None
			if not self._params["source"]:
				self.wait_plugged_source()
				return
			if not self._params["destination"]:
				self.wait_plugged_destination()
				return
			self.finish()
		else:
			self.dismiss(False)

	def wait_plugged_source(self) -> None:
		self.app.push_screen(PlugInDialog("Please plug in the source device!"), self.select_plugged_source)

	def select_plugged_source(self, new_blockdevs: list[Path | str, ...] | None) -> None:
		if new_blockdevs:
			self.app.push_screen(SelectSourceDialog(new_blockdevs), self.handle_plugged_source)

	def handle_plugged_source(self, selected_blockdev: Path | str | None) -> None:
		if not selected_blockdev:
			return
		self._params["source"] = Path(selected_blockdev)
		if dest := self.query_one("#destination", Input).value.strip():
			self._params["destination"] = Path(dest)
		if not self._params.get("destination"):
			self.wait_plugged_destination()
			return
		self.finish()

	def wait_plugged_destination(self) -> None:
		self.app.push_screen(PlugInDialog("Please plug in the destination device!"), self.select_plugged_destination)

	def select_plugged_destination(self, new_blockdevs: list[Path | str, ...] | None) -> None:
		if new_blockdevs:
			self.app.push_screen(SelectDestinationDialog(new_blockdevs), self.handle_plugged_destination)

	def handle_plugged_destination(self, selected_blockdev: Path | None) -> None:
		if selected_blockdev:
			self._params["destination"] = Path(selected_blockdev)
			self.finish()

	def finish(self) -> None:
		self._settings.destination = self._params["destination"]
		self._settings.verify = self._params["verify"] = self.query_one("#verify", Checkbox).value
		self._settings.examiner_name = self.query_one("#examiner_name", Input).value
		self._settings.notes = self.query_one("#notes", Input).value
		self._settings.segment_size = self.query_one("#segment_size", Input).value
		self.dismiss(True)

class ReadOnlyMountDialog(ModalScreen):
	"""Modal dialog asking to mount a read-only block device read-write."""

	CSS_PATH = "styles.tcss"

	def __init__(self, dev: Path | str):
		super().__init__()
		self._dev = dev

	def compose(self) -> ComposeResult:
		with Container(id="ro_mount_dialog"):
			yield Label(f"Device {self._dev} is currently read-only", classes="dialog_title")
			yield Label(
				"CAUTION: Continuing will mount with read-write access and may set the target device and parent to rw!",
				classes="warning_label",
			)
			with Horizontal(id="button_container"):
				yield Button("Continue", variant="warning", id="continue_btn")
				yield Button("Cancel", variant="default", id="cancel_btn")

	def on_button_pressed(self, event: Button.Pressed) -> None:
		self.dismiss(event.button.id == "continue_btn")

class UmountDialog(ModalScreen):
	"""Modal dialog that asks to un-mount target device"""

	CSS_PATH = "styles.tcss"

	def __init__(self, dev):
		super().__init__()
		self._dev = dev

	def compose(self) -> ComposeResult:
		with Container(id="umount_dialog"):
			yield Label(f"Un-mount / umount {self._dev}?", classes="dialog_title")
			with Horizontal(id="button_container"):
				yield Button("Un-mount", variant="primary", id="umount_btn")
				yield Button("Cancel", variant="default", id="cancel_btn")

	def on_button_pressed(self, event: Button.Pressed) -> None:
		self.dismiss(event.button.id == "umount_btn")


class UnmountingInfoDialog(ModalScreen):
	"""Non-interactive dialog shown while unmount runs in the background."""

	CSS_PATH = "styles.tcss"

	def __init__(self, dev: Path | str):
		super().__init__()
		self._dev = dev

	def compose(self) -> ComposeResult:
		with Container(id="umount_progress_dialog"):
			yield Label(f"Unmounting {self._dev}…", classes="dialog_title")
			yield Static("Please wait.", id="umount_progress_hint")
