"""Run a macOS Office preview under an independent watchdog.

The reader itself may be killed by a batch runner. Keep the watchdog in its
own session, the preview in a separate process group, and all scratch files
in the watchdog's temporary directory. A failed preview uses the reader's
existing plain-text / workbook fallback.
"""
import ctypes as c
import fcntl
import os
import resource
import select
import signal
import stat
import subprocess
import sys
import tempfile
import time
import zipfile
from contextlib import closing
from io import BytesIO
from pathlib import Path


KINDS = {"doc", "ppt", "xls", "docx"}
WAIT_SECONDS = 30
RUN_SECONDS = 20
MAX_FOOTPRINT = 1024**3
MAX_OUTPUT = 128 * 1024**2
MAX_FILES = 2048
PAUSE_SECONDS = 30
QUICK_LOOK = "/usr/bin/qlmanage"
LOCK = Path.home() / "Library/Caches/helium-work/office-preview.lock"


def preview(body, kind):
    if kind not in KINDS or not body:
        return {}
    try:
        with subprocess.Popen(
            [sys.executable, "-ISB", os.path.abspath(__file__), kind, str(os.getpid())],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            start_new_session=True,
        ) as guard:
            try:
                output, _ = guard.communicate(body, timeout=WAIT_SECONDS + RUN_SECONDS + 10)
            finally:
                if guard.poll() is None:
                    # Also runs when an interactive reader is interrupted.
                    guard.terminate()
                    try:
                        guard.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        guard.kill()
                        guard.wait()
        if guard.returncode or not output:
            return {}
        with zipfile.ZipFile(BytesIO(output)) as result:
            return {part.filename: result.read(part) for part in result.infolist()}
    except (OSError, subprocess.TimeoutExpired, zipfile.BadZipFile):
        return {}


def pressure():
    value = c.c_int()
    size = c.c_size_t(c.sizeof(value))
    rc = c.CDLL(None).sysctlbyname(b"kern.memorystatus_vm_pressure_level", c.byref(value), c.byref(size), None, 0)
    return value.value if rc == 0 else None


def footprint(pid):
    # rusage_info_v4. ri_phys_footprint includes compressed pages; RSS alone
    # can look small while a preview is driving the Mac into swap.
    buf = (c.c_uint64 * 64)()
    rc = c.CDLL("/usr/lib/libproc.dylib").proc_pid_rusage(pid, 4, c.byref(buf))
    return buf[9] if rc == 0 else None


def ready(fd, cancelled):
    deadline = time.monotonic() + WAIT_SECONDS
    while not cancelled() and time.monotonic() < deadline:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            time.sleep(.05)
            continue
        lock = os.fstat(fd)
        if lock.st_size and 0 <= time.time() - lock.st_mtime < PAUSE_SECONDS:
            return False
        return pressure() == 1
    return False


def render(source, cancelled, fd):
    with closing(select.kqueue()) as events:
        job = subprocess.Popen(
            [QUICK_LOOK, "-p", "-o", source.parent, source],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            process_group=0,
        )
        try:
            deadline = time.monotonic() + RUN_SECONDS
            warning = None
            change = select.kevent(job.pid, filter=select.KQ_FILTER_PROC,
                                   flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                                   fflags=select.KQ_NOTE_EXIT)
            try:
                events.control([change], 0, 0)
            except ProcessLookupError:
                # A very fast preview may already have exited.
                pass
            else:
                while not events.control(None, 1, .05):
                    now = time.monotonic()
                    if cancelled() or now >= deadline:
                        return False
                    size, level = footprint(job.pid), pressure()
                    if level == 1:
                        warning = None
                    elif warning is None:
                        warning = now
                    if size is None or level is None:
                        if events.control(None, 1, .05):
                            break
                        return False
                    if size >= MAX_FOOTPRINT or level >= 4 or (warning is not None and now - warning >= .5):
                        # Do not let queued readers immediately repeat a pressure event.
                        os.write(fd, b"!")
                        return False
        finally:
            # Retain the leader PID until its group is gone, including any
            # helpers left behind by a crashed or already-finished preview.
            try:
                os.killpg(job.pid, signal.SIGKILL)
            except (PermissionError, ProcessLookupError):
                # Darwin also reports EPERM for a group with only a zombie.
                if job.poll() is None:
                    job.kill()
            finally:
                job.wait()
    return job.returncode == 0 and not cancelled()


def send(folder):
    # Send a bounded, uncompressed archive. No paths are extracted on the
    # reader side. Only direct regular files from this preview may be read.
    remaining = MAX_OUTPUT
    flags = os.O_RDONLY | os.O_NOFOLLOW
    directory = os.open(folder, flags | os.O_DIRECTORY)
    try:
        with os.scandir(directory) as files, zipfile.ZipFile(sys.stdout.buffer, "w") as out:
            for i, item in enumerate(files):
                if i >= MAX_FILES:
                    return False
                if not item.is_file(follow_symlinks=False):
                    continue
                with os.fdopen(os.open(item.name, flags | os.O_NONBLOCK, dir_fd=directory), "rb") as src:
                    meta = os.fstat(src.fileno())
                    if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or meta.st_size > remaining:
                        return False
                    with out.open(item.name, "w") as dest:
                        while chunk := src.read(1024**2):
                            remaining -= len(chunk)
                            if remaining < 0:
                                return False
                            dest.write(chunk)
        return True
    finally:
        os.close(directory)


def supervise(kind, owner):
    stopped = False

    def stop(*_):
        nonlocal stopped
        stopped = True

    def cancelled():
        return stopped or os.getppid() != owner

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, stop)
    if kind not in KINDS or cancelled():
        return False
    # Backstop for a CPU-bound preview even if the watchdog itself is killed.
    soft, hard = resource.getrlimit(resource.RLIMIT_CPU)
    cap = int(RUN_SECONDS) + 2
    if hard != resource.RLIM_INFINITY:
        cap = min(cap, hard)
    resource.setrlimit(resource.RLIMIT_CPU, (min(soft, cap) if soft != resource.RLIM_INFINITY else cap, cap))
    LOCK.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with os.fdopen(os.open(LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), "r+b") as lock:
        if not ready(lock.fileno(), cancelled):
            return False
        with tempfile.TemporaryDirectory(prefix="hw-office-") as folder:
            source = Path(folder, "file." + kind)
            with source.open("xb") as stream:
                while chunk := sys.stdin.buffer.read(1024**2):
                    if cancelled():
                        return False
                    stream.write(chunk)
            if cancelled() or pressure() != 1 or not render(source, cancelled, lock.fileno()):
                return False
            return send(source.with_name(source.name + ".qlpreview"))


if __name__ == "__main__":
    try:
        ok = supervise(sys.argv[1], int(sys.argv[2]))
    except (OSError, ValueError, IndexError):
        ok = False
    sys.exit(0 if ok else 1)
