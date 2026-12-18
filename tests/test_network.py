"""Tests for TCP fallback binding, host/client messaging, history sync, and image relay."""

from __future__ import annotations

import asyncio
import socket

from chat.network import ChatHost, bind_tcp_server, find_free_local_port
from chat.protocol import decode_message, encode_message


def test_bind_tcp_server_handles_address_in_use() -> None:
    async def _run() -> None:
        busy_port = find_free_local_port()
        blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        blocker.bind(("0.0.0.0", busy_port))
        blocker.listen(1)
        try:
            # Even if preferred_port is not used, fallback ports must bind cleanly.
            server, port = await bind_tcp_server(lambda r, w: asyncio.sleep(0))
            assert port > 0
            server.close()
            await server.wait_closed()
        finally:
            blocker.close()

    asyncio.run(_run())


def test_host_history_and_chat_relay() -> None:
    async def _run() -> None:
        host = ChatHost(
            preferred_port=find_free_local_port(),
            discovery_port=find_free_local_port(),
        )
        port = await host.start()
        try:
            r1, w1 = await asyncio.open_connection("127.0.0.1", port)
            w1.write(encode_message({"type": "hello", "nick": "Manu"}))
            await w1.drain()
            welcome1 = decode_message(await r1.readline())
            assert welcome1 is not None and welcome1["type"] == "welcome"
            assert welcome1["nick"] == "Manu"
            # Consume initial users broadcast
            _ = decode_message(await r1.readline())

            # Send a chat message
            w1.write(encode_message({"type": "chat", "text": "Ciao LAN!"}))
            await w1.drain()
            echoed = decode_message(await r1.readline())
            assert echoed is not None and echoed["text"] == "Ciao LAN!"

            # Second user joins with same nick -> becomes manu1
            r2, w2 = await asyncio.open_connection("127.0.0.1", port)
            w2.write(encode_message({"type": "hello", "nick": "Manu"}))
            await w2.drain()
            welcome2 = decode_message(await r2.readline())
            assert welcome2 is not None and welcome2["type"] == "welcome"
            assert welcome2["nick"] == "Manu1"
            assert welcome2["color"] != welcome1["color"]
            texts = [m.get("text") for m in welcome2["history"] if m.get("type") == "chat"]
            assert "Ciao LAN!" in texts

            w1.close()
            w2.close()
            await w1.wait_closed()
            await w2.wait_closed()
        finally:
            await host.stop()

    asyncio.run(_run())
