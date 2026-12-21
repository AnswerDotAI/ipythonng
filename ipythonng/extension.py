"""IPython terminal extension adding Rich markdown, Kitty inline PNGs, fuller output history, and PTY job control.

Load via `ipython --ext ipythonng` or `%load_ext ipythonng`. In terminal shells (`TerminalInteractiveShell`, not `ZMQInteractiveShell`), the extension registers `text/markdown` (via Rich) and `image/png` (via `kittytgp`, falling back to `[image/png]` when stdout is not a TTY), patches `%matplotlib inline` to avoid GUI hook noise, routes `!cmd` shell commands through a suspendable PTY with `%jobs`/`%fg`/`%bg` magics, enables `fastcore.aio` async magics, and flattens streams, display objects, and tracebacks into `HistoryManager` output history when `db_log_output` is enabled.

Importing this module also patches `inspect.getfile` (returning `str`), `SyntaxTB.structured_traceback` (coercing non-`str` syntax messages), and `TerminalInteractiveShell.check_complete` (treating single-line automagic/alias invocations as complete).
"""
# - order: 1
# - title: IPython extension

import base64,fcntl,inspect,io,os,pty,signal,sys,termios,tty
from contextlib import redirect_stdout
from types import MethodType
from typing import Any

from fastcore.basics import patch,patch_to
from fastcore.aio import enable_async_magics, disable_async_magics
from IPython.core.history import HistoryOutput
from IPython.core.magic import Magics, line_magic, magics_class

from .jobs import spawn_job, copy_job, finish_job
from IPython.core.ultratb import SyntaxTB
from IPython.core.prefilter import is_shadowed
from IPython.core.splitinput import LineInfo
from IPython.terminal.interactiveshell import TerminalInteractiveShell
from kittytgp import build_render_bytes
from rich.console import Console
from rich.markdown import Markdown as RichMarkdown

__all__ = ["load_ipython_extension", "unload_ipython_extension", "IPythonNGExtension", "JobMagics"]

@patch_to(inspect, nm="getfile")
def _getfile(obj): return str(inspect._orig_getfile(obj))

@patch()
def structured_traceback(self:SyntaxTB, etype, evalue, etb, tb_offset=None, context=5):
    if hasattr(evalue, "msg") and not isinstance(evalue.msg, str): evalue.msg = str(evalue.msg)
    return self._orig_structured_traceback(etype, evalue, etb, tb_offset=tb_offset, context=context)

@patch
def check_complete(self:TerminalInteractiveShell, code):
    "Complete when the prefilter will hand a single-line command to a magic or alias, else defer to Python judgment"
    line = code.strip()
    if '\n' not in line:
        cmd = LineInfo(line)
        if self.automagic and not cmd.esc and not cmd.the_rest.startswith(('=',',')) and self.find_magic(cmd.ifun) and not is_shadowed(cmd.ifun, self):
            return 'complete', ''
    return self._orig_check_complete(code)


_DEFAULT_CELL_SIZE = (8, 16)


def _register_mime_renderer(shell, mime, handler):
    active_types = shell.display_formatter.active_types
    if mime not in active_types: active_types.append(mime)
    formatter = shell.display_formatter.formatters.get(mime)
    if formatter is not None: formatter.enabled = True
    shell.mime_renderers[mime] = handler


def _is_tty(stream) -> bool:
    isatty = getattr(stream, "isatty", None)
    return bool(isatty and isatty())


def _is_inline_backend(backend: str | None) -> bool:
    if not backend: return False
    return backend.lower() in {"inline", "module://matplotlib_inline.backend_inline"}


class _RenderTarget:
    def __init__(self, stream): self.stream = stream

    def fileno(self) -> int:
        for candidate in (getattr(self.stream, "buffer", None), self.stream, getattr(sys.__stdout__, "buffer", None), sys.__stdout__):
            fileno = getattr(candidate, "fileno", None)
            if fileno is None: continue
            try: return fileno()
            except Exception: continue
        return 1


def _set_pty_size(master_fd):
    "Copy real terminal size to the PTY."
    try:
        sz = fcntl.ioctl(sys.stdin.fileno(), termios.TIOCGWINSZ, b'\x00' * 8)
        fcntl.ioctl(master_fd, termios.TIOCSWINSZ, sz)
    except Exception: pass

def _system_pty(self, cmd):
    "Run `cmd` in a PTY with job control, capturing output for history"
    cmd = self.var_expand(cmd, depth=1)
    _run_fg(self, spawn_job(cmd))

def _run_fg(shell, job):
    "Attach `job` to the terminal until it exits or is suspended"
    _set_pty_size(job.master_fd)
    prev_sigwinch = signal.getsignal(signal.SIGWINCH)
    signal.signal(signal.SIGWINCH, lambda *_: _set_pty_size(job.master_fd))
    try:
        mode = termios.tcgetattr(pty.STDIN_FILENO)
        tty.setraw(pty.STDIN_FILENO)
        restore = True
    except termios.error: restore = False
    try: reason = copy_job(job)
    finally:
        if restore: termios.tcsetattr(pty.STDIN_FILENO, termios.TCSAFLUSH, mode)
        signal.signal(signal.SIGWINCH, prev_sigwinch)
    if reason=='stopped': _report_stop(shell, job)
    else: _finish_fg(shell, job)

def _report_stop(shell, job):
    "Add suspended `job` to the jobs table and report it"
    jobs = shell._ipythonng_jobs
    n = next((k for k,v in jobs.items() if v is job), None) or max(jobs, default=0)+1
    jobs[n] = job
    print(f'\n[{n}]+ Stopped  {job.cmd}')
    shell.user_ns['_exit_code'] = 128 + signal.SIGTSTP  # as bash reports it

def _finish_fg(shell, job):
    "Reap `job` and hand its output to history"
    from fastcore.xtras import clean_cli_output
    shell._ipythonng_jobs = {k:v for k,v in shell._ipythonng_jobs.items() if v is not job}
    shell.user_ns['_exit_code'] = finish_job(job)
    clean = clean_cli_output(b''.join(job.captured).decode('utf-8', errors='replace'))
    if clean.strip():
        ext = getattr(shell, '_ipythonng_extension', None)
        if ext: ext._pty_output = clean


def load_ipython_extension(
    shell, # Active IPython `InteractiveShell` instance
) -> None:
    "Register `JobMagics`, enable async magics, and install `IPythonNGExtension` on `shell` (idempotent)."
    if getattr(shell, "_ipythonng_extension", None) is not None: return
    shell._ipythonng_jobs = getattr(shell, "_ipythonng_jobs", {})
    shell.register_magics(JobMagics(shell))
    enable_async_magics(shell)
    extension = IPythonNGExtension(shell)
    extension.load()
    shell._ipythonng_extension = extension


def unload_ipython_extension(
    shell, # Active IPython `InteractiveShell` instance
) -> None:
    "Revert `IPythonNGExtension` hooks and disable async magics on `shell` (no-op if not loaded)."
    extension = getattr(shell, "_ipythonng_extension", None)
    if extension is None: return
    extension.unload()
    disable_async_magics(shell)
    del shell._ipythonng_extension
class IPythonNGExtension:
    "Controller that installs and cleanly reverts `ipythonng` renderers, history logging, matplotlib, and PTY hooks on an IPython shell."
    def __init__(
        self,
        shell, # Active IPython `InteractiveShell` instance
    ):
        self.shell = shell
        self.history_manager = shell.history_manager
        self._original_store_output = self.history_manager.store_output
        self._pending_store_output = set()
        self._registered_events = []
        self._rendered_mimes = {}
        self._handler_by_mime = {}
        self._added_active_types = set()
        self._original_enable_matplotlib = None
        self._original_system = None
        self._pty_output = None

    def load(self):
        "Install MIME renderers, deferred history logging, inline matplotlib support, and PTY `!` execution."
        self._install_renderers()
        self._install_history_patch()
        self._install_matplotlib_patch()
        self._install_system_pty()

    def unload(self):
        "Unregister event hooks and restore original renderers, history, matplotlib, and `shell.system` handlers."
        for event, callback in self._registered_events: self.shell.events.unregister(event, callback)
        self._registered_events.clear()

        self.history_manager.store_output = self._original_store_output
        self._pending_store_output.clear()
        if self._original_enable_matplotlib is not None: self.shell.enable_matplotlib = self._original_enable_matplotlib
        if self._original_system is not None: self.shell.system = self._original_system

        for mime, original in self._rendered_mimes.items():
            current = self.shell.mime_renderers.get(mime)
            if current is self._handler_by_mime.get(mime):
                if original is None: self.shell.mime_renderers.pop(mime, None)
                else: self.shell.mime_renderers[mime] = original

        for mime in self._added_active_types:
            if mime in self.shell.display_formatter.active_types: self.shell.display_formatter.active_types.remove(mime)

    def _install_renderers(self):
        try: from ipykernel.zmqshell import ZMQInteractiveShell
        except Exception: ZMQInteractiveShell = None
        if ZMQInteractiveShell is not None and isinstance(self.shell, ZMQInteractiveShell): return
        if not hasattr(self.shell, "mime_renderers"): return
        self._add_renderer("text/markdown", self._handle_text_markdown)
        self._add_renderer("image/png", self._handle_image_png)

    def _add_renderer(self, mime: str, handler):
        self._rendered_mimes[mime] = self.shell.mime_renderers.get(mime)
        self._handler_by_mime[mime] = handler
        if mime not in self.shell.display_formatter.active_types: self._added_active_types.add(mime)
        _register_mime_renderer(self.shell, mime, handler)

    def _install_history_patch(self):
        self.history_manager.store_output = MethodType(self._deferred_store_output, self.history_manager)
        self.shell.events.register("post_run_cell", self._finalize_history)
        self._registered_events.append(("post_run_cell", self._finalize_history))

    def _install_matplotlib_patch(self):
        self._original_enable_matplotlib = self.shell.enable_matplotlib
        self.shell.enable_matplotlib = MethodType(lambda shell, gui=None: self._enable_matplotlib(shell, gui), self.shell)

    def _install_system_pty(self):
        self._original_system = self.shell.system
        self.shell.system = MethodType(_system_pty, self.shell)

    def _deferred_store_output(self, history_manager, line_num: int) -> None:
        if history_manager.db_log_output: self._pending_store_output.add(line_num)

    def _output_stream(self): return getattr(self.shell, "_ipythonng_stream", sys.__stdout__)

    def _write(self, text: str):
        stream = self._output_stream()
        stream.write(text)
        flush = getattr(stream, "flush", None)
        if flush is not None: flush()

    def _render_markdown(self, markdown_text: str):
        stream = self._output_stream()
        console = Console(file=stream, force_terminal=_is_tty(stream), highlight=False, soft_wrap=True)
        console.print(RichMarkdown(markdown_text))

    def _current_matplotlib_backend(self) -> str | None:
        try: import matplotlib
        except Exception: return None
        try: return matplotlib.get_backend()
        except Exception: return None

    def _close_matplotlib_figures(self):
        try: from matplotlib import pyplot as plt
        except Exception: return
        try: plt.close("all")
        except Exception: return

    def _ensure_inline_figure_formats(self, shell):
        try:
            from IPython.core.pylabtools import select_figure_formats
            from matplotlib.figure import Figure
            from matplotlib_inline.config import InlineBackend
        except Exception: return
        png_formatter = shell.display_formatter.formatters["image/png"]
        if Figure in png_formatter.type_printers: return
        cfg = InlineBackend.instance(parent=shell)
        select_figure_formats(shell, cfg.figure_formats, **cfg.print_figure_kwargs)

    def _enable_matplotlib(self, shell, gui=None):
        previous_backend = self._current_matplotlib_backend()
        stdout = io.StringIO()
        with redirect_stdout(stdout): result = self._original_enable_matplotlib(gui)
        gui_name, backend = result
        output = stdout.getvalue()
        if _is_inline_backend(backend):
            self._ensure_inline_figure_formats(shell)
            output = "".join(line for line in output.splitlines(keepends=True) if line.strip() != "No event loop hook running.")
            if not _is_inline_backend(previous_backend): self._close_matplotlib_figures()
        if output: sys.stdout.write(output)
        return gui_name, backend

    def _needs_execute_result_newline(self) -> bool:
        displayhook = getattr(self.shell, "displayhook", None)
        return bool(displayhook and displayhook.is_active and not displayhook.prompt_end_newline)

    def _render_png(self, png_b64: str, metadata: dict[str, Any] | None):
        stream = self._output_stream()
        if not _is_tty(stream):
            self._write("[image/png]\n")
            return

        target = _RenderTarget(stream)
        try:
            png_bytes = png_b64 if isinstance(png_b64, bytes) else base64.b64decode(png_b64)
            payload = build_render_bytes(png_bytes, out=target)
        except RuntimeError:
            try:
                payload = build_render_bytes(png_bytes, out=target, cell_width_px=_DEFAULT_CELL_SIZE[0], cell_height_px=_DEFAULT_CELL_SIZE[1])
            except Exception:
                self._write("[image/png]\n")
                return
        except Exception:
            self._write("[image/png]\n")
            return

        if self._needs_execute_result_newline(): self._write("\n")
        self._write(payload.decode("utf-8"))

    def _handle_text_markdown(self, markdown_text: str, metadata=None): self._render_markdown(markdown_text)

    def _handle_image_png(self, png_b64: str, metadata=None): self._render_png(png_b64, metadata)

    def _render_history_output(self, output) -> str:
        if output.output_type in {"out_stream", "err_stream"}: return "".join(output.bundle.get("stream", []))

        bundle = output.bundle
        if "text/markdown" in bundle: return bundle["text/markdown"]
        if "image/png" in bundle: return "[image/png]"
        if "text/plain" in bundle: return bundle["text/plain"]
        return ""

    def _flatten_output(self, execution_count: int) -> str | None:
        pieces = []
        for output in self.history_manager.outputs.get(execution_count, []):
            text = self._render_history_output(output)
            if not text: continue
            if pieces and not pieces[-1].endswith("\n") and not text.startswith("\n"): pieces.append("\n")
            pieces.append(text)

        exception = self.history_manager.exceptions.get(execution_count)
        if exception:
            traceback_text = "".join(exception.get("traceback", []))
            if traceback_text:
                if pieces and not pieces[-1].endswith("\n") and not traceback_text.startswith("\n"): pieces.append("\n")
                pieces.append(traceback_text)

        if not pieces: return None
        return "".join(pieces)

    def _finalize_history(self, result):
        pty_output,self._pty_output = self._pty_output,None
        execution_count = getattr(result, "execution_count", None)
        if execution_count is None: return

        if pty_output: self.history_manager.outputs[execution_count].append(HistoryOutput(output_type="out_stream", bundle={"stream": [pty_output]}))
        flat_output = self._flatten_output(execution_count)
        if flat_output is not None: self.history_manager.output_hist_reprs[execution_count] = flat_output
        else: self.history_manager.output_hist_reprs.pop(execution_count, None)

        should_store = self.history_manager.db_log_output and flat_output is not None
        self._pending_store_output.discard(execution_count)
        if should_store: self._original_store_output(execution_count)
@magics_class
class JobMagics(Magics):
    "IPython line magics `%jobs`, `%fg`, and `%bg` for managing suspended or backgrounded PTY commands."
    def _pick(self, line):
        jobs = self.shell._ipythonng_jobs
        try: n = int(line) if line.strip() else max(jobs, default=0)
        except ValueError: n = None
        if n not in jobs: return print(f'no such job: {line.strip() or "(none)"}', file=sys.stderr)
        return jobs[n]

    def _resume(self, line):
        if (j := self._pick(line)) is None: return
        try: os.killpg(j.pgid, signal.SIGCONT)
        except ProcessLookupError: pass
        j.state = 'running'
        return j

    @line_magic
    def jobs(self, line: str = ''): # Ignored; prints numbered job statuses to stdout
        "List stopped and backgrounded PTY jobs."
        for n,j in sorted(self.shell._ipythonng_jobs.items()): print(f'[{n}]  {j.status():8} {j.cmd}')

    @line_magic
    def fg(self, line: str = ''): # Job number (defaults to most recent)
        "Resume a stopped or backgrounded job in the foreground."
        if (j := self._resume(line)) is not None: _run_fg(self.shell, j)

    @line_magic
    def bg(self, line: str = ''): # Job number (defaults to most recent)
        "Resume a stopped job in the background."
        self._resume(line)


