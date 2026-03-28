#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from textual.app import ComposeResult
from textual.containers import Horizontal, Container
from textual.widgets import Button, Input, Label
from textual.screen import ModalScreen
from pathlib import Path

class EWFInspectorDialog(ModalScreen):
	"""Modal dialog for EWF Inspector parameters"""

	CSS_PATH = "styles.tcss"

	def __init__(self, sources: list[Path | str, ...], destination: Path | None, params: dict):
		super().__init__()
		self._params = params
		if sources:
			self._target = sorted(list(sources))[0]
			self._log = f"{destination}" if destination else ""
		elif destination:
			if destination.is_file() and destination.suffix.lower() == ".e01":
				self._target = f"{destination}"
				self._log = f"{destination.with_suffix(f".ewfinspector.txt")}"
			else:
				self._target = f"{destination.parent}"
				self._log = f"{destination}"
		else:
			self._target = ""
			self._log = ""

	def compose(self) -> ComposeResult:
		with Container(id="ewfinspector_dialog"):
			yield Label("EWF Inspector Parameters", classes="dialog_title")
			with Horizontal(classes="input_row"):
				yield Label("Image file:")
				yield Input(placeholder="EWF file to verify (required)", value=self._target, id="target")
			with Horizontal(classes="input_row"):
				yield Label("Log file:")
				yield Input(placeholder="File to store verification log (optional)", value=self._log, id="log")
			with Horizontal(id="button_container"):
				yield Button("Start", variant="primary", id="start_btn")
				yield Button("Cancel", variant="default", id="cancel_btn")

	def on_button_pressed(self, event: Button.Pressed) -> None:
		if event.button.id == "start_btn":
			if target := self.query_one("#target", Input).value:
				self._params["target"] = Path(target)
			else:
				return
			if self._params["target"].is_dir():
				return
			log = self.query_one("#log", Input).value
			self._params["log"] = Path(log) if log else None
			self.dismiss(True)
		else:
			self.dismiss(False)
