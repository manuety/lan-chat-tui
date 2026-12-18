"""Tests for collision-free user colors and in-memory image handling."""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from chat.colors import PALETTE, ColorAllocator
from chat.images import (
    ReceivedImage,
    decode_image_b64,
    encode_image_to_chunks,
    extract_image_path,
    parse_dragged_path,
    render_halfblock_preview,
    save_image_to_downloads,
)


def test_color_allocator_avoids_collisions() -> None:
    alloc = ColorAllocator()
    assigned = [alloc.assign(f"u{i}", "Manu") for i in range(len(PALETTE))]
    assert len(set(assigned)) == len(PALETTE)
    freed_color = alloc.get("u0")
    alloc.release("u0")
    assert alloc.assign("new_u", "Manu") == freed_color


def test_dragged_path_parsing_and_image_roundtrip(tmp_path: Path, monkeypatch) -> None:
    img_dir = tmp_path / "my pics"
    img_dir.mkdir()
    img_path = img_dir / "test photo.png"
    Image.new("RGB", (8, 8), color=(255, 100, 50)).save(img_path)

    # Single-quoted, double-quoted, backslash-escaped, and file:// URI
    assert parse_dragged_path(f"'{img_path}'") == img_path
    assert parse_dragged_path(f'"{img_path}"') == img_path
    escaped = str(img_path).replace(" ", "\\ ")
    assert parse_dragged_path(escaped) == img_path
    assert parse_dragged_path(f"file://{img_path}") == img_path
    assert parse_dragged_path(f"'file://{img_path}'\r\n") == img_path
    assert parse_dragged_path(str(img_path)) == img_path
    assert extract_image_path(f"'{img_path}'") == img_path

    # Chunking and in-memory decode + half-block preview
    filename, chunks = encode_image_to_chunks(img_path, chunk_size=128)
    assert filename == "test photo.png"
    assert len(chunks) >= 1
    raw, w, h = decode_image_b64("".join(chunks))
    assert (w, h) == (8, 8)
    preview = render_halfblock_preview(raw, max_width=8, max_height_rows=4)
    assert "▀" in preview.plain

    # Explicit save to Downloads only when requested
    dl_dir = tmp_path / "Downloads"
    monkeypatch.setenv("XDG_DOWNLOAD_DIR", str(dl_dir))
    monkeypatch.setattr("chat.images.shutil.which", lambda _: None)

    rec = ReceivedImage(
        image_id="img1",
        sender="Alby",
        sender_color="#89dceb",
        filename=filename,
        raw_bytes=raw,
        width=w,
        height=h,
    )
    assert not dl_dir.exists()
    saved = save_image_to_downloads(rec)
    assert saved.exists()
    assert saved.parent == dl_dir
    assert saved.read_bytes() == raw
