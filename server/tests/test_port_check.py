"""The launchers' port check: scripts/require-free-ports.sh names whoever holds a port."""

import os
import shutil
import socket
import subprocess
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

import pytest

from tests.email.mailpit import free_port

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "require-free-ports.sh"
# Resolved once: some tests give the script a PATH on which bash itself would not be found
BASH = shutil.which("bash") or "/bin/bash"


def run_check(*ports: str, path: str | None = None) -> subprocess.CompletedProcess[str]:
    """Run the script with these arguments, optionally with a replaced PATH."""
    env = dict(os.environ)
    if path is not None:
        env["PATH"] = path
    return subprocess.run(  # noqa: S603 - fixed script, arguments chosen by the tests
        [BASH, str(SCRIPT), *ports],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


@contextmanager
def held_port() -> Generator[socket.socket]:
    """A listening socket on an unused port, held by this test process."""
    with socket.socket() as holder:
        holder.bind(("127.0.0.1", free_port()))
        holder.listen()
        yield holder


@contextmanager
def sleeper(*inherited: int) -> Generator[subprocess.Popen[bytes]]:
    """A child process that only waits, keeping the given descriptors open; always killed."""
    process = subprocess.Popen(["sleep", "60"], pass_fds=inherited)  # noqa: S603, S607
    try:
        yield process
    finally:
        process.kill()
        process.wait()


def fake_ss(directory: Path, body: str) -> str:
    """Write an `ss` stand-in running this bash body and return a PATH that holds only it."""
    stand_in = directory / "ss"
    stand_in.write_text(f"#!{BASH}\n{body}\n")
    stand_in.chmod(0o755)
    return str(directory)


def listen_line(*users: tuple[str, int]) -> str:
    """One `ss -ltnpH` line with these (name, process id) owners, none meaning not visible."""
    line = "LISTEN 0 2048 127.0.0.1:1 0.0.0.0:*"
    if not users:
        return line
    owners = ",".join(f'("{name}",pid={pid},fd=3)' for name, pid in users)
    return f"{line} users:({owners})"


def in_use(port: int, name: str, pid: int) -> str:
    """The expected report line for a port with a visible owner."""
    return f"Port {port} is in use by {name} (process {pid}). Stop it first: kill {pid}\n"


def own_name() -> str:
    """The process name the kernel, and so `ss`, shows for this test process."""
    return Path("/proc/self/comm").read_text().strip()


def test_free_ports_pass() -> None:
    """Unused ports exit 0 without output."""
    result = run_check(str(free_port()), str(free_port()))
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")


def test_held_port_names_the_holder() -> None:
    """A held port is reported with the holder's name and process id."""
    with held_port() as holder:
        port = holder.getsockname()[1]
        result = run_check(str(port))
    assert result.returncode == 1
    assert result.stderr == in_use(port, own_name(), os.getpid())


def test_every_held_port_gets_its_own_line() -> None:
    """All held ports are reported, not only the first one; free ones are not."""
    with held_port() as first, held_port() as second:
        ports = [first.getsockname()[1], second.getsockname()[1]]
        result = run_check(str(ports[0]), str(free_port()), str(ports[1]))
    assert result.returncode == 1
    assert result.stderr == "".join(in_use(port, own_name(), os.getpid()) for port in ports)


def test_ipv4_and_ipv6_listeners_give_one_line() -> None:
    """Two sockets on one port number are one report line."""
    with held_port() as holder, socket.socket(socket.AF_INET6) as other:
        port = holder.getsockname()[1]
        other.bind(("::1", port))
        other.listen()
        result = run_check(str(port))
    assert result.stderr == in_use(port, own_name(), os.getpid())


def test_shared_socket_names_the_parent() -> None:
    """A child sharing its parent's socket (uvicorn --reload) is not the one named."""
    with held_port() as holder, sleeper(holder.fileno()):
        port = holder.getsockname()[1]
        result = run_check(str(port))
    assert result.stderr == in_use(port, own_name(), os.getpid())


@pytest.mark.parametrize("child_first", [True, False])
def test_parent_is_named_in_either_ss_order(tmp_path: Path, child_first: bool) -> None:
    """The choice of the parent does not depend on the order `ss` lists the holders in."""
    with sleeper() as child:
        users = [("parent", os.getpid()), ("child", child.pid)]
        if child_first:
            users.reverse()
        path = fake_ss(tmp_path, f"echo '{listen_line(*users)}'")
        result = run_check("4000", path=path)
    assert result.stderr == in_use(4000, "parent", os.getpid())


def test_holder_of_another_user_is_still_reported(tmp_path: Path) -> None:
    """A listener whose owner `ss` cannot see fails the check."""
    path = fake_ss(tmp_path, f"echo '{listen_line()}'")
    result = run_check("4000", path=path)
    assert result.returncode == 1
    assert result.stderr == "Port 4000 is in use by a program of another user.\n"


def test_missing_ss_is_an_error(tmp_path: Path) -> None:
    """Without `ss` the check fails instead of calling the port free."""
    result = run_check(str(free_port()), path=str(tmp_path))
    assert result.returncode == 2
    assert "ss is not on PATH" in result.stderr


def test_failing_ss_is_an_error(tmp_path: Path) -> None:
    """A failing `ss` fails the check and its own message stays visible."""
    path = fake_ss(tmp_path, "echo 'netlink says no' >&2\nexit 1")
    result = run_check("4000", path=path)
    assert result.returncode == 2
    assert "netlink says no" in result.stderr
    assert "Could not check port 4000" in result.stderr


@pytest.mark.parametrize(
    "argument", ["http", "0", "65536", "99999999999999999999", "-1", "80 ", ""]
)
def test_argument_that_is_not_a_port_is_an_error(argument: str) -> None:
    """Anything but 1-65535 is refused, also after a valid port."""
    result = run_check(str(free_port()), argument)
    assert result.returncode == 2
    assert result.stderr == f"Not a port number (1-65535): '{argument}'\n"


def test_no_arguments_is_an_error() -> None:
    """Calling the script without ports is a usage error."""
    result = run_check()
    assert result.returncode == 2
    assert result.stderr.startswith("usage:")
