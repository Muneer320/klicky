#!/usr/bin/env python3
"""Open Klicky's existing interactive updater in the user's desktop terminal.

The parent mode owns a private Unix socket and waits for the terminal-side
process to report the actual updater's exit status. The terminal launcher may
detach or exit before the updater finishes.
"""
import argparse
import array
import fcntl
import os
from pathlib import Path
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import time

START_TIMEOUT = 15.0
ACK = b"\x01"


def resolve_executable(value):
    if not value or "\x00" in value:
        raise RuntimeError("No valid Klicky executable is configured")
    candidate = Path(value)
    if candidate.is_absolute() or "/" in value:
        resolved = candidate.resolve()
    else:
        found = shutil.which(value)
        if not found:
            raise RuntimeError("Klicky executable was not found on PATH")
        resolved = Path(found).resolve()
    try:
        info = resolved.stat()
    except OSError as error:
        raise RuntimeError(f"Cannot access Klicky executable {resolved}: {error}") from error
    if not stat.S_ISREG(info.st_mode) or not os.access(resolved, os.X_OK):
        raise RuntimeError(f"Klicky executable is not an executable file: {resolved}")
    return str(resolved)


def acquire_lock():
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    directory = Path(runtime) if runtime and Path(runtime).is_dir() and os.access(runtime, os.W_OK) else Path(tempfile.gettempdir())
    lock_path = directory / f"klicky-bar-update-{os.getuid()}.lock"
    flags = os.O_CREAT | os.O_RDWR
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(lock_path, flags, 0o600)
    info = os.fstat(descriptor)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
        os.close(descriptor)
        raise RuntimeError("Unsafe update lock file")
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as error:
        os.close(descriptor)
        raise RuntimeError("A Klicky update is already open") from error
    return descriptor


def terminal_command(cli, socket_path):
    xdg = shutil.which("xdg-terminal-exec")
    script = str(Path(__file__).resolve())
    child = [sys.executable, script, "--confirm-update", str(socket_path), cli]
    if xdg:
        return [xdg, *child]
    fallback = shutil.which("x-terminal-emulator")
    if fallback:
        return [fallback, "-e", *child]
    raise RuntimeError("No supported terminal launcher found (need xdg-terminal-exec or x-terminal-emulator)")


def launch(cli_value):
    cli = resolve_executable(cli_value)
    lock = acquire_lock()
    directory = Path(tempfile.mkdtemp(prefix="klicky-bar-update-"))
    os.chmod(directory, 0o700)
    socket_path = directory / "update.sock"
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        listener.bind(str(socket_path))
        os.chmod(socket_path, 0o600)
        listener.listen(1)
        command = terminal_command(cli, socket_path)
        try:
            launcher = subprocess.Popen(command, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        close_fds=True)
        except OSError as error:
            raise RuntimeError(f"Could not open the update terminal: {error}") from error

        deadline = time.monotonic() + START_TIMEOUT
        connection = None
        while connection is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError("The terminal did not start the interactive updater")
            listener.settimeout(min(0.2, remaining))
            try:
                connection, _ = listener.accept()
            except socket.timeout:
                status = launcher.poll()
                if status is not None and status != 0:
                    raise RuntimeError(f"Update terminal launcher exited with status {status}")
        with connection:
            connection.sendmsg([ACK], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [lock]))])
            response = bytearray()
            while len(response) < 4:
                chunk = connection.recv(4 - len(response))
                if not chunk:
                    raise RuntimeError("The interactive updater closed before reporting its result")
                response.extend(chunk)
            code = struct.unpack("!i", response)[0]
        if code:
            raise RuntimeError(f"The interactive Klicky update command exited with status {code}")
        print("Update command finished. Verify the installed version and playback status.")
        return 0
    finally:
        listener.close()
        try:
            socket_path.unlink()
        except FileNotFoundError:
            pass
        try:
            directory.rmdir()
        except OSError:
            pass
        os.close(lock)


def receive_lock_descriptor(connection):
    message, ancillary, flags, _ = connection.recvmsg(
        1, socket.CMSG_SPACE(array.array("i").itemsize)
    )
    if message != ACK or flags & getattr(socket, "MSG_CTRUNC", 0):
        raise RuntimeError("The Klicky Bar is no longer waiting for this update")
    descriptors = []
    for level, kind, data in ancillary:
        if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
            received = array.array("i")
            received.frombytes(data[:len(data) - (len(data) % received.itemsize)])
            descriptors.extend(received.tolist())
    if len(descriptors) != 1:
        for descriptor in descriptors:
            os.close(descriptor)
        raise RuntimeError("The Klicky Bar did not transfer update lock ownership")
    return descriptors[0]


def confirm(socket_value, cli_value):
    cli = resolve_executable(cli_value)
    lock = None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(START_TIMEOUT)
            connection.connect(socket_value)
            lock = receive_lock_descriptor(connection)
            connection.settimeout(None)
            previous_handlers = {}
            pending_signals = []

            # The terminal sends Ctrl+C to the foreground process group. Record
            # signals here so a signal arriving during Popen is not lost; once
            # the updater exists, forward any pending signal to its process.
            def remember_signal(signum, _frame):
                pending_signals.append(signum)

            try:
                for signum in (signal.SIGINT, signal.SIGTERM):
                    previous_handlers[signum] = signal.signal(signum, remember_signal)
                try:
                    process = subprocess.Popen([cli, "update"], close_fds=True)
                    for signum in pending_signals:
                        try:
                            process.send_signal(signum)
                        except ProcessLookupError:
                            pass
                    code = process.wait()
                except OSError as error:
                    print(f"Could not run Klicky update: {error}", file=sys.stderr)
                    code = 127
            finally:
                for signum, handler in previous_handlers.items():
                    signal.signal(signum, handler)
            try:
                connection.sendall(struct.pack("!i", code))
            except OSError:
                pass
            return code
    finally:
        if lock is not None:
            os.close(lock)
        socket_path = Path(socket_value)
        try:
            socket_path.unlink()
        except FileNotFoundError:
            pass
        try:
            socket_path.parent.rmdir()
        except OSError:
            pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--launch", metavar="KLICKY")
    modes.add_argument("--confirm-update", nargs=2, metavar=("SOCKET", "KLICKY"))
    args = parser.parse_args()
    try:
        if args.confirm_update:
            return confirm(*args.confirm_update)
        return launch(args.launch)
    except (OSError, RuntimeError) as error:
        print(f"Klicky update: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
