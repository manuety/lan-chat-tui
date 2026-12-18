"""Dependency bootstrapper for Arch Linux (pacman) and Debian/Zorin OS (apt).

Uses only Python standard library modules so it can run before any third-party
imports. Fast-path checks via ``importlib.util.find_spec`` take <2 ms when all
dependencies are already installed.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class PackageSpec:
    import_name: str
    arch_pkg: str
    debian_pkg: str
    pip_pkg: str


REQUIRED_PACKAGES: tuple[PackageSpec, ...] = (
    PackageSpec("textual", "python-textual", "python3-textual", "textual>=0.80.0"),
    PackageSpec("rich", "python-rich", "python3-rich", "rich>=13.0.0"),
    PackageSpec("PIL", "python-pillow", "python3-pil", "pillow>=10.0.0"),
)


def detect_distro() -> str:
    """Return 'arch', 'debian', or 'other'."""
    if Path("/etc/arch-release").exists() or shutil.which("pacman"):
        return "arch"
    if (
        Path("/etc/debian_version").exists()
        or shutil.which("apt-get")
        or shutil.which("apt")
    ):
        return "debian"
    return "other"


def find_missing_packages(
    packages: tuple[PackageSpec, ...] = REQUIRED_PACKAGES,
) -> list[PackageSpec]:
    """Return the subset of packages whose import_name cannot be found."""
    missing: list[PackageSpec] = []
    for pkg in packages:
        if importlib.util.find_spec(pkg.import_name) is None:
            missing.append(pkg)
    return missing


def _prompt_yes_no(prompt: str, default_yes: bool = True) -> bool:
    if not sys.stdin.isatty():
        return False
    suffix = "[S/n]" if default_yes else "[s/N]"
    try:
        answer = input(f"{prompt} {suffix} ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    if not answer:
        return default_yes
    return answer in {"s", "si", "sì", "y", "yes"}


def _install_with_pip(pip_pkgs: list[str]) -> bool:
    """Fallback installation via pip --user."""
    pip_cmd = shutil.which("pip3") or shutil.which("pip")
    if pip_cmd:
        cmd = [pip_cmd, "install", "--user", "--break-system-packages", *pip_pkgs]
    else:
        cmd = [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--user",
            "--break-system-packages",
            *pip_pkgs,
        ]
    print(f"[chat] Fallback pip: {' '.join(cmd)}")
    try:
        result = subprocess.run(cmd, check=False)
        return result.returncode == 0
    except OSError as exc:
        print(f"[chat] Errore esecuzione pip: {exc}", file=sys.stderr)
        return False


def _install_on_arch(missing: list[PackageSpec]) -> bool:
    arch_pkgs = [pkg.arch_pkg for pkg in missing]
    print(
        "[chat] Dipendenze mancanti rilevate su Arch Linux: "
        + ", ".join(arch_pkgs)
    )
    print(
        f"[chat] Verrà eseguito: sudo pacman -S --needed {' '.join(arch_pkgs)}"
    )
    if not _prompt_yes_no(
        "[chat] Vuoi installare i pacchetti mancanti con pacman (richiede sudo)?",
        default_yes=True,
    ):
        print(
            "[chat] Installazione annullata. Puoi installare manualmente con:\n"
            f"  sudo pacman -S --needed {' '.join(arch_pkgs)}",
            file=sys.stderr,
        )
        return False

    try:
        res = subprocess.run(
            ["sudo", "pacman", "-S", "--needed", *arch_pkgs],
            check=False,
        )
    except OSError as exc:
        print(f"[chat] Errore nell'avvio di pacman: {exc}", file=sys.stderr)
        res = None

    importlib.invalidate_caches()
    still_missing = find_missing_packages(tuple(missing))
    if not still_missing:
        return True

    if res is not None and res.returncode != 0:
        print(
            "[chat] pacman non ha completato l'installazione di tutti i moduli.",
            file=sys.stderr,
        )

    # Fallback to pip only for modules still missing (e.g., not packaged).
    pip_pkgs = [pkg.pip_pkg for pkg in still_missing]
    print(
        "[chat] Moduli ancora mancanti dopo pacman: "
        + ", ".join(p.import_name for p in still_missing)
    )
    if _prompt_yes_no(
        f"[chat] Vuoi provare il fallback con pip ({' '.join(pip_pkgs)})?",
        default_yes=True,
    ):
        _install_with_pip(pip_pkgs)
        importlib.invalidate_caches()
        return len(find_missing_packages(tuple(missing))) == 0

    return False


def _handle_debian(missing: list[PackageSpec]) -> bool:
    deb_pkgs = [pkg.debian_pkg for pkg in missing]
    pip_pkgs = [pkg.pip_pkg for pkg in missing]
    print(
        "[chat] Rilevato sistema Debian/Ubuntu/Zorin OS (pacman non disponibile).",
        file=sys.stderr,
    )
    print(
        "[chat] Dipendenze Python mancanti: "
        + ", ".join(p.import_name for p in missing),
        file=sys.stderr,
    )
    print(
        "[chat] Puoi installarle con apt:\n"
        f"  sudo apt update && sudo apt install -y {' '.join(deb_pkgs)}\n"
        "[chat] Oppure (se python3-textual non è nei repo della tua versione) con pip:\n"
        f"  pip install --user --break-system-packages {' '.join(pip_pkgs)}",
        file=sys.stderr,
    )
    return False


def ensure_dependencies(skip_check: bool = False) -> bool:
    """Verify Python >= 3.11 and required third-party packages.

    Returns True if the environment is ready to launch the TUI.
    """
    if sys.version_info < (3, 11):
        print(
            f"[chat] Python 3.11+ richiesto (trovato {sys.version.split()[0]}).",
            file=sys.stderr,
        )
        return False

    if skip_check:
        return True

    missing = find_missing_packages()
    if not missing:
        return True

    distro = detect_distro()
    if distro == "arch":
        return _install_on_arch(missing)
    if distro == "debian":
        return _handle_debian(missing)

    pip_pkgs = [pkg.pip_pkg for pkg in missing]
    print(
        "[chat] Sistema non Arch/Debian rilevato. Moduli mancanti: "
        + ", ".join(p.import_name for p in missing),
        file=sys.stderr,
    )
    print(
        "[chat] Installa con:\n"
        f"  pip install --user {' '.join(pip_pkgs)}",
        file=sys.stderr,
    )
    return False
