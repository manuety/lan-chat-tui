"""CLI entrypoint for zero-config LAN chat."""

from __future__ import annotations

import argparse
import getpass
import os
import sys

from chat.bootstrap import ensure_dependencies


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="chat",
        description="Chat TUI zero-config sulla rete locale (LAN / hotspot).",
    )
    parser.add_argument(
        "--user",
        "-u",
        default=None,
        help="Nome utente da mostrare in chat (default: $USER).",
    )
    parser.add_argument(
        "--port",
        "-p",
        type=int,
        default=None,
        help="Porta TCP preferita per l'host (default: 22 se libera, altrimenti 2222+).",
    )
    parser.add_argument(
        "--ssh",
        action="store_true",
        help="Usa il tunneling SSH su porta 22/TCP quando disponibile.",
    )
    parser.add_argument(
        "--ssh-user",
        default=None,
        help="Utente SSH opzionale per il tunnel sulla porta 22.",
    )
    parser.add_argument(
        "--no-check",
        action="store_true",
        help="Salta il controllo iniziale dei pacchetti.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not ensure_dependencies(skip_check=args.no_check):
        return 1

    # Import TUI only after dependencies have been verified/installed.
    from chat.tui import ChatApp

    default_user = os.environ.get("USER") or getpass.getuser() or "user"
    nick = (args.user or default_user).strip() or "user"

    app = ChatApp(
        nick=nick,
        preferred_port=args.port,
        use_ssh=args.ssh,
        ssh_user=args.ssh_user,
    )
    try:
        app.run()
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
