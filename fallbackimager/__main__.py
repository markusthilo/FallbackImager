#!/usr/bin/env python3
# -*- coding: utf-8 -*-

__app_name__ = "FallbackImager"
__author__ = "Markus Thilo"
__version__ = "0.7.0_2026-03-20"
__license__ = "GPL-3"
__email__ = "markus.thilo@proton.me"
__status__ = "Testing"
__description__ = "TUI for libewf"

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
	
	def __init__(self, sources: list[Path], destination: Path, settings: Settings):
		super().__init__()
		self._sources = sh_join(sources)
		self._destination = f"{destination}"
		self._settings = settings
	
	def compose(self) -> ComposeResult:
		with Container(id="dialog"):
			yield Label("EWF Imager Parameters", id="dialog_title")
			with Horizontal(classes="input_row"):
				yield Label("Source:")
				yield Input(value=self._sources, id="source")
			with Horizontal(classes="input_row"):
				yield Label("Destination:")
				yield Input(value=self._destination, id="destination")
			with Horizontal(classes="input_row"):
				yield Label("Case Number:")
				yield Input(placeholder="Case number", id="case_number")
			with Horizontal(classes="input_row"):
				yield Label("Evidence Number:")
				yield Input(placeholder="Evidence number", id="evidence_number")
			with Horizontal(classes="input_row"):
				yield Label("Description:")
				yield Input(placeholder="Description", id="description")
			with Horizontal(classes="input_row"):
				yield Label("Examiner Name:")
				yield Input(value=self._settings.examiner_name, id="examiner_name")
			with Horizontal(classes="input_row"):
				yield Label("Notes:")
				yield Input(value=self._settings.notes, id="notes")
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
			if (
				not params["case_number"]
				or not params["evidence_number"]
				or not params["description"]
				or not params["examiner_name"]
			):
				return
			self.dismiss(params)
		else:
			self.dismiss(None)

class PasswordDialog(ModalScreen):
	"""Modal dialog for password input"""
	
	CSS = """
	PasswordDialog {
		align: center middle;
	}
	
	#dialog {
		width: 50;
		height: 11;
		border: thick $primary;
		background: $surface;
		padding: 1 2;
	}
	
	#password_input {
		margin: 1 0;
	}
	
	#button_container {
		align: center middle;
		height: 3;
	}
	"""
	
	def compose(self) -> ComposeResult:
		with Container(id="dialog"):
			yield Label("Enter sudo password:")
			yield Input(placeholder="Password", password=True, id="password_input")
			with Horizontal(id="button_container"):
				yield Button("OK", variant="primary", id="ok_btn")
				yield Button("Cancel", variant="default", id="cancel_btn")
	
	def on_button_pressed(self, event: Button.Pressed) -> None:
		if event.button.id == "ok_btn":
			password = self.query_one("#password_input", Input).value
			self.dismiss(password)
		else:
			self.dismiss(None)
	
	def on_input_submitted(self, event: Input.Submitted) -> None:
		self.dismiss(event.value)


class SelectableDirectoryTree(DirectoryTree):
	"""DirectoryTree with file selection capability"""
	
	def __init__(self, *args, **kwargs):
		super().__init__(*args, **kwargs)
		self.selected_files = set()
	
	def render_label(self, node, base_style, style):
		"""Override to add visual indicator for selected files"""
		label = super().render_label(node, base_style, style)
		if node.data and str(node.data.path) in self.selected_files:
			label.stylize("bold reverse")
		return label
	
	def on_tree_node_expanded(self, event) -> None:
		"""Reload tree when a node is expanded"""
		event.stop()
	
	def on_key(self, event) -> None:
		"""Handle space key for selection"""
		if event.key == "space":
			if self.cursor_node and self.cursor_node.data:
				path = self.cursor_node.data.path
				if not path.is_dir():
					file_path = str(path)
					if file_path in self.selected_files:
						self.selected_files.remove(file_path)
					else:
						self.selected_files.add(file_path)
					self.cursor_node.refresh()
					event.prevent_default()
					event.stop()

class FallbackImagerTUI(App):
	"""FallbackImager Terminal User Interface using Textual"""

	def __init__(self, config: Config | None = None):
		self._config = config if config else Config()
		self._settings = Settings()
		self._cu = None
		self._blckd = None
		self._password_attempts = 0
		try:	# try to load themes from config file, load fallback if necessary
			if self._settings.theme not in self._config.tui.available_themes:
				raise KeyError
		except:
			self._config.fallback()
			try:
				if self._settings.theme not in self._config.tui.available_themes:
					raise KeyError
			except:
				self._config.tui.available_themes = [self._settings.theme]
		super().__init__()
		self.theme = self._settings.theme
	
	CSS = """
	Screen {
		layout: vertical;
	}
	
	#panels {
		height: 60%;
		layout: horizontal;
	}
	
	#left_panel, #right_panel {
		width: 50%;
		border: solid $primary;
	}
	
	.panel_header {
		height: 1;
		background: $primary;
		color: $text;
		text-align: center;
		text-style: bold;
	}
	
	#log_panel {
		height: 30%;
		border: solid $secondary;
	}
	
	#button_panel {
		height: 10%;
		layout: horizontal;
		align: center middle;
	}
	
	#theme_select {
		width: 30;
		margin: 0 1;
	}
	
	#writeblock_checkbox {
		margin: 0 1;
	}
	
	Button {
		margin: 0 1;
	}
	
	.selected {
		background: $accent;
	}
	"""
	
	BINDINGS = [
		Binding("q", "quit", "Quit"),
		Binding("tab", "switch_panel", "Switch Panel"),
		Binding("g", "get_selected", "Get Selected"),
		Binding("t", "toggle_theme", "Theme"),
		Binding("r", "refresh_trees", "Refresh"),
	]

	def compose(self) -> ComposeResult:
		with Horizontal(id="panels"):
			with Vertical(id="left_panel"):
				yield Static("Source", classes="panel_header")
				yield SelectableDirectoryTree("/", id="left_tree")
			with Vertical(id="right_panel"):
				yield Static("Image", classes="panel_header")
				yield DirectoryTree("/", id="right_tree")
		
		with Vertical(id="log_panel"):
			yield Log(id="log")
		
		with Horizontal(id="button_panel"):
			yield Select([(theme, theme) for theme in self._config.tui.available_themes], value=self._settings.theme, id="theme_select")
			yield Checkbox("Write Block", value=self._settings.writeblock, id="writeblock_checkbox")
			yield Button("EWFImager", id="btn_ewfimager", variant="primary")
			yield Button("EWFInspector", id="btn_ewfinspector")
			yield Button("Wiper", id="btn_wiper")
			yield Button("Quit", id="btn_quit", variant="error")
		
		yield Footer()
	
	def on_mount(self) -> None:
		log = self.query_one("#log", Log)
		log.write_line("FallbackImager TUI started")
		for node in self.query_one("#right_tree", DirectoryTree).root.children:
			if node.data and str(node.data.path) == "/home":
				node.expand()
				break
		if CoreUtils.i_am_root() or CoreUtils.no_pw_sudo():
			try:
				self._cu = CoreUtils()
				log.write_line("CoreUtils initialized without password")
				self._init_blckd(log)
			except Exception as e:
				log.write_line(f"Error: {e}")
				self.exit()
		else:
			self.push_screen(PasswordDialog(), self.handle_password)

	def _init_blckd(self, log: Log) -> None:
		"""Initialize BlckD after CoreUtils is ready"""
		log.write_line("Initializing BlckD...")
		self._blckd = BlckD(self._cu)
		log.write_line("BlckD initialized")
		log.write_line(f"Write block status: {self._blckd.is_alive()}")
		log.write_line(f"Write block in settings: {self._settings.writeblock}")
		if self._settings.writeblock:
			self._blckd.start()
			log.write_line("Write blocking enabled on startup from settings")

	def handle_ewfimager(self, params: dict | None) -> None:
		log = self.query_one("#log", Log)
		if not params:
			log.write_line("EWF Imager cancelled")
			return
		
		#left_tree = self.query_one("#left_tree", SelectableDirectoryTree)
		#sources = [Path(f) for f in left_tree.selected_files]
		#right_tree = self.query_one("#right_tree", DirectoryTree)
		#destination = right_tree.cursor_node.data.path
		#if not destination.is_dir():
		#	destination = destination.parent
		
		sources = sh_split(params["source"])

		log.write_line(f"Starting EWF acquisition...")
		log.write_line(f"Sources: {sources}")
		#log.write_line(f"Destination: {destination}")
		
		log.write_line(f"DEBUG: --- stop here ---")
		return

		try:
			imager = EWFImager(
				sources=sources,
				destination_dir=destination,
				case_number=params["case_number"],
				evidence_number=params["evidence_number"],
				description=params["description"],
				examiner_name=params["examiner_name"],
				media_type=params["media_type"],
				config=self._config,
				settings=self._settings,
				coreutils=self._cu,
				echo=log.write_line
			)
			imager.stdout = []
			imager.start_log()
			imager.ewfacquire()
			if params["verify"]:
				imager.ewfverify()
			imager.close_log()
			imager.infos.write()
			log.write_line("EWF acquisition completed")
		except Exception as e:
			log.write_line(f"Error during EWF acquisition: {e}")

	def handle_password(self, password: str | None) -> None:
		log = self.query_one("#log", Log)
		if password:
			try:
				self._cu = CoreUtils(password)
				log.write_line("CoreUtils initialized with password")
				self._init_blckd(log)
				return
			except Exception as e:
				log.write_line(f"Error: {e}")
				self._password_attempts += 1
		else:
			log.write_line("No password provided")
			self._password_attempts += 1
		
		if self._password_attempts < 3:
			self.push_screen(PasswordDialog(), self.handle_password)
		else:
			log.write_line("Failed to initialize CoreUtils after 3 attempts")
			self.exit()
	
	def on_button_pressed(self, event: Button.Pressed) -> None:
		log = self.query_one("#log", Log)
		if event.button.id == "btn_quit":	### QUIT
			self.exit()
		destination = self.query_one("#right_tree", DirectoryTree).cursor_node.data.path
		if not destination or destination == Path("/"):
			destination = Path.home()
		if event.button.id == "btn_ewfimager":	### Launch EWFIMager
			sources = self.query_one("#left_tree", SelectableDirectoryTree).selected_files
			if not sources:
				sources = ["/dev/"]
			self.push_screen(EWFImagerDialog(sources, destination, self._settings), self.handle_ewfimager)
		else:
			log.write_line(f"Button pressed: {event.button.label}")
	
	def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
		if event.checkbox.id == "writeblock_checkbox":
			log = self.query_one("#log", Log)
			if self._blckd.is_alive():
				self._blckd.stop()
				log.write_line("Write blocking disabled")
			else:
				self._blckd.start()
				log.write_line("Write blocking enabled")
			# Update checkbox state based on actual status
			self.set_timer(0.1, lambda: self.update_writeblock_state())
	
	def update_writeblock_state(self) -> None:
		checkbox = self.query_one("#writeblock_checkbox", Checkbox)
		if self._blckd.is_alive() != checkbox.value:
			checkbox.value = self._blckd.is_alive()
	
	def on_select_changed(self, event: Select.Changed) -> None:
		if event.select.id == "theme_select":
			self.theme = str(event.value)
			self._settings.theme = str(event.value)
			log = self.query_one("#log", Log)
			log.write_line(f"Theme changed to: {event.value}")
	
	def action_toggle_theme(self) -> None:
		current_idx = self._config.tui.available_themes.index(self._settings.theme)
		next_idx = (current_idx + 1) % len(self._config.tui.available_themes)
		self.theme = self._config.tui.available_themes[next_idx]
		self._settings.theme = self._config.tui.available_themes[next_idx]
		self.query_one("#theme_select", Select).value = self._settings.theme
		log = self.query_one("#log", Log)
		log.write_line(f"Theme changed to: {self._settings.theme}")
	
	def action_refresh_trees(self) -> None:
		"""Refresh both directory trees"""
		self.query_one("#left_tree", SelectableDirectoryTree).reload()
		self.query_one("#right_tree", DirectoryTree).reload()
		log = self.query_one("#log", Log)
		log.write_line("Directory trees refreshed")

	def action_get_selected(self) -> None:
		left_tree = self.query_one("#left_tree", SelectableDirectoryTree)
		log = self.query_one("#log", Log)
		log.write_line(f"Selected files: {len(left_tree.selected_files)}")
		for file_path in sorted(left_tree.selected_files):
			log.write_line(f"  {file_path}")
	
	def action_switch_panel(self) -> None:
		if self.focused:
			if self.focused.id == "left_tree":
				self.query_one("#right_tree").focus()
			else:
				self.query_one("#left_tree").focus()
	
	def on_unmount(self) -> None:
		self._settings.writeblock = self._blckd and self._blckd.is_alive()
		if self._settings.writeblock:
			self._blckd.stop()
		if path := self._settings.save():
			print(f'Saved settings to {path} on unmounting TUI')
		self._settings.save()

if __name__ == "__main__":	# start here
	arg_parser = ArgumentParser(description=__description__)
	arg_parser.add_argument('-c', '--config', type=Path,
			help='Path to config file', metavar='FILE'
	)
	args = arg_parser.parse_args()
	app = FallbackImagerTUI(Config(args.config))
	app.run()
