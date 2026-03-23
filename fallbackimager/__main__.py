#!/usr/bin/env python3
# -*- coding: utf-8 -*-

__app_name__ = "FallbackImager"
__author__ = "Markus Thilo"
__version__ = "0.7.0_2026-03-22"
__license__ = "GPL-3"
__email__ = "markus.thilo@proton.me"
__status__ = "Testing"
__description__ = "TUI for libewf"

from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical, Container
from textual.widgets import DirectoryTree, Log, Button, Footer, Input, Label, Static, Select, Checkbox
from textual.binding import Binding
from textual.screen import ModalScreen
from argparse import ArgumentParser
from pathlib import Path
from tui.ewfimager_tui import EWFImagerDialog
from tui.ewfinspector_tui import EWFInspectorDialog
from utils import CoreUtils, Mount
from utils.config import Config
from utils.settings import Settings
from utils.interfaces import BlckD
from utils.ewf import EWFImager, EWFInspector

class PasswordDialog(ModalScreen):
	"""Modal dialog for password input"""

	CSS_PATH = "tui/styles.tcss" 

	def compose(self) -> ComposeResult:
		with Container(id="password_dialog"):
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

	CSS_PATH = "tui/styles.tcss"

	BINDINGS = [
		Binding("q", "quit", "Quit"),
		Binding("tab", "switch_panel", "Switch Panel"),
		Binding("g", "get_selected", "Get Selected"),
		Binding("t", "toggle_theme", "Theme"),
		Binding("r", "refresh_trees", "Refresh"),
	]

	def __init__(self, config: Config | None = None):
		self._config = config if config else Config()
		self._settings = Settings()
		self._params = dict()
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
			yield Button("EWFImager", id="btn_ewfimager")
			yield Button("EWFInspector", id="btn_ewfinspector")
			yield Button("Wiper", id="btn_wiper")
			yield Button("Quit", id="btn_quit")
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
				log.write_line(f"{type(e).__name__}: {e}")
				self.exit()
		else:
			self.push_screen(PasswordDialog(), self.handle_password)

	def _init_blckd(self, log: Log) -> None:
		log.write_line("Initializing BlckD...")
		self._blckd = BlckD(self._cu)
		if self._blckd.is_available():
			log.write_line("BlckD initialized")
			log.write_line(f"Write block status: {self._blckd.is_alive()}")
			log.write_line(f"Write block in settings: {self._settings.writeblock}")
			if self._settings.writeblock:
				self._blckd.start()
				log.write_line("Write blocking enabled on startup from settings")
		else:
			log.write_line("Failed to initialize write blocker - BlckD is not available!")

	def handle_password(self, password: str | None) -> None:
		log = self.query_one("#log", Log)
		if password:
			try:
				self._cu = CoreUtils(password)
				log.write_line("CoreUtils initialized with password")
				self._init_blckd(log)
				return
			except Exception as e:
				log.write_line(f"{type(e).__name__}: {e}")
				self._password_attempts += 1
		else:
			log.write_line("No password provided")
			self._password_attempts += 1
		
		if self._password_attempts < 3:
			self.push_screen(PasswordDialog(), self.handle_password)
		else:
			log.write_line("Error: failed to initialize CoreUtils after 3 attempts")
			self.exit()

	def run_ewfimager(self, execute: bool) -> None:
		if not execute:
			return
		log = self.query_one("#log", Log)
		### DEBUG ###
		#log.write_line("DEBUG: run_ewfimager")
		#log.write_line(str(self._params))
		#log.write_line(str(self._settings.__dict__))
		#return
		#############
		mount = None
		if self._params["destination"].is_block_device():
			try:
				mount = Mount(self._params["destination"], self._cu, rw="force")
			except Exception as e:
				log.write_line(f"{type(e).__name__}: {e}")
				return
			self._params["destination"] = mount.mnt

		log.write_line(str(self._params))
		log.write_line(str(self._settings.__dict__))

		imager = EWFImager(
			self._params["sources"],
			self._params["destination"],
			self._params["case_number"],
			self._params["evidence_number"],
			self._params["description"],
			media_type = self._params["media_type"],
			media_flags = self._params["media_flags"],
			add_options = self._params["add_parameters"],
			config = self._config,
			settings = self._settings,
			coreutils = self._cu,
			echo = log.write_line
		)
		try:
			imager.start_log()
			imager.ewfacquire()
		except Exception as e:
			log.write_line(f"{type(e).__name__}: {e}")
		if self._params["verify"]:
			try:
				imager.ewfverify()
			except Exception as e:
				log.write_line(f"{type(e).__name__}: {e}")
		imager.close_log()
		imager.infos.write()

	def run_ewfinspector(self, execute: bool) -> None:
		if not execute:
			return
		log = self.query_one("#log", Log)
		### DEBUG ###
		#log.write_line("DEBUG: run_ewfinspector")
		#log.write_line(str(self._params))
		#log.write_line(str(self._settings.__dict__))
		#return
		#############
		inspector = EWFInspector(
			self._params["target"],
			log = self._params["log"],
			config = self._config,
			echo = log.write_line
		)
		try:
			inspector.start_log()
			inspector.ewfinfo()
		except Exception as e:
			log.write_line(f"{type(e).__name__}: {e}")
		try:
			inspector.ewfverify()
		except Exceptions as e:
			inspector.log(f"{type(e).__name__}: {e}")
		inspector.close_log()

	def on_button_pressed(self, event: Button.Pressed) -> None:
		log = self.query_one("#log", Log)
		if event.button.id == "btn_quit":	### QUIT
			self.exit()
		destination = self.query_one("#right_tree", DirectoryTree).cursor_node.data.path
		if destination and (
			destination in (	# only subdirs are valid
				Path("/"),
				Path("/dev"),
				Path("/media"),
				Path("/root"),
				Path("/run"),
				Path("/srv"),
				Path("/tmp"),
				Path("/var")
			)	# forbidden trees
			or destination.is_relative_to(Path("/bin"))
			or destination.is_relative_to(Path("/boot"))
			or destination.is_relative_to(Path("/etc"))
			or destination.is_relative_to(Path("/lib"))
			or destination.is_relative_to(Path("/lib64"))
			or destination.is_relative_to(Path("/opt"))
			or destination.is_relative_to(Path("/proc"))
			or destination.is_relative_to(Path("/sbin"))
			or destination.is_relative_to(Path("/sys"))
			or destination.is_relative_to(Path("/usr"))
		):
			destination = None
		sources = self.query_one("#left_tree", SelectableDirectoryTree).selected_files
		if event.button.id == "btn_ewfimager":	### Launch EWFImager
			self.push_screen(
				EWFImagerDialog(sources, destination, self._settings, self._params, self._cu),
				self.run_ewfimager
			)
		elif event.button.id == "btn_ewfinspector":	### Launch EWFInspector
			self.push_screen(EWFInspectorDialog(sources, destination, self._params),
				self.run_ewfinspector
			)
		else:
			log.write_line(f"Button pressed: {event.button.label}")
	
	def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
		if event.checkbox.id == "writeblock_checkbox":
			log = self.query_one("#log", Log)
			if self._blckd.is_alive():
				self._blckd.stop()
				log.write_line("Write blocking disabled")
			elif self._blckd.is_available():
				self._blckd.start()
				log.write_line("Write blocking enabled")
			self.set_timer(0.1, lambda: self.update_writeblock_state()) # update checkbox state
	
	def update_writeblock_state(self) -> None:
		checkbox = self.query_one("#writeblock_checkbox", Checkbox)
		if self._blckd.is_alive() != checkbox.value:
			self._settings.writeblock = checkbox.value = self._blckd.is_alive()
	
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
