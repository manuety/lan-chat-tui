"""Zero-config LAN/hotspot discovery using UDP broadcast, multicast, and optional mDNS."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import re
import socket
import struct
import subprocess
import time
from dataclasses import dataclass
from typing import Any

DISCOVERY_PORT = 22220
MULTICAST_GROUP = "239.255.77.77"
MDNS_SERVICE_TYPE = "_lan-chat._tcp.local."


@dataclass(frozen=True)
class DiscoveredHost:
    host_id: str
    ip: str
    port: int
    ssh_port: int | None
    host_name: str
    started_at: float
    users: int = 0


def get_primary_local_ip() -> str:
    """Best-effort detection of the outbound LAN IPv4 address."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("10.255.255.255", 1))
        ip = sock.getsockname()[0]
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    finally:
        sock.close()

    try:
        hostname_ip = socket.gethostbyname(socket.gethostname())
        if hostname_ip and not hostname_ip.startswith("127."):
            return hostname_ip
    except OSError:
        pass
    return "127.0.0.1"


def get_broadcast_addresses() -> list[str]:
    """Collect IPv4 broadcast addresses across active interfaces on Linux."""
    addrs: list[str] = ["255.255.255.255"]
    try:
        out = subprocess.check_output(
            ["ip", "-4", "-o", "addr", "show"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=1.5,
        )
        for match in re.finditer(r"\bbrd\s+(\d+\.\d+\.\d+\.\d+)", out):
            brd = match.group(1)
            if brd not in addrs:
                addrs.append(brd)
    except (OSError, subprocess.SubprocessError):
        pass
    return addrs


def _make_udp_socket(bind_port: int = 0, join_multicast: bool = False) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if hasattr(socket, "SO_REUSEPORT"):
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        except OSError:
            pass
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.bind(("", bind_port))
    sock.setblocking(False)

    if join_multicast:
        try:
            mreq = struct.pack(
                "4sl", socket.inet_aton(MULTICAST_GROUP), socket.INADDR_ANY
            )
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
        except OSError:
            pass
    return sock


class DiscoveryResponder:
    """Answers LAN discovery probes while a local chat host is running."""

    def __init__(
        self,
        host_id: str,
        tcp_port: int,
        ssh_port: int | None,
        get_user_count: Any,
        discovery_port: int = DISCOVERY_PORT,
    ) -> None:
        self.host_id = host_id
        self.tcp_port = tcp_port
        self.ssh_port = ssh_port
        self.get_user_count = get_user_count
        self.discovery_port = discovery_port
        self.started_at = time.time()
        self.host_name = socket.gethostname()
        self._sock: socket.socket | None = None
        self._task: asyncio.Task[None] | None = None
        self._zeroconf: Any = None
        self._zc_info: Any = None

    def _build_announce_payload(self) -> bytes:
        payload = {
            "type": "CHAT_HOST",
            "host_id": self.host_id,
            "host_name": self.host_name,
            "ip": get_primary_local_ip(),
            "port": self.tcp_port,
            "ssh_port": self.ssh_port,
            "started_at": self.started_at,
            "users": int(self.get_user_count()),
        }
        return json.dumps(payload, separators=(",", ":")).encode("utf-8")

    async def start(self) -> None:
        try:
            self._sock = _make_udp_socket(
                bind_port=self.discovery_port, join_multicast=True
            )
            self._task = asyncio.create_task(self._serve_loop())
        except OSError:
            # Non-fatal: TCP server still works even if UDP discovery port is blocked.
            self._sock = None

        self._start_mdns()

    def _start_mdns(self) -> None:
        if importlib.util.find_spec("zeroconf") is None:
            return
        try:
            from zeroconf import ServiceInfo, Zeroconf

            ip = get_primary_local_ip()
            zc = Zeroconf()
            info = ServiceInfo(
                MDNS_SERVICE_TYPE,
                f"{self.host_name}-{self.host_id[:6]}.{MDNS_SERVICE_TYPE}",
                addresses=[socket.inet_aton(ip)],
                port=self.tcp_port,
                properties={
                    "host_id": self.host_id,
                    "ssh_port": str(self.ssh_port or ""),
                    "started_at": str(self.started_at),
                },
            )
            zc.register_service(info)
            self._zeroconf = zc
            self._zc_info = info
        except Exception:
            self._zeroconf = None
            self._zc_info = None

    async def _serve_loop(self) -> None:
        assert self._sock is not None
        loop = asyncio.get_running_loop()
        while True:
            try:
                data, addr = await loop.sock_recvfrom(self._sock, 2048)
            except asyncio.CancelledError:
                break
            except OSError:
                await asyncio.sleep(0.1)
                continue

            try:
                msg = json.loads(data.decode("utf-8", errors="ignore"))
            except json.JSONDecodeError:
                continue

            if not isinstance(msg, dict) or msg.get("type") != "CHAT_DISCOVER":
                continue

            reply = self._build_announce_payload()
            try:
                await loop.sock_sendto(self._sock, reply, addr)
            except OSError:
                pass

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._zeroconf is not None:
            try:
                if self._zc_info is not None:
                    self._zeroconf.unregister_service(self._zc_info)
                self._zeroconf.close()
            except Exception:
                pass
            self._zeroconf = None
            self._zc_info = None


async def discover_host(
    timeout: float = 0.85,
    discovery_port: int = DISCOVERY_PORT,
    ignore_host_id: str | None = None,
    tcp_port: int = 2222,
) -> DiscoveredHost | None:
    """Probe the LAN/hotspot for an active chat host."""
    loop = asyncio.get_running_loop()
    sock = _make_udp_socket(bind_port=0, join_multicast=False)
    probe = json.dumps(
        {"type": "CHAT_DISCOVER", "pid": os.getpid()},
        separators=(",", ":"),
    ).encode("utf-8")

    targets = [(brd, discovery_port) for brd in get_broadcast_addresses()]
    targets.append((MULTICAST_GROUP, discovery_port))
    targets.append(("127.0.0.1", discovery_port))

    candidates: dict[str, DiscoveredHost] = {}

    async def _send_probes() -> None:
        for delay in (0.0, 0.25, 0.55):
            if delay > 0:
                await asyncio.sleep(delay)
            for target in targets:
                try:
                    await loop.sock_sendto(sock, probe, target)
                except OSError:
                    pass

    async def _recv_replies() -> None:
        deadline = loop.time() + timeout
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                break
            try:
                data, addr = await asyncio.wait_for(
                    loop.sock_recvfrom(sock, 4096),
                    timeout=remaining,
                )
            except (asyncio.TimeoutError, OSError):
                break

            try:
                msg = json.loads(data.decode("utf-8", errors="ignore"))
            except json.JSONDecodeError:
                continue

            if not isinstance(msg, dict) or msg.get("type") != "CHAT_HOST":
                continue

            host_id = str(msg.get("host_id", ""))
            if not host_id or host_id == ignore_host_id:
                continue

            port = int(msg.get("port", 0))
            if port <= 0:
                continue

            # Prefer the actual packet source IP on LAN over self-reported IP if non-loopback.
            sender_ip = addr[0]
            reported_ip = str(msg.get("ip") or sender_ip)
            ip = sender_ip if sender_ip and not sender_ip.startswith("127.") else reported_ip

            ssh_raw = msg.get("ssh_port")
            ssh_port = int(ssh_raw) if ssh_raw else None

            candidates[host_id] = DiscoveredHost(
                host_id=host_id,
                ip=ip,
                port=port,
                ssh_port=ssh_port,
                host_name=str(msg.get("host_name") or ip),
                started_at=float(msg.get("started_at") or time.time()),
                users=int(msg.get("users") or 0),
            )

    try:
        sender_task = asyncio.create_task(_send_probes())
        await _recv_replies()
        sender_task.cancel()
        try:
            await sender_task
        except asyncio.CancelledError:
            pass
    finally:
        sock.close()

    if not candidates:
        tcp_found = await _scan_tcp_subnet(
            port=tcp_port, ignore_host_id=ignore_host_id
        )
        if tcp_found is not None:
            return tcp_found
        return None

    # Deterministic election: earliest host wins.
    return min(candidates.values(), key=lambda h: (h.started_at, h.host_id))


async def _probe_tcp_host(
    ip: str,
    port: int,
    ignore_host_id: str | None = None,
) -> DiscoveredHost | None:
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(ip, port), timeout=0.35
        )
    except (OSError, asyncio.TimeoutError):
        return None

    try:
        writer.write(b'{"type":"probe"}\n')
        await writer.drain()
        line = await asyncio.wait_for(reader.readline(), timeout=0.35)
        msg = json.loads(line.decode("utf-8", errors="ignore"))
        if not isinstance(msg, dict) or msg.get("type") != "probe_ack":
            return None
        host_id = str(msg.get("host_id") or "")
        if not host_id or host_id == ignore_host_id:
            return None
        ssh_raw = msg.get("ssh_port")
        return DiscoveredHost(
            host_id=host_id,
            ip=ip,
            port=int(msg.get("port") or port),
            ssh_port=int(ssh_raw) if ssh_raw else None,
            host_name=str(msg.get("host_name") or ip),
            started_at=float(msg.get("started_at") or time.time()),
            users=int(msg.get("users") or 0),
        )
    except (OSError, asyncio.TimeoutError, json.JSONDecodeError, ValueError):
        return None
    finally:
        try:
            writer.close()
        except OSError:
            pass


async def _scan_tcp_subnet(
    port: int = 2222,
    ignore_host_id: str | None = None,
) -> DiscoveredHost | None:
    """Fallback /24 TCP probe on port 2222 when UDP broadcast/multicast is filtered."""
    ips: list[str] = ["127.0.0.1"]
    local_ip = get_primary_local_ip()
    if not local_ip.startswith("127.") and local_ip.count(".") == 3:
        prefix = local_ip.rsplit(".", 1)[0]
        ips.extend(
            f"{prefix}.{i}" for i in range(1, 255) if f"{prefix}.{i}" != local_ip
        )

    tasks = [
        asyncio.create_task(_probe_tcp_host(ip, port, ignore_host_id))
        for ip in ips
    ]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    hosts = [r for r in results if isinstance(r, DiscoveredHost)]
    if not hosts:
        return None
    return min(hosts, key=lambda h: (h.started_at, h.host_id))


def detect_active_firewall() -> str | None:
    """Return 'ufw' or 'firewalld' if active on systemd, else None."""
    for fw in ("ufw", "firewalld"):
        try:
            res = subprocess.run(
                ["systemctl", "is-active", "--quiet", fw],
                timeout=1.0,
                check=False,
            )
            if res.returncode == 0:
                return fw
        except (OSError, subprocess.SubprocessError):
            pass
    return None
