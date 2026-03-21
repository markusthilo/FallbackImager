#!/usr/bin/env python3
# -*- coding: utf-8 -*-


from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical, Container
from textual.widgets import DirectoryTree, Log, Button, Footer, Input, Label, Static, ListView, ListItem, Select, Checkbox
from textual.binding import Binding
from textual.screen import ModalScreen
from argparse import ArgumentParser
from pathlib import Path
from shlex import join as sh_join, split as sh_split
from utils import CoreUtils
from utils.config import Config
from utils.settings import Settings
from utils.interfaces import BlckD
from utils.ewf import EWFImager

class EWFImagerDialog(ModalScreen):
	"""Modal dialog for EWF Imager parameters"""
	
	CSS = """
	EWFImagerDialog {
		align: center middle;
	}
	
	#dialog {
		width: 100;
		height: auto;
		border: thick $primary;
		background: $surface;
		padding: 1 2;
	}
	
	#dialog_title {
		text-align: center;
		text-style: bold;
		margin: 0 0 1 0;
	}
	
	.input_row {
		height: 3;
		margin: 0 0 0 0;
		align: left middle;
	}
	
	.input_row Label {
		width: 24;
		height: 3;
		text-align: right;
		padding: 0 1 0 0;
		content-align: right middle;
	}
	
	.input_row Input, .input_row Select {
		width: 1fr;
	}
	
	#button_container {
		align: center middle;
		height: 3;
		margin: 1 0 0 0;
	}
	"""
	
	def __init__(self, sources: list[Path], destination: Path | None, settings: Settings, coreutils: CoreUtils):
		super().__init__()
		self._sources = sh_join(sources)
		self._destination = f"{destination}" if destination else ""
		self._settings = settings
	
	def compose(self) -> ComposeResult:
		with Container(id="dialog"):
			yield Label("EWF Imager Parameters", id="dialog_title")
			with Horizontal(classes="input_row"):
				yield Label("Source:")
				yield Input(placeholder="Leave empty to plug in source drive", value=self._sources, id="source")
			with Horizontal(classes="input_row"):
				yield Label("Destination:")
				yield Input(placeholder="Leave empty to plug in destination drive", value=self._destination, id="destination")
			with Horizontal(classes="input_row"):
				yield Label("Case Number:")
				yield Input(placeholder="Case number", id="case_number")
			with Horizontal(classes="input_row"):
				yield Label("Evidence Number:")
				yield Input(placeholder="Evidence number", id="evidence_number")
			with Horizontal(classes="input_row"):
				yield Label("Description:")
				yield Input(placeholder="Description of the source", id="description")
			with Horizontal(classes="input_row"):
				yield Label("Examiner Name:")
				yield Input(placeholder="Put your name or ID here", value=self._settings.examiner_name, id="examiner_name")
			with Horizontal(classes="input_row"):
				yield Label("Notes:")
				yield Input(placeholder="E.g. used devices, writeblocker etc.", value=self._settings.notes, id="notes")
			with Horizontal(classes="input_row"):
				yield Label("Segment Size:")
				yield Input(value=self._settings.segment_size, id="segment_size")
			with Horizontal(classes="input_row"):
				yield Label("Media Type:")
				yield Select([("fixed", "fixed"), ("removable", "removable"), ("optical", "optical"), ("memory", "memory")],
					value="fixed", id="media_type")
			with Horizontal(classes="input_row"):
				yield Label("Media Flags:")
				yield Select([("auto", "auto"), ("physical", "physical"), ("logical", "logical")], value="auto", id="media_flags")
			with Horizontal(classes="input_row"):
				yield Label("Additional Parameters:")
				yield Input(placeholder="Run 'ewfacquire -h' to leran about", id="add_parameters")
			with Horizontal(classes="input_row"):
				yield Label("")
				yield Checkbox("Verify after acquisition", id="verify")
			with Horizontal(id="button_container"):
				yield Button("Start", variant="primary", id="start_btn")
				yield Button("Cancel", variant="default", id="cancel_btn")
	
	def on_button_pressed(self, event: Button.Pressed) -> None:
		if event.button.id == "start_btn":
			params = {
				"source": self.query_one("#source", Input).value,
				"destination": self.query_one("#destination", Input).value,
				"case_number": self.query_one("#case_number", Input).value,
				"evidence_number": self.query_one("#evidence_number", Input).value,
				"description": self.query_one("#description", Input).value,
				"examiner_name": self.query_one("#examiner_name", Input).value,
				"notes": self.query_one("#notes", Input).value,
				"segment_size": self.query_one("#segment_size", Input).value,
				"media_type": self.query_one("#media_type", Select).value,
				"media_flags": self.query_one("#media_flags", Select).value,
				"add_parameters": self.query_one("#add_parameters", Input).value,
				"verify": self.query_one("#verify", Checkbox).value
			}
			#if (
			#	not params["case_number"]
			#	or not params["evidence_number"]
			#	or not params["description"]
			#	or not params["examiner_name"]
			#):
			#	return

		if params['source']:
			sources = [Path(src) for src in sh_split(params["source"])]
			self._finish_ewfimager(params, sources)
		else:
			self.push_screen(
				PlugInDialog("Please plug in the source device,\nthen press OK."),
				lambda ok: self._finish_ewfimager(params, None) if ok else log.write_line("EWF Imager cancelled")
			)
			return

		if True:
			self.dismiss(params)
		else:
			self.dismiss(None)

class PlugInDialog(ModalScreen):
	"""Modal dialog asking user to plug in a device"""

	CSS = """
	PlugInDialog {
		align: center middle;
	}
	#dialog {
		width: 50;
		height: 11;
		border: thick $warning;
		background: $surface;
		padding: 1 2;
	}
	#plug_label {
		text-align: center;
		margin: 0 0 1 0;
	}
	#button_container {
		align: center middle;
		height: 3;
	}
	"""

	def __init__(self, message: str):
		super().__init__()
		self._message = message

	def compose(self) -> ComposeResult:
		with Container(id="dialog"):
			yield Label(self._message, id="plug_label")
			with Horizontal(id="button_container"):
				yield Button("OK", variant="primary", id="ok_btn")
				yield Button("Cancel", variant="default", id="cancel_btn")

	def on_button_pressed(self, event: Button.Pressed) -> None:
		self.dismiss(event.button.id == "ok_btn")

