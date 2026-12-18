"""TCP chat host/client with port 22 SSH compatibility, fallback, and auto-reconnect."""

from __future__ import annotations

import asyncio
import collections
import errno
import random
import shutil
import socket
import subprocess
import time
import uuid
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from chat.colors import ColorAllocator
from chat.discovery import (
    DISCOVERY_PORT,
    DiscoveredHost,
    DiscoveryResponder,
    detect_active_firewall,
    discover_host,
    get_primary_local_ip,
)
from chat.protocol import (
    MAX_HISTORY,
    decode_message,
    encode_message,
    make_chat_event,
    make_system_event,
)

DEFAULT_FALLBACK_PORTS: tuple[int, ...] = (2222, *range(2223, 2236), 0)
READ_LIMIT = 4 * 1024 * 1024  # 4 MiB line buffer for image chunks


def is_port_open(host: str, port: int, timeout: float = 0.25) -> bool:
    """Return True if a TCP service (e.g. sshd on 22) is listening."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        return sock.connect_ex((host, port)) == 0
    except OSError:
        return False
    finally:
        sock.close()


def find_free_local_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    return port


async def bind_tcp_server(
    client_cb: Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]],
    preferred_port: int | None = None,
) -> tuple[asyncio.Server, int]:
    """Bind a TCP server on port 2222 (or next free port) without conflicting with sshd:22."""
    candidates: list[int] = []
    if preferred_port is not None:
        candidates.append(preferred_port)
    else:
        candidates.extend(DEFAULT_FALLBACK_PORTS)

    last_exc: OSError | None = None
    for port in candidates:
        if port == 22 and is_port_open("127.0.0.1", 22):
            continue
        try:
            server = await asyncio.start_server(
                client_cb,
                host="0.0.0.0",
                port=port,
                reuse_address=True,
                limit=READ_LIMIT,
            )
            sockets = server.sockets
            bound_port = int(sockets[0].getsockname()[1]) if sockets else port
            return server, bound_port
        except OSError as exc:
            last_exc = exc
            if exc.errno in (errno.EADDRINUSE, errno.EACCES, errno.EPERM):
                continue
            continue

    raise OSError(f"Impossibile avviare il server TCP: {last_exc}")


@dataclass
class _ClientConn:
    client_id: str
    nick: str
    color: str
    writer: asyncio.StreamWriter


class ChatHost:
    """In-process TCP chat room host with 100-message ring buffer and LAN discovery."""

    def __init__(
        self,
        preferred_port: int | None = None,
        discovery_port: int = DISCOVERY_PORT,
    ) -> None:
        self.host_id = uuid.uuid4().hex
        self.preferred_port = preferred_port
        self.discovery_port = discovery_port
        self.port: int = 0
        self.ssh_port: int | None = 22 if is_port_open("127.0.0.1", 22) else None
        self._server: asyncio.Server | None = None
        self._responder: DiscoveryResponder | None = None
        self._clients: dict[str, _ClientConn] = {}
        self._colors = ColorAllocator()
        self._history: collections.deque[dict[str, Any]] = collections.deque(
            maxlen=MAX_HISTORY
        )
        self._img_buffers: dict[str, dict[str, Any]] = {}

    async def start(self) -> int:
        self._server, self.port = await bind_tcp_server(
            self._handle_client, preferred_port=self.preferred_port
        )
        self._responder = DiscoveryResponder(
            host_id=self.host_id,
            tcp_port=self.port,
            ssh_port=self.ssh_port,
            get_user_count=lambda: len(self._clients),
            discovery_port=self.discovery_port,
        )
        await self._responder.start()
        return self.port

    async def stop(self) -> None:
        if self._responder is not None:
            await self._responder.stop()
            self._responder = None

        for client in list(self._clients.values()):
            try:
                client.writer.close()
                await client.writer.wait_closed()
            except OSError:
                pass
        self._clients.clear()

        if self._server is not None:
            self._server.close()
            try:
                await self._server.wait_closed()
            except OSError:
                pass
            self._server = None

    def _users_payload(self) -> list[dict[str, str]]:
        return [
            {"id": c.client_id, "nick": c.nick, "color": c.color}
            for c in self._clients.values()
        ]

    async def _send_to(self, writer: asyncio.StreamWriter, payload: dict[str, Any]) -> None:
        try:
            writer.write(encode_message(payload))
            await writer.drain()
        except OSError:
            pass

    async def _broadcast(
        self, payload: dict[str, Any], exclude_id: str | None = None
    ) -> None:
        data = encode_message(payload)
        for cid, client in list(self._clients.items()):
            if cid == exclude_id:
                continue
            try:
                client.writer.write(data)
                await client.writer.drain()
            except OSError:
                pass

    def _unique_nick(self, desired: str, exclude_id: str | None = None) -> str:
        clean = desired.strip()[:24] or "user"
        existing = {
            c.nick for cid, c in self._clients.items() if cid != exclude_id
        }
        if clean not in existing:
            return clean
        suffix = 2
        while f"{clean}_{suffix}" in existing:
            suffix += 1
        return f"{clean}_{suffix}"

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        client_id = uuid.uuid4().hex[:12]
        conn: _ClientConn | None = None

        try:
            raw_hello = await asyncio.wait_for(reader.readline(), timeout=10.0)
            hello = decode_message(raw_hello) if raw_hello else None
            if hello and hello.get("type") == "probe":
                await self._send_to(
                    writer,
                    {
                        "type": "probe_ack",
                        "host_id": self.host_id,
                        "host_name": socket.gethostname(),
                        "port": self.port,
                        "ssh_port": self.ssh_port,
                        "started_at": self._responder.started_at
                        if self._responder
                        else time.time(),
                        "users": len(self._clients),
                    },
                )
                writer.close()
                return
            if not hello or hello.get("type") != "hello":
                writer.close()
                return

            nick = self._unique_nick(str(hello.get("nick") or "user"))
            color = self._colors.assign(client_id, nick)
            conn = _ClientConn(client_id=client_id, nick=nick, color=color, writer=writer)
            self._clients[client_id] = conn

            await self._send_to(
                writer,
                {
                    "type": "welcome",
                    "client_id": client_id,
                    "nick": nick,
                    "color": color,
                    "host_id": self.host_id,
                    "port": self.port,
                    "ssh_port": self.ssh_port,
                    "users": self._users_payload(),
                    "history": list(self._history),
                },
            )

            join_evt = make_system_event(f"{nick} è entrato nella stanza.")
            self._history.append(join_evt)
            await self._broadcast(join_evt, exclude_id=client_id)
            await self._broadcast({"type": "users", "users": self._users_payload()})

            while True:
                line = await reader.readline()
                if not line:
                    break
                msg = decode_message(line)
                if not msg:
                    continue

                mtype = msg.get("type")
                if mtype == "chat":
                    text = str(msg.get("text") or "")
                    if not text.strip():
                        continue
                    evt = make_chat_event(conn.nick, conn.color, text)
                    self._history.append(evt)
                    await self._broadcast(evt)

                elif mtype == "nick":
                    requested = str(msg.get("nick") or "").strip()
                    if not requested:
                        continue
                    old_nick = conn.nick
                    new_nick = self._unique_nick(requested, exclude_id=client_id)
                    if new_nick != old_nick:
                        conn.nick = new_nick
                        await self._send_to(
                            writer,
                            {"type": "nick_ack", "nick": new_nick, "color": conn.color},
                        )
                        evt = make_system_event(
                            f"{old_nick} ha cambiato nome in {new_nick}."
                        )
                        self._history.append(evt)
                        await self._broadcast(evt)
                        await self._broadcast(
                            {"type": "users", "users": self._users_payload()}
                        )

                elif mtype == "img_start":
                    transfer_id = str(msg.get("transfer_id") or "")
                    if not transfer_id:
                        continue
                    self._img_buffers[transfer_id] = {
                        "nick": conn.nick,
                        "color": conn.color,
                        "filename": str(msg.get("filename") or "image.png"),
                        "total_chunks": int(msg.get("total_chunks") or 0),
                        "chunks": [],
                        "ts": time.time(),
                    }
                    relay = {
                        "type": "img_start",
                        "transfer_id": transfer_id,
                        "nick": conn.nick,
                        "color": conn.color,
                        "filename": self._img_buffers[transfer_id]["filename"],
                        "total_chunks": self._img_buffers[transfer_id]["total_chunks"],
                        "ts": self._img_buffers[transfer_id]["ts"],
                    }
                    await self._broadcast(relay)

                elif mtype == "img_chunk":
                    transfer_id = str(msg.get("transfer_id") or "")
                    buf = self._img_buffers.get(transfer_id)
                    if buf is not None:
                        buf["chunks"].append(str(msg.get("data") or ""))
                    await self._broadcast(msg)

                elif mtype == "img_end":
                    transfer_id = str(msg.get("transfer_id") or "")
                    buf = self._img_buffers.pop(transfer_id, None)
                    await self._broadcast(msg)
                    if buf is not None:
                        full_b64 = "".join(buf["chunks"])
                        # Keep recent images in the 100-message ring buffer (up to 3 MiB b64).
                        if len(full_b64) <= 3 * 1024 * 1024:
                            self._history.append(
                                {
                                    "type": "image_snapshot",
                                    "transfer_id": transfer_id,
                                    "nick": buf["nick"],
                                    "color": buf["color"],
                                    "filename": buf["filename"],
                                    "data_b64": full_b64,
                                    "ts": buf["ts"],
                                }
                            )

                elif mtype == "ping":
                    await self._send_to(writer, {"type": "pong"})

                elif mtype == "leave":
                    break

        except (asyncio.TimeoutError, asyncio.CancelledError, OSError):
            pass
        finally:
            if conn is not None:
                self._clients.pop(client_id, None)
                self._colors.release(client_id)
                leave_evt = make_system_event(f"{conn.nick} ha lasciato la stanza.")
                self._history.append(leave_evt)
                await self._broadcast(leave_evt)
                await self._broadcast({"type": "users", "users": self._users_payload()})
            try:
                writer.close()
                await writer.wait_closed()
            except OSError:
                pass


class ChatClient:
    """Zero-config chat client with automatic host election, SSH tunnel fallback, and reconnect."""

    def __init__(
        self,
        nick: str,
        on_event: Callable[[dict[str, Any]], Awaitable[None]],
        preferred_port: int | None = None,
        use_ssh: bool = False,
        ssh_user: str | None = None,
        discovery_port: int = DISCOVERY_PORT,
    ) -> None:
        self.nick = nick
        self.color = "#89dceb"
        self.on_event = on_event
        self.preferred_port = preferred_port
        self.use_ssh = use_ssh
        self.ssh_user = ssh_user
        self.discovery_port = discovery_port

        self.local_host: ChatHost | None = None
        self.connected_host_ip: str = "127.0.0.1"
        self.connected_port: int = 0
        self.via_ssh: bool = False
        self.users: list[dict[str, str]] = []

        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._ssh_proc: subprocess.Popen[bytes] | None = None
        self._runner_task: asyncio.Task[None] | None = None
        self._closing = False
        self._img_incoming: dict[str, dict[str, Any]] = {}

    def start(self) -> None:
        self._closing = False
        self._runner_task = asyncio.create_task(self._lifecycle_loop())

    async def stop(self) -> None:
        self._closing = True
        if self._writer is not None:
            try:
                self._writer.write(encode_message({"type": "leave"}))
                await self._writer.drain()
            except OSError:
                pass
            try:
                self._writer.close()
                await self._writer.wait_closed()
            except OSError:
                pass
            self._writer = None

        self._stop_ssh_tunnel()

        if self._runner_task is not None:
            self._runner_task.cancel()
            try:
                await self._runner_task
            except asyncio.CancelledError:
                pass
            self._runner_task = None

        if self.local_host is not None:
            await self.local_host.stop()
            self.local_host = None

    def _stop_ssh_tunnel(self) -> None:
        if self._ssh_proc is not None:
            try:
                self._ssh_proc.terminate()
                self._ssh_proc.wait(timeout=1.5)
            except Exception:
                try:
                    self._ssh_proc.kill()
                except Exception:
                    pass
            self._ssh_proc = None

    async def _open_ssh_tunnel(self, host: DiscoveredHost) -> tuple[str, int] | None:
        if shutil.which("ssh") is None:
            return None
        local_port = find_free_local_port()
        target = f"{self.ssh_user}@{host.ip}" if self.ssh_user else host.ip
        cmd = [
            "ssh",
            "-N",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=4",
            "-o",
            "ExitOnForwardFailure=yes",
            "-L",
            f"127.0.0.1:{local_port}:127.0.0.1:{host.port}",
            target,
        ]
        try:
            self._ssh_proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            self._ssh_proc = None
            return None

        # Wait up to 3s for the forwarded local port to open.
        for _ in range(30):
            if self._ssh_proc.poll() is not None:
                self._ssh_proc = None
                return None
            if is_port_open("127.0.0.1", local_port, timeout=0.1):
                return ("127.0.0.1", local_port)
            await asyncio.sleep(0.1)

        self._stop_ssh_tunnel()
        return None

    async def _connect_once(self) -> bool:
        await self.on_event(
            make_system_event("Ricerca stanza chat sulla rete locale...")
        )
        host = await discover_host(
            discovery_port=self.discovery_port,
            tcp_port=self.preferred_port or 2222,
        )

        target_ip = "127.0.0.1"
        target_port = 0
        self.via_ssh = False

        if host is not None:
            if self.use_ssh and host.ssh_port:
                tun = await self._open_ssh_tunnel(host)
                if tun is not None:
                    target_ip, target_port = tun
                    self.via_ssh = True

            if target_port == 0:
                try:
                    self._reader, self._writer = await asyncio.wait_for(
                        asyncio.open_connection(host.ip, host.port, limit=READ_LIMIT),
                        timeout=3.0,
                    )
                    target_ip, target_port = host.ip, host.port
                except (OSError, asyncio.TimeoutError):
                    # Fallback to SSH port 22 tunnel if direct port is firewalled.
                    if host.ssh_port:
                        tun = await self._open_ssh_tunnel(host)
                        if tun is not None:
                            target_ip, target_port = tun
                            self.via_ssh = True

        if self._writer is None and target_port == 0:
            # No active host found: become the local host automatically.
            if self.local_host is None:
                self.local_host = ChatHost(
                    preferred_port=self.preferred_port,
                    discovery_port=self.discovery_port,
                )
                target_port = await self.local_host.start()
                target_ip = "127.0.0.1"
                lan_ip = get_primary_local_ip()
                await self.on_event(
                    make_system_event(
                        f"Nessun host trovato: avviato host locale su {lan_ip}:{target_port}/TCP"
                        + (" (sshd attivo su 22/TCP)." if self.local_host.ssh_port else ".")
                    )
                )
                fw = detect_active_firewall()
                if fw == "ufw":
                    await self.on_event(
                        make_system_event(
                            f"Firewall 'ufw' attivo: se gli altri non si connettono esegui: "
                            f"sudo ufw allow {target_port}/tcp && sudo ufw allow {self.discovery_port}/udp"
                        )
                    )
                elif fw == "firewalld":
                    await self.on_event(
                        make_system_event(
                            f"Firewall 'firewalld' attivo: se gli altri non si connettono esegui: "
                            f"sudo firewall-cmd --add-port={target_port}/tcp --add-port={self.discovery_port}/udp"
                        )
                    )
            else:
                target_port = self.local_host.port
                target_ip = "127.0.0.1"

        if self._writer is None:
            try:
                self._reader, self._writer = await asyncio.wait_for(
                    asyncio.open_connection(target_ip, target_port, limit=READ_LIMIT),
                    timeout=3.0,
                )
            except (OSError, asyncio.TimeoutError):
                self._stop_ssh_tunnel()
                return False

        self.connected_host_ip = host.ip if (host and self.via_ssh) else target_ip
        self.connected_port = host.port if (host and self.via_ssh) else target_port

        self._writer.write(encode_message({"type": "hello", "nick": self.nick}))
        await self._writer.drain()
        return True

    async def _read_loop(self) -> None:
        assert self._reader is not None
        while not self._closing:
            line = await self._reader.readline()
            if not line:
                break
            msg = decode_message(line)
            if not msg:
                continue

            mtype = msg.get("type")
            if mtype == "welcome":
                self.nick = str(msg.get("nick") or self.nick)
                self.color = str(msg.get("color") or self.color)
                self.users = list(msg.get("users") or [])
                await self.on_event(
                    {
                        "type": "status",
                        "nick": self.nick,
                        "color": self.color,
                        "host_ip": self.connected_host_ip,
                        "port": self.connected_port,
                        "via_ssh": self.via_ssh,
                        "is_host": self.local_host is not None,
                        "users": self.users,
                    }
                )
                for hist in msg.get("history") or []:
                    await self.on_event(hist)

            elif mtype == "nick_ack":
                self.nick = str(msg.get("nick") or self.nick)
                self.color = str(msg.get("color") or self.color)
                await self.on_event(
                    {
                        "type": "self_nick",
                        "nick": self.nick,
                        "color": self.color,
                    }
                )

            elif mtype == "users":
                self.users = list(msg.get("users") or [])
                await self.on_event(msg)

            elif mtype == "img_start":
                tid = str(msg.get("transfer_id") or "")
                self._img_incoming[tid] = {
                    "nick": str(msg.get("nick") or "user"),
                    "color": str(msg.get("color") or "#89dceb"),
                    "filename": str(msg.get("filename") or "image.png"),
                    "chunks": [],
                    "ts": float(msg.get("ts") or time.time()),
                }

            elif mtype == "img_chunk":
                tid = str(msg.get("transfer_id") or "")
                buf = self._img_incoming.get(tid)
                if buf is not None:
                    buf["chunks"].append(str(msg.get("data") or ""))

            elif mtype == "img_end":
                tid = str(msg.get("transfer_id") or "")
                buf = self._img_incoming.pop(tid, None)
                if buf is not None:
                    await self.on_event(
                        {
                            "type": "image_received",
                            "transfer_id": tid,
                            "nick": buf["nick"],
                            "color": buf["color"],
                            "filename": buf["filename"],
                            "data_b64": "".join(buf["chunks"]),
                            "ts": buf["ts"],
                        }
                    )

            elif mtype == "image_snapshot":
                await self.on_event(
                    {
                        "type": "image_received",
                        "transfer_id": str(msg.get("transfer_id") or ""),
                        "nick": str(msg.get("nick") or "user"),
                        "color": str(msg.get("color") or "#89dceb"),
                        "filename": str(msg.get("filename") or "image.png"),
                        "data_b64": str(msg.get("data_b64") or ""),
                        "ts": float(msg.get("ts") or time.time()),
                    }
                )

            else:
                await self.on_event(msg)

    async def _lifecycle_loop(self) -> None:
        while not self._closing:
            ok = await self._connect_once()
            if not ok:
                await asyncio.sleep(random.uniform(0.4, 1.0))
                continue

            try:
                await self._read_loop()
            except (asyncio.CancelledError, OSError):
                pass
            finally:
                if self._writer is not None:
                    try:
                        self._writer.close()
                        await self._writer.wait_closed()
                    except OSError:
                        pass
                    self._writer = None
                self._reader = None
                self._stop_ssh_tunnel()

            if self._closing:
                break

            await self.on_event(
                make_system_event("Connessione persa. Riconnessione automatica...")
            )
            await asyncio.sleep(random.uniform(0.3, 1.1))

    async def send_chat(self, text: str) -> None:
        if self._writer is None:
            return
        await self._send_raw({"type": "chat", "text": text})

    async def send_nick(self, new_nick: str) -> None:
        if self._writer is None:
            return
        await self._send_raw({"type": "nick", "nick": new_nick})

    async def switch_port(self, new_port: int) -> None:
        """Switch to a different TCP port cleanly, preserving host history if hosting."""
        self.preferred_port = new_port
        saved_history: list[dict[str, Any]] = []
        if self.local_host is not None:
            saved_history = list(self.local_host._history)
            await self.local_host.stop()
            self.local_host = ChatHost(
                preferred_port=new_port,
                discovery_port=self.discovery_port,
            )
            self.local_host._history.extend(saved_history)
            await self.local_host.start()

        if self._writer is not None:
            try:
                self._writer.close()
                await self._writer.wait_closed()
            except OSError:
                pass
            self._writer = None

    async def send_image_chunks(
        self,
        filename: str,
        chunks: list[str],
    ) -> None:
        if self._writer is None:
            return
        tid = uuid.uuid4().hex[:10]
        await self._send_raw(
            {
                "type": "img_start",
                "transfer_id": tid,
                "filename": filename,
                "total_chunks": len(chunks),
            }
        )
        for idx, chunk in enumerate(chunks):
            await self._send_raw(
                {
                    "type": "img_chunk",
                    "transfer_id": tid,
                    "seq": idx,
                    "data": chunk,
                }
            )
        await self._send_raw({"type": "img_end", "transfer_id": tid})

    async def _send_raw(self, payload: dict[str, Any]) -> None:
        if self._writer is None:
            return
        try:
            self._writer.write(encode_message(payload))
            await self._writer.drain()
        except OSError:
            pass
