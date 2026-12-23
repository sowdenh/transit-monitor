import socket

import run_local


def hold(port=0):
    """Take a port, the way another program would."""
    holder = socket.socket()
    holder.bind(("127.0.0.1", port))
    holder.listen()
    return holder, holder.getsockname()[1]


def test_uses_the_wanted_port_when_it_is_free():
    holder, port = hold()
    holder.close()
    assert run_local.usable_port(port, 1) == port


def test_uses_the_spare_port_when_the_wanted_one_is_taken():
    first, wanted = hold()
    second, spare = hold()
    second.close()
    with first:
        assert run_local.usable_port(wanted, spare) == spare


def test_finds_any_port_when_both_are_taken():
    first, wanted = hold()
    second, spare = hold()
    with first, second:
        assert run_local.usable_port(wanted, spare) not in (wanted, spare, 0)


def test_a_port_windows_refuses_is_skipped(monkeypatch):
    """WinError 10013 arrives in Python as a PermissionError."""
    class Refusing(socket.socket):
        def bind(self, address):
            if address[1] == 8080:
                raise PermissionError(10013, "access forbidden")
            super().bind(address)
    holder, spare = hold()
    holder.close()
    monkeypatch.setattr(run_local.socket, "socket", Refusing)
    assert run_local.usable_port(8080, spare) == spare
