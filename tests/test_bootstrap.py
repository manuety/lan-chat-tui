"""Tests for bootstrap dependency detection and distro handling."""

from __future__ import annotations

from chat import bootstrap


def test_find_missing_packages_fast_path(monkeypatch) -> None:
    monkeypatch.setattr(bootstrap.importlib.util, "find_spec", lambda name: object())
    assert bootstrap.find_missing_packages() == []
    assert bootstrap.ensure_dependencies() is True


def test_arch_install_prompts_and_runs_pacman(monkeypatch) -> None:
    calls: list[list[str]] = []

    monkeypatch.setattr(bootstrap, "detect_distro", lambda: "arch")
    monkeypatch.setattr(
        bootstrap,
        "find_missing_packages",
        lambda pkgs=bootstrap.REQUIRED_PACKAGES: (
            [bootstrap.REQUIRED_PACKAGES[0]] if not calls else []
        ),
    )
    monkeypatch.setattr(bootstrap, "_prompt_yes_no", lambda *a, **kw: True)

    class FakeRes:
        returncode = 0

    def fake_run(cmd: list[str], check: bool = False) -> FakeRes:
        calls.append(cmd)
        return FakeRes()

    monkeypatch.setattr(bootstrap.subprocess, "run", fake_run)
    assert bootstrap.ensure_dependencies() is True
    assert calls == [["sudo", "pacman", "-S", "--needed", "python-textual"]]


def test_debian_shows_apt_message_without_crashing(monkeypatch, capsys) -> None:
    monkeypatch.setattr(bootstrap, "detect_distro", lambda: "debian")
    monkeypatch.setattr(
        bootstrap,
        "find_missing_packages",
        lambda pkgs=bootstrap.REQUIRED_PACKAGES: [bootstrap.REQUIRED_PACKAGES[0]],
    )
    assert bootstrap.ensure_dependencies() is False
    err = capsys.readouterr().err
    assert "Debian/Ubuntu/Zorin OS" in err
    assert "apt install" in err
