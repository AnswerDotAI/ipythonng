"""Job control for PTY commands via a shepherd process that relays suspends and carries exit status.

Each shell command runs inside its own process group under a forked shepherd on a fresh PTY, keeping `Ctrl-Z` suspends isolated from IPython. Start a command with `spawn_job`, shuttle interactive terminal I/O with `copy_job`, inspect background state via `Job.status`, and reap completed jobs with `finish_job`. `spawn_job` raises `OSError` if the shepherd fails to start.
"""
# - order: 2
# - title: PTY job control

import os, pty, select, signal
from typing import Literal
from fastcore.basics import store_attr

__all__ = ["Job", "spawn_job", "copy_job", "finish_job"]


class Job:
    """Running or stopped PTY command backed by a shepherd process.

    Attributes:

    - `cmd`: Shell command string passed to `spawn_job`.
    - `pid`: Shepherd process ID.
    - `pgid`: Command process group ID (target for `SIGCONT`).
    - `master_fd`: Parent-side PTY file descriptor.
    - `status_r`: Pipe read descriptor receiving `'stopped'` notices from the shepherd.
    - `captured`: List of raw output byte chunks collected during foreground runs.
    - `state`: Current lifecycle state (`'running'`, `'stopped'`, or `'done'`).
    """
    def __init__(
        self,
        cmd: str,      # Shell command string
        pid: int,      # Shepherd process ID
        pgid: int,     # Command process group ID
        master_fd: int,# Parent-side PTY master file descriptor
        status_r: int, # Read end of the shepherd status pipe
    ):
        store_attr()
        self.captured, self.state = [], "running"

    def __repr__(self) -> str: return f"Job({self.cmd!r}, pgid={self.pgid}, {self.state})"

    def status(self) -> Literal["running", "stopped", "done"]: # Current job state after draining pending shepherd notices
        "Refresh and return `state`, noticing a background job that has stopped or exited."
        while self.state == "running" and select.select([self.status_r], [], [], 0)[0]:
            msg = _read_line(self.status_r)
            if msg.startswith("stopped"): self.state = "stopped"
            elif not msg: self.state = "done"
        return self.state


def spawn_job(
    cmd: str,       # Shell command string executed via `sh -c`
    sh: str = None, # Shell binary path (defaults to `$SHELL` or `'/bin/sh'`)
) -> Job: # Parent-side `Job` handle once the command process group starts
    "Fork a shepherd on a fresh PTY running `cmd` and return its parent-side `Job`."
    sh = sh or os.environ.get("SHELL", "/bin/sh")
    status_r, status_w = os.pipe()
    pid, master_fd = pty.fork()
    if pid == 0:
        os.close(status_r)
        try: _shepherd(cmd, sh, status_w)
        finally: os._exit(127)
    os.close(status_w)
    msg = _read_line(status_r).split()
    if not msg or msg[0] != "pgid":
        os.close(master_fd); os.close(status_r); os.waitpid(pid, 0)
        raise OSError(f"failed to start job: {cmd!r}")
    return Job(cmd, pid, int(msg[1]), master_fd, status_r)


def copy_job(
    job: Job,                       # Active `Job` returned by `spawn_job`
    in_fd: int = pty.STDIN_FILENO,  # Terminal input file descriptor to forward to the PTY
    out_fd: int = pty.STDOUT_FILENO,# Terminal output file descriptor receiving PTY bytes
) -> Literal["eof", "stopped"]: # `'eof'` when the command exits, `'stopped'` on `SIGTSTP`
    "Shuttle bytes between `in_fd`/`out_fd` and `job`'s PTY until it exits or suspends."
    fds = [job.master_fd, job.status_r, in_fd]
    while True:
        rfds, _, _ = select.select(fds, [], [])
        if job.master_fd in rfds:
            try: data = os.read(job.master_fd, 1024)
            except OSError: data = b""
            if not data: return "eof"
            job.captured.append(data)
            _writen(out_fd, data)
        if in_fd in rfds:
            data = os.read(in_fd, 1024)
            if data: _writen(job.master_fd, data)
            else: fds.remove(in_fd)
        if job.status_r in rfds:
            if _read_line(job.status_r).startswith("stopped"):
                _drain(job, out_fd)
                job.state = "stopped"
                return "stopped"
            fds.remove(job.status_r)  # EOF: shepherd has exited


def finish_job(
    job: Job, # Completed `Job` to reap and close
) -> int: # Command exit code (negative when terminated by signal `-N`)
    "Reap the shepherd process, then close the PTY and status pipe descriptors."
    _, status = os.waitpid(job.pid, 0)  # reap first: closing the master would SIGHUP the shepherd
    os.close(job.master_fd)
    os.close(job.status_r)
    ec = os.waitstatus_to_exitcode(status)
    return -(ec - 128) if ec > 128 else ec


def _read_line(fd):
    buf = b""
    while not buf.endswith(b"\n"):
        b = os.read(fd, 1)
        if not b: break
        buf += b
    return buf.decode()


def _writen(fd, data):
    while data: data = data[os.write(fd, data):]


def _shepherd(cmd, sh, status_w):
    "Run `cmd` in its own pgrp (keeps it suspendable) and relay its stops -- runs inside the pty session."
    cmd_pid = os.fork()
    if cmd_pid == 0:
        os.setpgid(0, 0)
        signal.signal(signal.SIGTTOU, signal.SIG_IGN)
        os.tcsetpgrp(0, os.getpgrp())
        # reset childs disposition
        for s in (signal.SIGINT, signal.SIGQUIT, signal.SIGTSTP, signal.SIGTTIN, signal.SIGTTOU, signal.SIGPIPE): signal.signal(s, signal.SIG_DFL)
        os.execlp(sh, "sh", "-c", cmd)
    try: os.setpgid(cmd_pid, cmd_pid)
    except OSError: pass
    os.tcsetpgrp(0, cmd_pid)
    os.write(status_w, f"pgid {cmd_pid}\n".encode())
    while True:
        _, st = os.waitpid(cmd_pid, os.WUNTRACED)
        if os.WIFSTOPPED(st): os.write(status_w, b"stopped\n")
        else:
            ec = os.waitstatus_to_exitcode(st)
            os._exit(ec if ec >= 0 else 128 - ec)


def _drain(job, out_fd):
    "Forward any buffered pty output."
    while select.select([job.master_fd], [], [], 0)[0]:
        try: data = os.read(job.master_fd, 1024)
        except OSError: return
        if not data: return
        job.captured.append(data)
        _writen(out_fd, data)
