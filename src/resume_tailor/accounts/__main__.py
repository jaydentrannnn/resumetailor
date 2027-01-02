"""Manage a server's accounts from its own terminal.

``python -m resume_tailor.accounts <command>``:

- ``add NAME [--admin] [--email ADDRESS]``: a new account. The email is the one they
  sign in with at Cloudflare.
- ``list``: everyone, with their role, status and sign-ins.
- ``id NAME``: the name of their folder under ``people/``.
- ``link NAME ADDRESS``: a sign-in link that works once, for an hour.
- ``code NAME ADDRESS``: the connection code for their laptop app. It replaces the old one.
- ``pause NAME`` and ``resume NAME``: stop and allow sign-ins and background work.
- ``sign-out NAME``: end every sign-in, the laptop's too.
- ``run NAME MODULE [ARGS…]``: run one of the app's own modules as them, for repairs.

Links and codes are secrets, shown once. Nothing here is reachable through the web app.
"""

from __future__ import annotations

import argparse
import runpy
import sys

from resume_tailor import config
from resume_tailor.accounts import acting_as, store
from resume_tailor.link import settings as link_settings
from resume_tailor.web import access


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m resume_tailor.accounts")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add", help="a new account")
    add.add_argument("name")
    add.add_argument("--admin", action="store_true")
    add.add_argument("--email", help="what they sign in with at Cloudflare")
    commands.add_parser("list", help="everyone with an account")
    commands.add_parser("id", help="the name of their folder").add_argument("name")
    for name, text in (("link", "a one-use sign-in link"), ("code", "a laptop connection code")):
        command = commands.add_parser(name, help=text)
        command.add_argument("name")
        command.add_argument("address", help="the server's address, with https://")
    for name in ("pause", "resume", "sign-out"):
        commands.add_parser(name).add_argument("name")
    run = commands.add_parser("run", help="run one of the app's modules as them")
    run.add_argument("name")
    run.add_argument("module")
    run.add_argument("args", nargs=argparse.REMAINDER)
    return parser


def _list() -> None:
    for person in store.people():
        devices = store.devices(person.id)
        print(
            f"{person.name}  ({person.role}, {person.status})  "
            f"browsers: {devices['browser']}, laptop: {'yes' if devices['laptop'] else 'no'}"
        )


def _run_as(person: store.Person, module: str, args: list[str]) -> None:
    """Run ``module`` as its own command line would, with every path ``person``'s."""
    if not module.startswith("resume_tailor."):
        raise store.AccountError("Only the app's own modules, e.g. resume_tailor.content.data.")
    sys.argv = [module, *args]
    with acting_as(person.id):
        runpy.run_module(module, run_name="__main__", alter_sys=True)


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if not config.is_server():
        print("Accounts are only on a home server.", file=sys.stderr)
        return 1
    try:
        if args.command == "add":
            person = store.add_person(args.name, "admin" if args.admin else "member", args.email)
            print(f"Added {person.name}.")
            return 0
        if args.command == "list":
            _list()
            return 0
        person = store.find(args.name)
        if args.command == "id":
            print(person.id)
        elif args.command == "link":
            address = link_settings.checked_url(args.address)
            print(f"{address}/?t={store.issue(person.id, 'signin')}")
        elif args.command == "code":
            address = link_settings.checked_url(args.address)
            # Only the public address asks for Cloudflare's keys as well.
            keys = access.service_token() if address == access.public_address() else ("", "")
            print(link_settings.make_code(
                link_settings.Connection(address, store.issue(person.id, "laptop"), *keys)
            ))
        elif args.command == "run":
            _run_as(person, args.module, args.args)
        elif args.command == "sign-out":
            print(f"Ended {store.sign_out(person.id)} sign-ins of {person.name}.")
        else:
            store.set_status(person.id, "paused" if args.command == "pause" else "active")
            print(f"{person.name} is {'paused' if args.command == 'pause' else 'active'}.")
    except (store.AccountError, link_settings.LinkError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
