"""Is a game server up? Asks the server itself instead of pinging the machine.

Why not ping: an ICMP ping only says that the *machine* answers, not that Valheim (or any game) is running on it.
On Luna's setup the bot runs on the same machine as the game servers, so a ping would always say "online". Pings
are also often blocked by firewalls and need extra rights inside a Windows container.

So there are two kinds of checks:

* ``steam``: the Steam server query (A2S_INFO, UDP). Every Steam dedicated server answers it, also Valheim, ARK,
  Rust, 7 Days to Die, Satisfactory, Palworld ... The answer has the server name and the player count. Valheim
  answers on its query port, game port + 1 (game 2456 → query 2457): enter that one. Valheim servers started with ``-public 0`` or ``-crossplay`` don't answer
  Steam queries; use ``tcp`` on another port or leave them out.
* ``tcp``: "does something accept connections on this port?", for servers that speak TCP (Minecraft, Terraria,
  FiveM, web panels). No player count.

``host`` as the address means "the machine the bot runs on", also from inside a Docker container (see
:func:`resolve_address`).

Pure asyncio, no discord.py, so it can be tested on its own: ``python -m redbot.gameserver steam 127.0.0.1 2457``.
"""

from __future__ import annotations

import asyncio
import logging
import ipaddress
import os
import re
import socket
import struct
import subprocess
import sys
import time
from dataclasses import dataclass

log = logging.getLogger(__name__)

KINDS = ("auto", "steam", "tcp")
DEFAULT_TIMEOUT = 3.0
HOST_ALIAS = "host"

A2S_INFO = b"\xff\xff\xff\xffTSource Engine Query\x00"
SIMPLE_HEADER = b"\xff\xff\xff\xff"


@dataclass
class ServerStatus:
    online: bool
    checked_at: float
    players: int | None = None
    max_players: int | None = None
    name: str | None = None
    error: str | None = None   # why it counts as offline (for /redbot servers check and the log)
    address: str | None = None  # the IP that was actually asked
    method: str | None = None   # what answered, e.g. "steam:2457" (auto checks try that first next time)


class QueryError(Exception):
    pass


# ---------------------------------------------------------------------------------------------- the address
def _default_gateway() -> str | None:
    """The default gateway. Inside a Docker container that is the host machine."""
    try:
        if sys.platform == "win32":
            out = subprocess.run(["route", "print", "-4", "0.0.0.0"], capture_output=True, text=True,
                                 timeout=10).stdout
            match = re.search(r"^\s*0\.0\.0\.0\s+0\.0\.0\.0\s+(\d+\.\d+\.\d+\.\d+)", out, re.MULTILINE)
            return match.group(1) if match else None
        with open("/proc/net/route", encoding="ascii") as fh:
            for line in fh.readlines()[1:]:
                parts = line.split()
                if len(parts) > 2 and parts[1] == "00000000":
                    return socket.inet_ntoa(struct.pack("<L", int(parts[2], 16)))
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return None


def in_docker() -> bool:
    return bool(os.environ.get("REDBOT_DOCKER")) or os.path.exists("/.dockerenv")


_host_cache: tuple[float, str] | None = None


def host_address() -> str:
    """Where "host" points to: GAME_SERVER_HOST if set; in Docker host.docker.internal or the container's default
    gateway (the host's virtual network card); without Docker this machine (127.0.0.1)."""
    global _host_cache
    configured = os.environ.get("GAME_SERVER_HOST", "").strip()
    if configured:
        return configured
    if not in_docker():
        return "127.0.0.1"
    if _host_cache and time.time() - _host_cache[0] < 600:
        return _host_cache[1]
    try:
        address = socket.gethostbyname("host.docker.internal")
    except OSError:
        address = _default_gateway() or "127.0.0.1"
    _host_cache = (time.time(), address)
    return address


def is_public(ip: str) -> bool:
    """False for loopback, LAN (10.x, 192.168.x, ...), link-local, CGNAT and other non-internet addresses."""
    try:
        return ipaddress.ip_address(ip).is_global
    except ValueError:
        return False


PRIVATE_NOT_ALLOWED = ("is a private/LAN address. Only admins can add servers on the bot's machine or the local "
                       "network")


async def resolve_address(address: str) -> str:
    if address.strip().lower() == HOST_ALIAS:
        return await asyncio.to_thread(host_address)
    infos = await asyncio.get_running_loop().getaddrinfo(address, None, family=socket.AF_INET)
    return infos[0][4][0]


# ---------------------------------------------------------------------------------------------- Steam query
class _Udp(asyncio.DatagramProtocol):
    """Not "connected" to the server on purpose: some servers (seen with Valheim behind Docker's Windows NAT) answer
    from another address or port than the one that was asked, and a connected socket silently drops those answers.
    Luna's own status script (PowerShell UdpClient, unconnected) did get Valheim's answers."""

    def __init__(self) -> None:
        self.packets: asyncio.Queue[bytes | Exception] = asyncio.Queue()
        self.senders: list[tuple] = []

    def datagram_received(self, data: bytes, addr) -> None:
        self.senders.append(addr)
        self.packets.put_nowait(data)

    def error_received(self, exc: Exception) -> None:  # e.g. "port unreachable": nothing listens there
        self.packets.put_nowait(exc)


def _cstring(data: bytes, pos: int) -> tuple[str, int]:
    end = data.index(b"\x00", pos)
    return data[pos:end].decode("utf-8", "replace"), end + 1


def parse_info(data: bytes) -> dict:
    """Parse an A2S_INFO answer (after the 4 x 0xFF header)."""
    if not data or data[0] != 0x49:
        raise QueryError(f"unexpected answer type 0x{data[:1].hex() or '??'}")
    pos = 2  # type + protocol version
    name, pos = _cstring(data, pos)
    map_name, pos = _cstring(data, pos)
    _folder, pos = _cstring(data, pos)
    game, pos = _cstring(data, pos)
    pos += 2  # Steam app id (short)
    players, max_players, bots = data[pos], data[pos + 1], data[pos + 2]
    return {"name": name, "map": map_name, "game": game, "players": players, "max_players": max_players,
            "bots": bots}


async def query_steam(ip: str, port: int, timeout: float = DEFAULT_TIMEOUT) -> dict:
    """A2S_INFO, including the challenge step that servers use since 2020."""
    loop = asyncio.get_running_loop()
    transport, proto = await loop.create_datagram_endpoint(_Udp, local_addr=("0.0.0.0", 0))
    try:
        request = A2S_INFO
        deadline = loop.time() + timeout
        for _ in range(3):
            transport.sendto(request, (ip, port))
            try:
                packet = await asyncio.wait_for(proto.packets.get(), max(0.1, deadline - loop.time()))
            except asyncio.TimeoutError:
                raise QueryError(f"no answer within {timeout:g} s") from None
            if isinstance(packet, Exception):
                raise QueryError(f"port closed, nothing listens there ({packet})")
            if not packet.startswith(SIMPLE_HEADER):
                raise QueryError("answer in an unknown format")
            body = packet[4:]
            if body[:1] == b"\x41" and len(body) >= 5:  # challenge: ask again with it
                request = A2S_INFO + body[1:5]
                continue
            info = parse_info(body)
            sender = proto.senders[-1] if proto.senders else None
            if sender and tuple(sender[:2]) != (ip, port):
                info["answered_from"] = f"{sender[0]}:{sender[1]}"
            return info
        raise QueryError("server kept asking for a challenge")
    finally:
        transport.close()


async def check_tcp(ip: str, port: int, timeout: float = DEFAULT_TIMEOUT) -> None:
    try:
        _reader, writer = await asyncio.wait_for(asyncio.open_connection(ip, port), timeout)
    except asyncio.TimeoutError:
        raise QueryError(f"no answer within {timeout:g} s") from None
    except OSError as e:
        raise QueryError(f"connection refused or unreachable ({e.strerror or e})") from None
    writer.close()
    try:
        await writer.wait_closed()
    except OSError:
        pass


def describe(method: str, ip: str | None) -> str:
    """"steam:2457" + "172.20.0.1" -> "Steam query to 172.20.0.1:2457" (what people read in Discord and the log)."""
    kind, port = method.split(":")
    label = "Steam query to" if kind == "steam" else "TCP connection to"
    return f"{label} {ip or '?'}:{port}"


def auto_methods(port: int, last: str | None = None) -> list[str]:
    """What "auto" tries, always on exactly the port that was entered (Dominik: no guessing of other ports):
    the Steam query, then plain TCP."""
    methods = [f"steam:{port}", f"tcp:{port}"]
    if last in methods:
        methods.remove(last)
        methods.insert(0, last)
    return methods


async def _probe_method(method: str, ip: str, timeout: float) -> ServerStatus:
    kind, port = method.split(":")
    now = time.time()
    if kind == "steam":
        info = await query_steam(ip, int(port), timeout)
        if info.get("answered_from"):
            log.info("Steam query to %s:%s was answered from %s", ip, port, info["answered_from"])
        return ServerStatus(True, now, players=info["players"], max_players=info["max_players"] or None,
                            name=info["name"] or None, address=ip, method=method)
    await check_tcp(ip, int(port), timeout)
    return ServerStatus(True, now, address=ip, method=method)


async def probe(kind: str, address: str, port: int, timeout: float = DEFAULT_TIMEOUT,
                last_method: str | None = None, allow_private: bool = True) -> ServerStatus:
    """Check one server. kind "auto" tries the methods of :func:`auto_methods` until one answers.
    allow_private=False (servers added by members who aren't admins): only public internet addresses are asked,
    so nobody can use the bot to look into the host's own network."""
    now = time.time()
    if kind not in KINDS:
        return ServerStatus(False, now, error=f"unknown check type {kind!r}")
    try:
        ip = await resolve_address(address)
    except OSError as e:
        return ServerStatus(False, now, error=f"can't resolve {address}: {e}")
    if not allow_private and not is_public(ip):
        return ServerStatus(False, now, error=f"{address} ({ip}) {PRIVATE_NOT_ALLOWED}", address=ip)
    methods = auto_methods(port, last_method) if kind == "auto" else [f"{kind}:{port}"]
    errors = []
    for method in methods:
        try:
            return await _probe_method(method, ip, timeout)
        except (QueryError, OSError, IndexError, ValueError) as e:
            errors.append(f"{describe(method, ip)}: {e or type(e).__name__}")
    return ServerStatus(False, time.time(), error="; ".join(errors), address=ip)


def explain(status: ServerStatus, address: str, port: int) -> str | None:
    """A hint in plain words why a server counts as offline, from the errors of the single checks."""
    error = status.error or ""
    if status.online or not error or "private/LAN" in error:
        return None
    if error.startswith("can't resolve"):
        return f"The address `{address}` doesn't exist (typo?)."
    parts = error.split("; ")
    steam_silent = any(p.startswith("Steam query") and "no answer within" in p for p in parts)
    tcp_refused = any(p.startswith("TCP") and "refused" in p for p in parts)
    where = "this machine" if address.lower() == HOST_ALIAS else f"`{address}`"
    if steam_silent and tcp_refused:
        return (f"{where} ({status.address}) is reachable (it refused a TCP connection), but nothing replies on the "
                f"UDP port {port}. Either {port} isn't the query port (Valheim: game port + 1, e.g. 2457), or a "
                f"firewall drops UDP from the bot: allow UDP {port} inbound for all networks (on Windows also the "
                "Docker network). Or the game server doesn't answer Steam queries (Valheim with -public 0 or -crossplay).")
    if steam_silent:
        return (f"Nothing answers at {where} ({status.address}): wrong address or port, the machine is off, a "
                "firewall/router drops the packets, or the server is hidden (Valheim: started with -public 0 or "
                "-crossplay, it then doesn't answer status queries).")
    return None


def main() -> int:
    if len(sys.argv) != 4 or sys.argv[1] not in KINDS:
        print("usage: python -m redbot.gameserver auto|steam|tcp <address|host> <port>")
        return 2
    status = asyncio.run(probe(sys.argv[1], sys.argv[2], int(sys.argv[3])))
    print(status)
    hint = explain(status, sys.argv[2], int(sys.argv[3]))
    if hint:
        print(hint)
    return 0 if status.online else 1


if __name__ == "__main__":
    sys.exit(main())


def parse_address(text: str) -> tuple[str, int | None]:
    """ "host:2457" -> ("host", 2457), "2457" -> ("host", 2457), "example.org" -> ("example.org", None)."""
    text = text.strip()
    for prefix in ("steam://connect/", "http://", "https://"):
        if text.lower().startswith(prefix):
            text = text[len(prefix):]
    text = text.split("/")[0]
    if text.isdigit():
        return HOST_ALIAS, int(text)
    host, sep, port = text.rpartition(":")
    if sep and port.isdigit() and host:
        return host, int(port)
    return text, None
