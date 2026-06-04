#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical, Container
from textual.widgets import DirectoryTree, Button, Footer, Input, Label, Static, Select, Checkbox
from textual.binding import Binding
from textual.screen import ModalScreen
from collections.abc import Iterator
from pathlib import Path
from tui.ewfimager_tui import EWFImagerDialog, UmountDialog, UnmountingInfoDialog
from tui.fbinstaller_tui import FBInstallerDialog, install_steps
from tui.output_tui import EWFImagerOutputScreen
from tui.ewfinspector_tui import EWFInspectorDialog
from tui.themes import setup_themes
from utils import CoreUtils, Mount
from utils.config import Config, Settings
from utils.interfaces import BlckD, Installer
from utils.ewf import EWFImager, EWFInspector

class PasswordDialog(ModalScreen):
	"""Modal dialog for password input"""

	CSS_PATH = "styles.tcss" 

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

	@staticmethod
	def is_selectable_source(path: Path) -> bool:
		"""Block devices and regular files can be imaging sources."""
		if path.is_block_device() or path.is_file():
			return True
		if path.is_symlink():
			target = path.resolve()
			return target.is_block_device() or target.is_file()
		return False
	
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
				if self.is_selectable_source(path):
					file_path = str(path)
					if file_path in self.selected_files:
						self.selected_files.remove(file_path)
					else:
						self.selected_files.add(file_path)
					self.cursor_node.refresh()
					event.prevent_default()
					event.stop()

class PanelsScreen(App):
	"""FallbackImager Terminal User Interface using Textual"""

	CSS_PATH = "styles.tcss"

	BINDINGS = [
		Binding("tab", "switch_panel", "Switch Panel"),
		Binding("t", "toggle_theme", "Theme"),
		Binding("e", "ewfimager", "EWFImager"),
		Binding("i", "ewfinspector", "EWFInspector"),
		Binding("f", "fbinstaller", "FBInstaller"),
		Binding("r", "refresh_trees", "Refresh"),
		Binding("q", "quit", "Quit"),
	]

	def __init__(self, config: Config | None = None, title: str = None):
		self._config = config if config else Config()
		self._settings = Settings(self._config)
		self._app_title = title
		self._params = dict()
		self._mount = None
		self._cu = None
		self._blckd = None
		self._password_attempts = 0
		self._ewf_imager = None
		self._ewf_inspector = None
		self._fb_installer = None
		try:
			_ = self._config.tui.available_themes
		except:
			self._config.fallback()
		super().__init__()
		self._available_themes, active = setup_themes(
			self, list(self._config.tui.available_themes), self._settings.theme
		)
		self._config.tui.available_themes = self._available_themes
		self._settings.theme = active
		self.theme = active

	def compose(self) -> ComposeResult:
		if self._app_title:
			yield Label(self._app_title, classes="app_title")
		with Horizontal(id="panels"):
			with Vertical(id="left_panel"):
				yield Static("Source", classes="panel_header")
				yield SelectableDirectoryTree("/", id="left_tree")
			with Vertical(id="right_panel"):
				yield Static("Image", classes="panel_header")
				yield DirectoryTree("/", id="right_tree")
		with Horizontal(id="button_panel"):
			yield Select([(theme, theme) for theme in self._available_themes], value=self._settings.theme, id="theme_select")
			yield Checkbox("Write Block", value=self._settings.writeblock, id="writeblock_checkbox")
			yield Button("EWFImager", id="btn_ewfimager")
			yield Button("EWFInspector", id="btn_ewfinspector")
			yield Button("FBInstaller", id="btn_fbinstaller")
			yield Button("Refresh", id="btn_refresh")
			yield Button("Quit", id="btn_quit")
		yield Footer()

	async def on_mount(self) -> None:
		left = self.query_one("#left_tree", SelectableDirectoryTree)
		left.selected_files.clear()
		for node in left.root.children:
			if node.data and node.data.path == Path("/dev"):
				node.expand()
				left.move_cursor(node, animate=False)
				left.focus()
				break
		for node in self.query_one("#right_tree", DirectoryTree).root.children:
			if node.data and str(node.data.path) == "/home":
				node.expand()
				break
		if not self._cu:
			if CoreUtils.i_am_root() or CoreUtils.no_pw_sudo():
				self._cu = CoreUtils()
			else:
				self.push_screen(PasswordDialog(), self.handle_password)
				return
		self.init_blckd()

	def handle_password(self, password: str | None) -> None:
		if password:
			try:
				self._cu = CoreUtils(password)
				self.init_blckd()
				return
			except Exception as e:
				self._password_attempts += 1
		else:
			self._password_attempts += 1
		if self._password_attempts < 3:
			self.push_screen(PasswordDialog(), self.handle_password)
			return
		raise PermissionError("Failed to initialize CoreUtils after 3 attempts")

	def init_blckd(self) -> None:
		self._blckd = BlckD(self._cu)
		if self._blckd.is_available():
			if self._settings.writeblock:
				self._blckd.start()
			self.set_timer(0.1, self.update_writeblock_state)

	async def update_writeblock_state(self) -> None:
		self._settings.writeblock = self._blckd.is_alive()
		checkbox = self.query_one("#writeblock_checkbox", Checkbox)
		if self._settings.writeblock and not checkbox.value:
			self._blckd.stop()
			self._settings.writeblock = False
		elif not self._settings.writeblock and checkbox.value:
			self._blckd.start()
			self._settings.writeblock = True
		self.set_timer(0.1, self.update_writeblock_state)

	def _right_tree_cursor_path(self) -> Path | None:
		"""Path of the current cursor in the Image tree, or None if missing."""
		tree = self.query_one("#right_tree", DirectoryTree)
		node = tree.cursor_node
		if node is None or node.data is None:
			return None
		return node.data.path

	def _left_tree_cursor_path(self) -> Path | None:
		"""Path of the current cursor in the Source tree, or None if missing."""
		tree = self.query_one("#left_tree", SelectableDirectoryTree)
		node = tree.cursor_node
		if node is None or node.data is None:
			return None
		return node.data.path

	def _left_tree_source(self) -> str:
		"""Source path(s) from Space selection or cursor on a block device/file."""
		tree = self.query_one("#left_tree", SelectableDirectoryTree)
		if tree.selected_files:
			return " ".join(sorted(tree.selected_files))
		if path := self._left_tree_cursor_path():
			if SelectableDirectoryTree.is_selectable_source(path):
				return f"{path}"
		return ""

	def _right_tree_image_path(self) -> str:
		"""Default or selected image file path from the Image panel."""
		if path := self._right_tree_cursor_path():
			if path.is_file():
				return f"{path}"
			if path.is_dir():
				return f"{path / Installer.DEFAULT_IMAGE_PATH.name}"
		return f"{Installer.DEFAULT_IMAGE_PATH}"

	def launch_fbinstaller(self) -> None:
		"""Launch FBInstaller dialog."""
		target = self._left_tree_source()
		image = self._right_tree_image_path()
		self.push_screen(
			FBInstallerDialog(target, image, self._config, self._settings, self._params, self._cu),
			self.run_fbinstaller,
		)

	def run_fbinstaller(self, execute: bool) -> None:
		if not execute:
			return
		self._fb_installer = Installer(
			name=self._params.get("name"),
			efi_size=self._params.get("efisize"),
			root_size=self._params.get("rootsize"),
			bu_name=self._params.get("buname"),
			bu_fs=self._params.get("fs"),
			config=self._config,
			coreutils=self._cu,
		)
		installer = self._fb_installer
		params = self._params

		def steps() -> Iterator[str]:
			yield from install_steps(installer, params)

		self.push_screen(
			EWFImagerOutputScreen.for_steps(
				"FBInstaller — Esc when finished; Ctrl+C may interrupt debootstrap/dd",
				steps,
				subject=installer,
				proc_description="debootstrap/dd",
			),
			self._after_fbinstaller_output,
		)

	def _after_fbinstaller_output(self, fatal: BaseException | None) -> None:
		self._fb_installer = None
		if fatal:
			self.notify(f"{type(fatal).__name__}: {fatal}", severity="error", timeout=12)

	def launch_ewfimager(self) -> None:
		"""Launches EWFImagerDialog"""
		if (cursor_path := self._right_tree_cursor_path()) is None:
			self.notify(
				"Select a folder or file in the Image tree (right panel) first.",
				severity="warning",
				timeout=10,
			)
			return
		destination = EWFImager.check_destination(cursor_path)
		source = self._left_tree_source()
		self.push_screen(
			EWFImagerDialog(source, destination, self._config, self._settings, self._params, self._cu),
			self.run_ewfimager
		)

	def run_ewfimager(self, execute: bool) -> None:
		if not execute:
			return
		self._mount = None
		if self._params["destination"].is_block_device():
			try:
				self._mount = Mount(self._params["destination"], self._cu, rw="force")
			except Exception as e:
				self.notify(f"{type(e).__name__}: {e}", severity="error", timeout=12)
				return
			self._params["destination"] = self._mount.mnt
		media_flags = self._params["media_flags"]
		if media_flags == "auto":
			media_flags = None
		self._ewf_imager = EWFImager(
			self._params["source"],
			self._params["destination"],
			case_number = self._params["case_number"],
			evidence_number = self._params["evidence_number"],
			description = self._params["description"],
			examiner_name = self._settings.examiner_name,
			notes = self._settings.notes,
			media_type = self._params["media_type"],
			media_flags = media_flags,
			segment_size = self._settings.segment_size,
			add_options = self._params["add_parameters"],
			config = self._config,
			coreutils = self._cu,
		)
		self._ewf_imager.start_log()
		self.push_screen(
			EWFImagerOutputScreen.for_ewf_imager(self._ewf_imager, self._params["verify"]),
			self._after_ewf_output_screen,
		)

	def _after_ewf_output_screen(self, fatal: BaseException | None) -> None:
		imager = self._ewf_imager
		self._ewf_imager = None
		try:
			imager.infos.write()
		finally:
			imager.close_log()
		if fatal:
			self.notify(f"{type(fatal).__name__}: {fatal}", severity="error", timeout=12)
		if self._mount:
			self.push_screen(UmountDialog(self._mount.dev), self.run_umount)
	
	def run_umount(self, execute: bool) -> None:
		"""Unmounts the destination block device"""
		if not execute:
			return
		mount = self._mount
		self.push_screen(UnmountingInfoDialog(mount.dev))
		self.run_worker(lambda: self._worker_umount(mount), thread=True, exclusive=True)

	def _worker_umount(self, mount: Mount) -> None:
		err: Exception | None = None
		try:
			mount.umount()
		except Exception as e:
			err = e

		def _finish() -> None:
			self.pop_screen()
			if err:
				self.notify(f"{type(err).__name__}: {err}", severity="error", timeout=12)
			else:
				self._mount = None

		self.call_from_thread(_finish)

	def launch_ewfinspetor(self) -> None:
		"""Launch EWFInspectorDialog"""
		if (cursor_path := self._right_tree_cursor_path()) is None:
			self.notify(
				"Select a folder or file in the Image tree (right panel) first.",
				severity="warning",
				timeout=10,
			)
			return
		destination = EWFImager.check_destination(cursor_path)
		sources = self.query_one("#left_tree", SelectableDirectoryTree).selected_files
		self.push_screen(EWFInspectorDialog(sources, destination, self._params),
			self.run_ewfinspector
		)

	def run_ewfinspector(self, execute: bool) -> None:
		if not execute:
			return
		self._ewf_inspector = EWFInspector(
			self._params["target"],
			log=self._params["log"],
			config=self._config,
		)
		self._ewf_inspector.start_log()
		self.push_screen(
			EWFImagerOutputScreen.for_ewf_inspector(self._ewf_inspector),
			self._after_ewf_inspector_output,
		)

	def _after_ewf_inspector_output(self, fatal: BaseException | None) -> None:
		inspector = self._ewf_inspector
		self._ewf_inspector = None
		inspector.close_log()
		if fatal:
			self.notify(f"{type(fatal).__name__}: {fatal}", severity="error", timeout=12)

	def exit_app(self) -> None:
		self._settings.writeblock = self._blckd and self._blckd.is_alive()
		if self._blckd:
			self._blckd.stop()
		self._settings.save()
		self.exit()

	async def on_button_pressed(self, event: Button.Pressed) -> None:
		if event.button.id == "btn_quit":	### QUIT
			self.exit_app()
		if event.button.id == "btn_ewfimager":	### Launch EWFImager
			self.launch_ewfimager()
		elif event.button.id == "btn_ewfinspector":	### Launch EWFInspector
			self.launch_ewfinspetor()
		elif event.button.id == "btn_fbinstaller":
			self.launch_fbinstaller()
	
	async def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
		if event.checkbox.id == "writeblock_checkbox":
			if not self._blckd.is_available():
				return
			if self._blckd.is_alive():
				self._blckd.stop()
			else:
				self._blckd.start()

	async def on_select_changed(self, event: Select.Changed) -> None:
		if event.select.id == "theme_select":
			self.theme = str(event.value)
			self._settings.theme = str(event.value)
	
	async def action_toggle_theme(self) -> None:
		current_idx = self._available_themes.index(self._settings.theme)
		next_idx = (current_idx + 1) % len(self._available_themes)
		self.theme = self._available_themes[next_idx]
		self._settings.theme = self._available_themes[next_idx]
		self.query_one("#theme_select", Select).value = self._settings.theme
		self.notify(f"Theme changed to: {self._settings.theme}")
	
	async def action_refresh_trees(self) -> None:
		"""Refresh both directory trees"""
		self.query_one("#left_tree", SelectableDirectoryTree).reload()
		self.query_one("#right_tree", DirectoryTree).reload()
	
	async def action_switch_panel(self) -> None:
		if self.focused:
			if self.focused.id == "left_tree":
				self.query_one("#right_tree").focus()
			else:
				self.query_one("#left_tree").focus()

	def action_ewfimager(self) -> None:
		self.launch_ewfimager()

	def action_ewfinspector(self) -> None:
		self.launch_ewfinspetor()

	def action_fbinstaller(self) -> None:
		self.launch_fbinstaller()

	def action_quit(self) -> None:
		self.exit_app()
