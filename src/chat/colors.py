"""Session-consistent, collision-free user color assignment."""

from __future__ import annotations

import hashlib

# High-contrast colors readable on dark and light terminal themes.
PALETTE: tuple[str, ...] = (
    "#f9e2af",  # Warm Yellow
    "#89dceb",  # Cyan
    "#f5c2e7",  # Magenta / Pink
    "#a6e3a1",  # Green
    "#fab387",  # Orange
    "#89b4fa",  # Blue
    "#f38ba8",  # Coral Red
    "#cba6f7",  # Lavender
    "#94e2d5",  # Teal
    "#eba0ac",  # Rose
    "#b4befe",  # Periwinkle
    "#f2cdcd",  # Flamingo
)


class ColorAllocator:
    """Assigns distinct hex colors to connected users without collisions."""

    def __init__(self, palette: tuple[str, ...] = PALETTE) -> None:
        self._palette = palette
        self._assigned: dict[str, str] = {}

    def assign(self, user_id: str, nick: str | None = None) -> str:
        """Return an existing color for user_id or pick an unused one."""
        if user_id in self._assigned:
            return self._assigned[user_id]

        used = set(self._assigned.values())
        seed_source = (nick or user_id).encode("utf-8", errors="ignore")
        digest = hashlib.sha256(seed_source).digest()
        start_idx = digest[0] % len(self._palette)

        for offset in range(len(self._palette)):
            candidate = self._palette[(start_idx + offset) % len(self._palette)]
            if candidate not in used:
                self._assigned[user_id] = candidate
                return candidate

        # If more users than palette entries, cycle deterministically.
        fallback = self._palette[start_idx]
        self._assigned[user_id] = fallback
        return fallback

    def release(self, user_id: str) -> None:
        """Free a user's color when they disconnect."""
        self._assigned.pop(user_id, None)

    def get(self, user_id: str) -> str:
        return self._assigned.get(user_id, self._palette[0])
