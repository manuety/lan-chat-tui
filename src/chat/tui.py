"""Textual TUI for zero-config LAN chat with inline image previews and save buttons."""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Footer, Input, Static

from chat.images import (
    ReceivedImage,
    build_kitty_graphics_payload,
    decode_image_b64,
    encode_image_to_chunks,
    extract_image_path,
    render_halfblock_preview,
    save_image_to_downloads,
    supports_kitty_graphics,
)
from chat.network import ChatClient


def _fmt_ts(ts: float | None) -> str:
    dt = datetime.fromtimestamp(ts) if ts else datetime.now()
    return dt.strftime("%H:%M")


class ImageCard(Vertical):
    """In-memory image preview card with a clickable Save to Downloads button."""

    def __init__(
        self,
        image: ReceivedImage,
        ts: float | None = None,
        max_width: int = 100,
        max_height_rows: int = 40,
    ) -> None:
        super().__init__(classes="image-card")
        self.image = image
        self.ts = ts
        self.max_width = max_width
        self.max_height_rows = max_height_rows

    def compose(self) -> ComposeResult:
        header = Text()
        header.append(f"[{_fmt_ts(self.ts)}] ", style="dim")
        header.append(self.image.sender, style=f"bold {self.image.sender_color}")
        header.append(" -> ", style="dim")
        header.append(
            f"{self.image.filename} ({self.image.width}x{self.image.height}) ",
            style="bold",
        )
        header.append(f"[{self.image.image_id}]", style="bold cyan")
        yield Static(header, classes="image-header")

        preview = render_halfblock_preview(
            self.image.raw_bytes,
            max_width=self.max_width,
            max_height_rows=self.max_height_rows,
        )
        yield Static(preview, classes="image-preview")

        with Horizontal(classes="image-actions"):
            yield Button(
                "Salva in Downloads",
                id=f"save-{self.image.image_id}",
                variant="primary",
                classes="save-btn",
            )
            yield Button(
                "Vedi HD",
                id=f"view-{self.image.image_id}",
                variant="default",
                classes="view-btn",
            )
            yield Static(
                f"  /save {self.image.image_id} | /view {self.image.image_id}",
                id=f"status-{self.image.image_id}",
                classes="image-hint",
            )

    def mark_saved(self, path_str: str) -> None:
        btn = self.query_one(f"#save-{self.image.image_id}", Button)
        btn.label = "Salvata"
        btn.variant = "success"
        btn.disabled = True
        status = self.query_one(f"#status-{self.image.image_id}", Static)
        status.update(f"  Salvata in: {path_str}")


class ChatInput(Input):
    """Input widget that converts dragged/pasted image paths to /img <path>."""

    async def _on_paste(self, event: events.Paste) -> None:
        img_path = extract_image_path(event.text)
        if img_path is not None:
            event.stop()
            event.prevent_default()
            app = self.app
            if isinstance(app, ChatApp):
                await app._handle_command(f"/img {img_path}")
            return
        await super()._on_paste(event)


class ChatApp(App[None]):
    """Zero-config LAN Chat TUI."""

    CSS = """
    Screen {
        layout: vertical;
        background: #11111b;
        color: #cdd6f4;
    }

    #top-bar {
        height: 3;
        background: #181825;
        border-bottom: solid #313244;
        padding: 0 2;
        content-align: left middle;
    }

    #main-body {
        height: 1fr;
    }

    #chat-scroll {
        width: 1fr;
        height: 1fr;
        padding: 0 1;
        background: #11111b;
    }

    #users-panel {
        width: 18;
        background: #181825;
        border-left: solid #313244;
        padding: 1;
    }

    #users-title {
        text-style: bold;
        color: #89b4fa;
        margin-bottom: 1;
    }

    .msg-line {
        margin-bottom: 0;
        height: auto;
    }

    .image-card {
        border: round #45475a;
        background: #181825;
        padding: 0 1;
        margin: 1 0;
        height: auto;
    }

    .image-header {
        margin-bottom: 1;
    }

    .image-preview {
        margin-bottom: 1;
        height: auto;
    }

    .image-actions {
        height: 3;
        align: left middle;
    }

    .save-btn {
        min-width: 20;
    }

    .view-btn {
        min-width: 11;
        margin-left: 1;
    }

    .image-hint {
        color: #a6adc8;
        content-align: left middle;
        height: 3;
    }

    #chat-input {
        dock: bottom;
        border-top: solid #313244;
        background: #181825;
    }
    """

    BINDINGS = [
        Binding("ctrl+c", "quit_chat", "Esci", show=True),
        Binding("ctrl+l", "clear_log", "Pulisci", show=True),
    ]

    def __init__(
        self,
        nick: str,
        preferred_port: int | None = None,
        use_ssh: bool = False,
        ssh_user: str | None = None,
    ) -> None:
        super().__init__()
        self.initial_nick = nick
        self.preferred_port = preferred_port
        self.use_ssh = use_ssh
        self.ssh_user = ssh_user
        self.client: ChatClient | None = None
        self._images: dict[str, ReceivedImage] = {}
        self._image_order: list[str] = []
        self._image_counter = 0
        self._preview_tmp_files: list[Path] = []

    def compose(self) -> ComposeResult:
        yield Static(" LAN Chat — Connessione in corso...", id="top-bar")
        with Horizontal(id="main-body"):
            yield VerticalScroll(id="chat-scroll")
            with Vertical(id="users-panel"):
                yield Static("Utenti (0)", id="users-title")
                yield Static("", id="users-list")
        yield ChatInput(
            placeholder="Scrivi un messaggio, trascina un'immagine o usa /help...",
            id="chat-input",
        )
        yield Footer()

    async def on_mount(self) -> None:
        self.query_one("#chat-input", Input).focus()
        self.client = ChatClient(
            nick=self.initial_nick,
            on_event=self._handle_network_event,
            preferred_port=self.preferred_port,
            use_ssh=self.use_ssh,
            ssh_user=self.ssh_user,
        )
        self.client.start()

    async def action_quit_chat(self) -> None:
        if self.client is not None:
            await self.client.stop()
        for tmp in self._preview_tmp_files:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        self.exit()

    async def action_clear_log(self) -> None:
        scroll = self.query_one("#chat-scroll", VerticalScroll)
        await scroll.remove_children()

    def _append_rich(self, text: Text) -> None:
        scroll = self.query_one("#chat-scroll", VerticalScroll)
        scroll.mount(Static(text, classes="msg-line"))
        scroll.scroll_end(animate=False)

    def _append_system(self, message: str, ts: float | None = None) -> None:
        t = Text()
        t.append(f"[{_fmt_ts(ts)}] ", style="dim")
        t.append(f"* {message}", style="italic #a6adc8")
        self._append_rich(t)

    def _append_chat(
        self, nick: str, color: str, message: str, ts: float | None = None
    ) -> None:
        t = Text()
        t.append(f"[{_fmt_ts(ts)}] ", style="dim")
        t.append(nick, style=f"bold {color}")
        t.append(" -> ", style="dim #bac2de")
        t.append(message, style="#cdd6f4")
        self._append_rich(t)

    def _update_users_panel(self, users: list[dict[str, str]]) -> None:
        title = self.query_one("#users-title", Static)
        title.update(f"Utenti ({len(users)})")
        body = Text()
        for idx, u in enumerate(users):
            if idx > 0:
                body.append("\n")
            body.append("● ", style=u.get("color", "#89dceb"))
            body.append(u.get("nick", "user"), style="bold")
        self.query_one("#users-list", Static).update(body)

    def _update_top_bar(self, event: dict[str, Any]) -> None:
        role = "HOST" if event.get("is_host") else "CLIENT"
        via = " via SSH:22" if event.get("via_ssh") else ""
        t = Text()
        t.append(" LAN Chat ", style="bold #89b4fa")
        t.append(
            f"[{role} {event.get('host_ip')}:{event.get('port')}{via}] ",
            style="dim",
        )
        t.append("Tu: ", style="#a6adc8")
        t.append(
            str(event.get("nick", self.initial_nick)),
            style=f"bold {event.get('color', '#89dceb')}",
        )
        self.query_one("#top-bar", Static).update(t)

    async def _handle_network_event(self, event: dict[str, Any]) -> None:
        etype = event.get("type")
        if etype == "status":
            self._update_top_bar(event)
            self._update_users_panel(list(event.get("users") or []))

        elif etype == "self_nick":
            if self.client is not None:
                self._update_top_bar(
                    {
                        "is_host": self.client.local_host is not None,
                        "host_ip": self.client.connected_host_ip,
                        "port": self.client.connected_port,
                        "via_ssh": self.client.via_ssh,
                        "nick": event.get("nick"),
                        "color": event.get("color"),
                    }
                )

        elif etype == "users":
            self._update_users_panel(list(event.get("users") or []))

        elif etype == "system":
            self._append_system(str(event.get("text") or ""), event.get("ts"))

        elif etype == "chat":
            self._append_chat(
                str(event.get("nick") or "user"),
                str(event.get("color") or "#89dceb"),
                str(event.get("text") or ""),
                event.get("ts"),
            )

        elif etype == "image_received":
            data_b64 = str(event.get("data_b64") or "")
            if not data_b64:
                return
            try:
                raw_bytes, width, height = decode_image_b64(data_b64)
            except Exception as exc:
                self._append_system(f"Immagine ricevuta non valida: {exc}")
                return

            self._image_counter += 1
            image_id = f"img{self._image_counter}"
            rec = ReceivedImage(
                image_id=image_id,
                sender=str(event.get("nick") or "user"),
                sender_color=str(event.get("color") or "#89dceb"),
                filename=str(event.get("filename") or f"{image_id}.png"),
                raw_bytes=raw_bytes,
                width=width,
                height=height,
            )
            self._images[image_id] = rec
            self._image_order.append(image_id)

            scroll = self.query_one("#chat-scroll", VerticalScroll)
            avail_w = max(56, (scroll.size.width or self.size.width - 20) - 4)
            avail_h = max(28, (scroll.size.height or self.size.height - 6) - 6)
            card = ImageCard(
                rec,
                ts=event.get("ts"),
                max_width=avail_w,
                max_height_rows=avail_h,
            )
            await scroll.mount(card)
            scroll.scroll_end(animate=False)

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        btn_id = event.button.id or ""
        if btn_id.startswith("save-"):
            image_id = btn_id.removeprefix("save-")
            await self._save_image_by_id(image_id)
        elif btn_id.startswith("view-"):
            image_id = btn_id.removeprefix("view-")
            self._view_image_hd(image_id)

    def _view_image_hd(self, image_id: str | None = None) -> None:
        if not self._image_order:
            self._append_system("Nessuna immagine ricevuta da visualizzare.")
            return
        target_id = image_id or self._image_order[-1]
        rec = self._images.get(target_id)
        if rec is None:
            self._append_system(f"Immagine '{target_id}' non trovata.")
            return

        if supports_kitty_graphics():
            with self.suspend():
                sys.stdout.write("\x1b[2J\x1b[H")
                sys.stdout.flush()
                sys.stdout.buffer.write(build_kitty_graphics_payload(rec.raw_bytes))
                sys.stdout.buffer.write(
                    f"\n[{rec.image_id}] {rec.filename} ({rec.width}x{rec.height}) — Premi Invio per tornare alla chat...".encode(
                        "utf-8"
                    )
                )
                sys.stdout.buffer.flush()
                try:
                    input()
                except (EOFError, KeyboardInterrupt):
                    pass
            return

        if shutil.which("xdg-open"):
            shm_dir = Path("/dev/shm") if Path("/dev/shm").is_dir() else Path(tempfile.gettempdir())
            suffix = Path(rec.filename).suffix or ".png"
            fd, tmp_name = tempfile.mkstemp(prefix=f"chat_{rec.image_id}_", suffix=suffix, dir=shm_dir)
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(rec.raw_bytes)
                self._preview_tmp_files.append(tmp_path)
                subprocess.Popen(
                    ["xdg-open", str(tmp_path)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                self._append_system(
                    f"Apertura {rec.image_id} ({rec.width}x{rec.height}) in HD nel visualizzatore..."
                )
                return
            except OSError as exc:
                tmp_path.unlink(missing_ok=True)
                self._append_system(f"Errore apertura HD: {exc}")
                return

        with self.suspend():
            console = Console()
            cols = max(40, console.size.width - 2)
            rows = max(20, console.size.height - 4)
            console.print(
                render_halfblock_preview(
                    rec.raw_bytes, max_width=cols, max_height_rows=rows
                )
            )
            console.print(
                f"[{rec.image_id}] {rec.filename} ({rec.width}x{rec.height}) — Premi Invio per tornare alla chat..."
            )
            try:
                input()
            except (EOFError, KeyboardInterrupt):
                pass

    async def _save_image_by_id(self, image_id: str | None = None) -> None:
        if not self._image_order:
            self._append_system("Nessuna immagine ricevuta da salvare.")
            return

        target_id = image_id or self._image_order[-1]
        rec = self._images.get(target_id)
        if rec is None:
            self._append_system(f"Immagine '{target_id}' non trovata.")
            return

        if rec.saved_path is not None:
            self._append_system(f"{target_id} è già stata salvata in: {rec.saved_path}")
            return

        try:
            saved = save_image_to_downloads(rec)
        except OSError as exc:
            self._append_system(f"Errore nel salvataggio di {target_id}: {exc}")
            return

        for card in self.query(ImageCard):
            if card.image.image_id == target_id:
                card.mark_saved(str(saved))
                break

        self._append_system(f"Immagine {target_id} salvata in: {saved}")

    async def _send_image_path(self, raw_path: str) -> None:
        path = extract_image_path(raw_path)
        if path is None:
            self._append_system(f"File immagine non valido o non trovato: {raw_path}")
            return
        if self.client is None:
            return
        try:
            filename, chunks = encode_image_to_chunks(path)
        except OSError as exc:
            self._append_system(f"Errore lettura immagine: {exc}")
            return
        self._append_system(f"Invio immagine '{filename}' ({len(chunks)} chunk)...")
        await self.client.send_image_chunks(filename, chunks)

    async def on_paste(self, event: events.Paste) -> None:
        """Auto-send dragged/pasted image files immediately on drop."""
        if extract_image_path(event.text) is not None:
            event.stop()
            event.prevent_default()
            await self._send_image_path(event.text)

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        raw = event.value
        event.input.value = ""
        text = raw.strip()
        if not text:
            return

        # Auto-detect dragged/pasted image path BEFORE slash-command check
        # and route it through /img <path>.
        img_path = extract_image_path(text)
        if img_path is not None:
            await self._handle_command(f"/img {img_path}")
            return

        if text.startswith("/"):
            await self._handle_command(text)
            return

        if self.client is not None:
            await self.client.send_chat(text)

    async def _handle_command(self, line: str) -> None:
        parts = line.split(maxsplit=1)
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd == "/quit":
            await self.action_quit_chat()

        elif cmd == "/clear":
            await self.action_clear_log()

        elif cmd == "/users":
            if self.client is None or not self.client.users:
                self._append_system("Nessun utente connesso.")
            else:
                names = ", ".join(u.get("nick", "?") for u in self.client.users)
                self._append_system(f"Utenti connessi ({len(self.client.users)}): {names}")

        elif cmd == "/nick":
            if not arg:
                self._append_system("Uso: /nick <nuovo_nome>")
                return
            if self.client is not None:
                await self.client.send_nick(arg)

        elif cmd == "/img":
            if not arg:
                self._append_system("Uso: /img <percorso_immagine>")
                return
            await self._send_image_path(arg)

        elif cmd == "/save":
            await self._save_image_by_id(arg or None)

        elif cmd == "/port":
            cleaned = arg.strip().strip('"').strip("'")
            if not cleaned.isdigit():
                self._append_system("Uso: /port <numero> (es. /port 2222)")
                return
            port_num = int(cleaned)
            if not (1 <= port_num <= 65535):
                self._append_system("Porta non valida (usa un numero tra 1 e 65535).")
                return
            if self.client is not None:
                self._append_system(f"Cambio porta su {port_num}/TCP...")
                await self.client.switch_port(port_num)

        elif cmd == "/view":
            self._view_image_hd(arg or None)

        elif cmd == "/help":
            self._append_system(
                "Comandi: /users | /nick <nome> | /port <num> | /img <path> | /save [id] | /view [id] | /clear | /quit"
            )

        else:
            self._append_system(f"Comando sconosciuto: {cmd}. Usa /help.")
