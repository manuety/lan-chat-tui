"""In-memory image chunking, terminal half-block preview, and on-demand Downloads export."""

from __future__ import annotations

import base64
import io
import os
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlparse

from PIL import Image
from rich.style import Style
from rich.text import Text

from chat.protocol import DEFAULT_CHUNK_SIZE

IMAGE_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".gif",
    ".bmp",
    ".tif",
    ".tiff",
}


@dataclass
class ReceivedImage:
    image_id: str
    sender: str
    sender_color: str
    filename: str
    raw_bytes: bytes
    width: int
    height: int
    saved_path: Path | None = None


def parse_dragged_path(raw: str) -> Path | None:
    """Parse a terminal-pasted or dragged file path (quotes, file://, escaped spaces)."""
    text = raw.strip()
    if not text:
        return None

    # Handle multi-line drag-and-drop pastes (take first non-empty line).
    if "\n" in text or "\r" in text:
        for line in text.splitlines():
            found = parse_dragged_path(line)
            if found is not None:
                return found

    # Strip outer quotes first so 'file:///...' or "file:///..." also works.
    unquoted = text
    if (unquoted.startswith("'") and unquoted.endswith("'")) or (
        unquoted.startswith('"') and unquoted.endswith('"')
    ):
        unquoted = unquoted[1:-1].strip()

    # Handle file:// URIs pasted by file managers (Dolphin, Nautilus, Thunar).
    if unquoted.startswith("file://"):
        parsed = urlparse(unquoted)
        candidate = Path(unquote(parsed.path)).expanduser()
        if candidate.is_file():
            return candidate
        return None

    # Try shell-style unquoting (handles '...' , "..." and \ ).
    try:
        parts = shlex.split(text)
        if len(parts) == 1:
            candidate = Path(parts[0]).expanduser()
            if candidate.is_file():
                return candidate
    except ValueError:
        pass

    # Fallback: unescape '\ ' and check raw unquoted path (handles unquoted spaces).
    for candidate_str in (unquoted.replace("\\ ", " "), unquoted):
        candidate = Path(candidate_str).expanduser()
        if candidate.is_file():
            return candidate
    return None


def extract_image_path(raw: str) -> Path | None:
    """Return a Path if raw text represents an existing image file, else None."""
    path = parse_dragged_path(raw)
    if path is None:
        return None
    if path.suffix.lower() in IMAGE_EXTENSIONS:
        return path
    # Also verify with Pillow in case the file has no extension.
    try:
        with Image.open(path) as img:
            img.verify()
        return path
    except Exception:
        return None


def encode_image_to_chunks(
    path: Path, chunk_size: int = DEFAULT_CHUNK_SIZE
) -> tuple[str, list[str]]:
    """Read image bytes and split base64-encoded chunks for transfer."""
    raw = path.read_bytes()
    b64 = base64.b64encode(raw).decode("ascii")
    # Base64 chunk size aligned to multiples of 4.
    b64_chunk = max(4, ((chunk_size * 4 // 3) // 4) * 4)
    chunks = [b64[i : i + b64_chunk] for i in range(0, len(b64), b64_chunk)]
    if not chunks:
        chunks = [""]
    return path.name, chunks


def decode_image_b64(data_b64: str) -> tuple[bytes, int, int]:
    """Decode base64 image bytes and read dimensions in memory."""
    raw = base64.b64decode(data_b64.encode("ascii"))
    with Image.open(io.BytesIO(raw)) as img:
        width, height = img.size
    return raw, width, height


def render_halfblock_preview(
    raw_bytes: bytes,
    max_width: int = 100,
    max_height_rows: int = 40,
) -> Text:
    """Render an image entirely in memory as high-res Unicode half-block Rich Text."""
    with Image.open(io.BytesIO(raw_bytes)) as img:
        rgb = img.convert("RGB")
        orig_w, orig_h = rgb.size
        if orig_w <= 0 or orig_h <= 0:
            return Text("[immagine vuota]")

        max_px_h = max_height_rows * 2
        scale = min(max_width / orig_w, max_px_h / orig_h, 1.0)
        new_w = max(1, int(round(orig_w * scale)))
        new_h = max(2, int(round(orig_h * scale)))
        if new_h % 2 != 0:
            new_h += 1

        resized = rgb.resize((new_w, new_h), Image.Resampling.LANCZOS)
        pixels = resized.load()
        assert pixels is not None

        text = Text()
        for y in range(0, new_h, 2):
            for x in range(new_w):
                r1, g1, b1 = pixels[x, y]
                r2, g2, b2 = pixels[x, y + 1] if y + 1 < new_h else (r1, g1, b1)
                style = Style(
                    color=f"#{r1:02x}{g1:02x}{b1:02x}",
                    bgcolor=f"#{r2:02x}{g2:02x}{b2:02x}",
                )
                text.append("▀", style=style)
            if y + 2 < new_h:
                text.append("\n")
        return text


def supports_kitty_graphics() -> bool:
    """Return True if the terminal supports the Kitty graphics protocol."""
    if os.environ.get("KITTY_WINDOW_ID"):
        return True
    term = os.environ.get("TERM", "").lower()
    term_prog = os.environ.get("TERM_PROGRAM", "").lower()
    return "kitty" in term or term_prog in {"ghostty", "wezterm"}


def build_kitty_graphics_payload(raw_bytes: bytes) -> bytes:
    """Encode image bytes as chunked Kitty graphics APC sequences (in memory)."""
    with Image.open(io.BytesIO(raw_bytes)) as img:
        buf = io.BytesIO()
        img.convert("RGBA").save(buf, format="PNG")
        png_bytes = buf.getvalue()

    b64 = base64.b64encode(png_bytes).decode("ascii")
    chunk_size = 4096
    chunks = [b64[i : i + chunk_size] for i in range(0, len(b64), chunk_size)]
    out: list[str] = []
    for idx, chunk in enumerate(chunks):
        more = 1 if idx < len(chunks) - 1 else 0
        if idx == 0:
            out.append(f"\x1b_Gf=100,a=T,m={more};{chunk}\x1b\\")
        else:
            out.append(f"\x1b_Gm={more};{chunk}\x1b\\")
    return "".join(out).encode("ascii")


def get_downloads_dir() -> Path:
    """Return ~/Downloads or xdg-user-dir DOWNLOAD if configured."""
    if shutil.which("xdg-user-dir"):
        try:
            out = subprocess.check_output(
                ["xdg-user-dir", "DOWNLOAD"],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=1.5,
            ).strip()
            if out:
                return Path(out).expanduser()
        except (OSError, subprocess.SubprocessError):
            pass

    xdg_env = os.environ.get("XDG_DOWNLOAD_DIR")
    if xdg_env:
        return Path(xdg_env).expanduser()

    return Path.home() / "Downloads"


def save_image_to_downloads(image: ReceivedImage) -> Path:
    """Persist a received image to Downloads only when explicitly requested."""
    downloads = get_downloads_dir()
    downloads.mkdir(parents=True, exist_ok=True)

    safe_name = Path(image.filename).name or f"{image.image_id}.png"
    stem = Path(safe_name).stem
    suffix = Path(safe_name).suffix or ".png"

    target = downloads / f"{stem}{suffix}"
    counter = 1
    while target.exists():
        target = downloads / f"{stem}_{counter}{suffix}"
        counter += 1

    target.write_bytes(image.raw_bytes)
    image.saved_path = target
    return target
