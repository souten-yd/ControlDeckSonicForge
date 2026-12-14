from __future__ import annotations

import argparse
import json
import sys
import uvicorn

from .config import Settings, ensure_directories, load_settings
from .db import make_session_factory
from . import __version__
from . import setup as setup_service


SETUP_PROFILES = tuple(setup_service.PROFILE_COMPONENTS)
SETUP_COMPONENTS = tuple(component for component in setup_service.STATUS_COMPONENTS if component != "core")
ACCEPTABLE_TERMS = (setup_service.STABILITY_TERMS, setup_service.ACEMUSIC_LICENSE_ID, setup_service.SUPERTONIC_TERMS)

# ACE Music v1 Flash の出所（Community License 第 3 節: CLI は help か version に名前とアドレスを出す）。
ATTRIBUTION = (
    f"Music generation can use ACE Music ({setup_service.ACEMUSIC_SITE}): ACE Music v1 Flash, "
    f"{setup_service.ACEMUSIC_MODEL_URL} (ACE Music v1 Flash Community License)."
)


def _apply_arguments(parser: argparse.ArgumentParser, *, positional: bool) -> None:
    if positional:
        parser.add_argument(
            "profile",
            nargs="?",
            choices=SETUP_PROFILES,
            default="speech-essentials",
        )
    else:
        parser.add_argument(
            "--profile", choices=SETUP_PROFILES, default="speech-essentials"
        )
    parser.add_argument("--component", action="append", choices=SETUP_COMPONENTS)
    parser.add_argument(
        "--accept-term",
        action="append",
        choices=ACCEPTABLE_TERMS,
        default=[],
    )


def _apply_setup(settings: Settings, args: argparse.Namespace) -> dict:
    import asyncio

    factory = make_session_factory(settings)
    with factory() as session:
        return asyncio.run(
            setup_service.apply(
                settings,
                session,
                args.profile,
                args.component,
                accepted_terms=args.accept_term,
            )
        )


def _run_setup_apply(settings: Settings, args: argparse.Namespace) -> int:
    try:
        result = _apply_setup(settings, args)
    except setup_service.SetupError as exc:
        print(
            json.dumps(
                {"ok": False, "error": str(exc)},
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def doctor() -> int:
    settings = load_settings()
    info = setup_service.plan(settings, "speech-essentials")
    print(json.dumps({"ok": True, "read_only": True, **info}, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="sonic-forge", epilog=ATTRIBUTION)
    parser.add_argument("--version", action="version", version=f"sonic-forge {__version__}\n{ATTRIBUTION}")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve")
    sub.add_parser("doctor")
    setup = sub.add_parser("setup")
    setup_sub = setup.add_subparsers(dest="setup_command", required=True)
    setup_plan = setup_sub.add_parser("plan")
    setup_plan.add_argument(
        "profile", nargs="?", choices=SETUP_PROFILES, default="speech-essentials"
    )
    setup_plan.add_argument("--component", action="append", choices=SETUP_COMPONENTS)
    setup_apply = setup_sub.add_parser("apply")
    _apply_arguments(setup_apply, positional=True)
    setup_repair = setup_sub.add_parser("repair")
    setup_repair.add_argument("component", choices=SETUP_COMPONENTS)
    setup_repair.add_argument(
        "--accept-term",
        action="append",
        choices=ACCEPTABLE_TERMS,
        default=[],
    )
    purge = sub.add_parser("purge-ace-step", help="remove the retired ACE-Step runtime and weights (ACE Music is the only music engine)")
    purge.add_argument("--dry-run", action="store_true")
    provision = sub.add_parser("provision")
    _apply_arguments(provision, positional=False)
    args = parser.parse_args()
    settings = load_settings()
    ensure_directories(settings)
    if args.command == "doctor":
        return doctor()
    if args.command == "serve":
        uvicorn.run(
            "sonicforge.bootstrap:app",
            host=settings.host,
            port=settings.port,
            log_level="info",
            timeout_graceful_shutdown=15,
        )
        return 0
    if args.command == "purge-ace-step":
        removed = setup_service.purge_legacy_music(settings, dry_run=args.dry_run)
        print(json.dumps({"dry_run": args.dry_run, "removed": removed}, ensure_ascii=False, indent=2))
        return 0
    if args.command == "setup" and args.setup_command == "plan":
        result = setup_service.plan(settings, args.profile, args.component)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command == "setup" and args.setup_command == "repair":
        args.profile = "custom"
        args.component = [args.component]
        return _run_setup_apply(settings, args)
    if args.command == "setup" and args.setup_command == "apply":
        return _run_setup_apply(settings, args)
    if args.command == "provision":
        return _run_setup_apply(settings, args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
