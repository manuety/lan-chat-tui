# Project Rules — `lan-chat-tui` (`chat`)

These rules apply to **every** code change made to `/home/manu/Projects/chat` (by Manu or any AI assistant):

1. **Test before pushing**:
   - Run `uv run --with pytest --with textual --with rich --with pillow pytest -v` and ensure all tests pass.
   - Run a headless Textual `ChatApp` smoke test (`app.run_test()`).
   - Clean up temporary `.venv`, `.pytest_cache`, and `uv.lock` afterwards.
2. **Bump version**:
   - Increment `version` in `pyproject.toml` and `__version__` in `src/chat/__init__.py`.
3. **Sync Git & GitHub**:
   - Commit with a clear message and `git push origin main` (`https://github.com/manuety/lan-chat-tui.git`).
4. **Sync local installation**:
   - Update `~/.local/share/lan-chat-tui` (`git fetch --depth 1 origin main && git reset --hard origin/main`) so `~/.local/bin/chat` immediately runs the latest version.
5. **Sync AUR package `chatui`** (if version bumped or PKGBUILD changed):
   ```bash
   # In a clone of ssh://aur@aur.archlinux.org/chatui.git
   git pull
   # PKGBUILD's pkgver() auto-extracts from git tags/commits
   makepkg --printsrcinfo > .SRCINFO
   git add PKGBUILD .SRCINFO
   git commit -m "Update to latest git"
   git push origin main
   ```
   *Note: Requires AUR account with SSH key. The `pkgver()` in PKGBUILD uses `git describe --tags --always` so version updates automatically.*
6. **Sync Obsidian Vault**:
   - Update the notes in `/home/manu/.obsidian/manu/Projects/lan-chat-tui/` (`README.md`, `ARCHITECTURE.md`, `CHANGELOG.md`, `RULES.md`) to reflect any new features, commands, protocol changes, or version bumps.
7. **Preserve core invariants**:
   - **Never** auto-save received images to `~/Downloads` or disk; keep them in memory (`ReceivedImage`) and only write to `Downloads` on explicit `/save` or button click (or `/dev/shm` temp file for `Vedi HD` cleaned up on exit).
   - Keep `bootstrap.py` 100% stdlib-only so it runs before any third-party imports.
   - Keep zero-config discovery working across LAN/hotspot (`22220/UDP`), TCP `/24` fallback (`2222/TCP`), and multiple local terminals (`127.0.0.1`).
