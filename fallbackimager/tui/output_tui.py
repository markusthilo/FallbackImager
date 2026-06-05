#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from collections.abc import Callable, Iterator
from typing import Any

from rich.cells import cell_len
from textual.app import ComposeResult
from textual.geometry import Size
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import Log, Static


class EWFImagerOutputScreen(Screen):
	"""Full-screen live subprocess stdout (dc3dd/ewfacquirestream, ewfverify, ewfinfo, …)."""

	CSS_PATH = "styles.tcss"

	BINDINGS = [
		Binding("escape", "close", "Close", priority=True),
		Binding("ctrl+c", "interrupt", "Interrupt", priority=True),
	]

	def __init__(
		self,
		subject: Any,
		*,
		header: str,
		primary: Callable[[], Iterator[str | None]],
		run_secondary: bool = False,
		secondary: Callable[[], Iterator[str | None]] | None = None,
		secondary_label: str = "--- ewfverify ---",
		proc_description: str = "subprocess",
		log_secondary_errors_to_subject: bool = False,
	):
		super().__init__()
		self._subject = subject
		self._header = header
		self._primary = primary
		self._run_secondary = run_secondary
		self._secondary = secondary
		self._secondary_label = secondary_label
		self._proc_description = proc_description
		self._log_secondary_errors = log_secondary_errors_to_subject
		self._finished = False
		self._fatal: BaseException | None = None
		self._interrupt_requested = False

	@classmethod
	def for_ewf_imager(cls, imager: Any, verify: bool) -> "EWFImagerOutputScreen":
		return cls(
			imager,
			header="dc3dd / ewfacquirestream / ewfverify — Ctrl+C interrupts while running; Esc closes when done",
			primary=imager.dc3acquire,
			run_secondary=verify,
			secondary=imager.ewfverify,
			proc_description="dc3dd/ewfacquirestream/ewfverify",
			log_secondary_errors_to_subject=False,
		)

	@classmethod
	def for_steps(
		cls,
		header: str,
		steps: Callable[[], Iterator[str | None]],
		*,
		subject: Any = None,
		proc_description: str = "process",
	) -> "EWFImagerOutputScreen":
		return cls(
			subject,
			header=header,
			primary=steps,
			proc_description=proc_description,
			log_secondary_errors_to_subject=False,
		)

	@classmethod
	def for_ewf_inspector(cls, inspector: Any) -> "EWFImagerOutputScreen":
		def ewfinfo_lines() -> Iterator[str | None]:
			if text := inspector.ewfinfo():
				yield from text.splitlines()

		return cls(
			inspector,
			header="ewfinfo / ewfverify — Ctrl+C interrupts while running; Esc closes when done",
			primary=ewfinfo_lines,
			run_secondary=True,
			secondary=inspector.ewfverify,
			proc_description="ewfinfo/ewfverify",
			log_secondary_errors_to_subject=True,
		)

	def compose(self) -> ComposeResult:
		with Vertical(id="ewf_output_root"):
			yield Static(self._header, id="ewf_output_header")
			yield Log(highlight=False, auto_scroll=True, id="ewf_stdout_log")
			yield Static("Running… — Ctrl+C to interrupt", id="ewf_output_footer")

	def on_mount(self) -> None:
		self.run_worker(self._worker_imaging, thread=True, exclusive=True)

	def _append_line(self, line: str) -> None:
		log = self.query_one("#ewf_stdout_log", Log)
		if line.startswith("... "):
			for i in range(len(log._lines) - 1, -1, -1):
				if log._lines[i]:
					if log._lines[i].startswith("... "):
						log._lines[i] = line
						log._width = max(log._width, cell_len(Log._process_line(line)))
						log.virtual_size = Size(log._width, log.line_count)
						log.refresh_lines(i, 1)
						if log.auto_scroll and not log.is_vertical_scrollbar_grabbed:
							log.scroll_end(animate=False, immediate=True, x_axis=False)
					else:
						log.write_line(line)
					return
		log.write_line(line)

	def _set_footer(self, text: str) -> None:
		self.query_one("#ewf_output_footer", Static).update(text)

	def _drain_stderr(self) -> None:
		st = getattr(self._subject, "stderr", None) or ""
		if not st.strip():
			return
		self._append_line("--- stderr ---")
		for ln in st.strip().splitlines():
			self._append_line(ln)
		if self._fatal is None:
			self._fatal = ChildProcessError(st.strip())

	def _consume_generator(
		self,
		gen_factory: Callable[[], Iterator[str | None]],
		*,
		interrupt_suffix: str,
		record_fatal: bool,
	) -> None:
		try:
			for line in gen_factory():
				if line is not None:
					self.app.call_from_thread(self._append_line, line)
			self.app.call_from_thread(self._drain_stderr)
		except BaseException as e:
			if self._interrupt_requested:
				self.app.call_from_thread(self._append_line, interrupt_suffix)
			elif record_fatal:
				self._fatal = e
				self.app.call_from_thread(self._append_line, f"{type(e).__name__}: {e}")
			else:
				self.app.call_from_thread(self._append_line, f"{type(e).__name__}: {e}")
				if self._log_secondary_errors:
					self.app.call_from_thread(self._log_verify_error_to_file, e)

	def _log_verify_error_to_file(self, e: BaseException) -> None:
		log_fn = getattr(self._subject, "log", None)
		if callable(log_fn):
			log_fn(f"{type(e).__name__}: {e}")

	def _worker_imaging(self) -> None:
		self._consume_generator(
			self._primary,
			interrupt_suffix="Stopped after Ctrl+C (subprocess terminated).",
			record_fatal=True,
		)
		if (
			self._fatal is None
			and self._run_secondary
			and not self._interrupt_requested
			and self._secondary is not None
		):
			self.app.call_from_thread(self._append_line, self._secondary_label)
			self._consume_generator(
				self._secondary,
				interrupt_suffix="Verification stopped after Ctrl+C (subprocess terminated).",
				record_fatal=False,
			)
		self.app.call_from_thread(self._mark_done)

	def _mark_done(self) -> None:
		self._finished = True
		if self._fatal:
			self._set_footer(f"Finished with error — Esc to return ({type(self._fatal).__name__})")
		else:
			self._set_footer("Finished — Esc to return")

	def action_close(self) -> None:
		if not self._finished:
			self.notify(
				"Still running — press Ctrl+C to interrupt.",
				severity="information",
				timeout=6,
			)
			return
		self.dismiss(self._fatal)

	def action_interrupt(self) -> None:
		if self._finished:
			return
		procs = list()
		for attr in ("ewf_proc", "dd_proc", "proc"):
			proc = getattr(self._subject, attr, None)
			if proc is not None and proc.poll() is None:
				procs.append(proc)
		if procs:
			self._interrupt_requested = True
			for proc in procs:
				try:
					proc.terminate()
				except ProcessLookupError:
					pass
			self._append_line("Ctrl+C — terminating subprocess…")
		else:
			self.notify(
				f"No running {self._proc_description} process yet (still preparing or already finished).",
				severity="information",
				timeout=5,
			)
