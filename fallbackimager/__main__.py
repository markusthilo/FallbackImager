#!/usr/bin/env python3
# -*- coding: utf-8 -*-

__app_name__ = "FallbackImager"
__author__ = "Markus Thilo"
__version__ = "0.7.0_2026-03-01"
__license__ = "GPL-3"
__email__ = "markus.thilo@proton.me"
__status__ = "Testing"
__description__ = "TUI for libewf"


from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical, Container
from textual.widgets import DirectoryTree, Log, Button, Footer, Input, Label, Static, ListView, ListItem, Select
from textual.binding import Binding
from textual.screen import ModalScreen
from pathlib import Path
from utils import CoreUtils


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


class FallbackImagerTUI(App):
	"""FallbackImager Terminal User Interface using Textual"""
	
	AVAILABLE_THEMES = [
		"textual-dark",
		"textual-light",
		"textual-ansi",
		"nord",
		"gruvbox",
		"catppuccin-mocha",
		"catppuccin-latte",
		"dracula",
		"tokyo-night",
		"monokai",
		"solarized-light",
		"solarized-dark",
	]
	
	def __init__(self, *args, **kwargs):
		super().__init__(*args, **kwargs)
		self._cu = None
	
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
	
	Button {
		margin: 0 1;
	}
	"""
	
	BINDINGS = [
		Binding("q", "quit", "Quit"),
		Binding("tab", "switch_panel", "Switch Panel"),
		Binding("space", "toggle_file", "Toggle File"),
		Binding("g", "get_selected", "Get Selected"),
		Binding("t", "toggle_theme", "Theme"),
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
			yield Select([(theme, theme) for theme in self.AVAILABLE_THEMES], value=self.theme, id="theme_select")
			yield Button("Copy", id="btn_copy", variant="primary")
			yield Button("Move", id="btn_move")
			yield Button("Hash", id="btn_hash")
			yield Button("Image", id="btn_image")
			yield Button("Verify", id="btn_verify")
			yield Button("Quit", id="btn_quit", variant="error")
		
		yield Footer()
	
	def on_mount(self) -> None:
		if CoreUtils.i_am_root() or CoreUtils.no_pw_sudo():
			try:
				self._cu = CoreUtils()
				log = self.query_one("#log", Log)
				log.write_line("FallbackImager TUI started")
				log.write_line("CoreUtils initialized without password")
			except OSError as e:
				log = self.query_one("#log", Log)
				log.write_line(f"Error: {e}")
				self.exit()
		else:
			self.push_screen(PasswordDialog(), self.handle_password)
	
	def handle_password(self, password: str | None) -> None:
		log = self.query_one("#log", Log)
		if password:
			try:
				self._cu = CoreUtils(password)
				log.write_line("FallbackImager TUI started")
				log.write_line("CoreUtils initialized with password")
			except OSError as e:
				log.write_line(f"Error: {e}")
				self.exit()
		else:
			log.write_line("No password provided")
			self.exit()

	
	def on_button_pressed(self, event: Button.Pressed) -> None:
		log = self.query_one("#log", Log)
		
		if event.button.id == "btn_quit":
			self.exit()
		else:
			log.write_line(f"Button pressed: {event.button.label}")
	
	def on_select_changed(self, event: Select.Changed) -> None:
		if event.select.id == "theme_select":
			self.theme = str(event.value)
			log = self.query_one("#log", Log)
			log.write_line(f"Theme changed to: {event.value}")
	
	def action_toggle_theme(self) -> None:
		current_idx = self.AVAILABLE_THEMES.index(self.theme)
		next_idx = (current_idx + 1) % len(self.AVAILABLE_THEMES)
		self.theme = self.AVAILABLE_THEMES[next_idx]
		self.query_one("#theme_select", Select).value = self.theme
		log = self.query_one("#log", Log)
		log.write_line(f"Theme changed to: {self.theme}")
	
	def action_toggle_file(self) -> None:
		left_tree = self.query_one("#left_tree", SelectableDirectoryTree)
		if left_tree.cursor_node:
			node = left_tree.cursor_node
			if node.data and node.data.path.is_file():
				file_path = str(node.data.path)
				if file_path in left_tree.selected_files:
					left_tree.selected_files.remove(file_path)
					node.remove_class("selected")
				else:
					left_tree.selected_files.add(file_path)
					node.add_class("selected")
	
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


if __name__ == "__main__":
	app = FallbackImagerTUI()
	app.run()
