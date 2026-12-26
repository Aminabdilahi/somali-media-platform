"""SnapCast entry point.

    SnapCast                      start the desktop application
    SnapCast --helper             start the system-tray USB helper (host side)
    SnapCast --open-drive         open SnapCast from a connected, trusted drive
    SnapCast cli <command> ...    command-line interface (see ``cli --help``)
"""

from __future__ import annotations

import argparse
import json
import sys


def _cli(argv: list[str]) -> int:
    from .core.context import create_context
    from .core.errors import SnapCastError
    from .detection.system_info import human_bytes

    p = argparse.ArgumentParser(prog="SnapCast cli", description="SnapCast USB Manager command line")
    p.add_argument("--home", help="SnapCast home directory on the drive")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("info", help="host and drive information")
    sc = sub.add_parser("scan", help="list installed applications")
    sc.add_argument("--all", action="store_true", help="include libraries/system packages")
    sub.add_parser("library", help="rescan and list the USB software library")
    sub.add_parser("catalog", help="list catalog applications for this OS")
    sub.add_parser("updates", help="check for updates")
    sub.add_parser("backups", help="list backups on the drive")
    vb = sub.add_parser("verify-backup", help="verify a backup's checksums")
    vb.add_argument("backup_id")
    ins = sub.add_parser("install", help="install a catalog application")
    ins.add_argument("app_id")
    ins.add_argument("--via", help="package source (apt, dnf, flatpak, snap, winget)")
    ins.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    rm = sub.add_parser("uninstall", help="uninstall an application by source and package id")
    rm.add_argument("source")
    rm.add_argument("package_id")
    rm.add_argument("--yes", action="store_true")
    a = p.parse_args(argv)

    ctx = create_context(a.home, check_network=a.cmd in ("info", "install", "updates"))
    out = lambda o: print(json.dumps(o, indent=2, default=str))  # noqa: E731
    try:
        if a.cmd == "info":
            d = ctx.drive_info()
            data = {"system": ctx.system.to_dict(), "drive": d.__dict__, "sources": list(ctx.sources)}
            if a.json:
                out(data)
            else:
                s = ctx.system
                print(f"{s.os_name} {s.os_version} ({s.arch.value}) on {s.hostname}")
                print(f"CPU: {s.cpu_model} x{s.cpu_cores}   RAM: {human_bytes(s.ram_total_bytes)}")
                print(f"Admin: {s.is_admin}   Network: {'online' if s.network_online else 'offline'}")
                print(f"Package sources: {', '.join(ctx.sources)}")
                print(f"Drive: {d.mount_point} ({d.filesystem}) removable={d.removable} "
                      f"free {human_bytes(d.free_bytes)} of {human_bytes(d.total_bytes)}")
        elif a.cmd == "scan":
            res = ctx.scanner.scan()
            apps = res.apps if a.all else res.applications
            if a.json:
                out([x.__dict__ for x in apps])
            else:
                for x in apps:
                    print(f"{x.name[:40]:40} {x.version[:20]:20} {x.source:9} {x.package_id[:50]}")
                print(f"\n{len(apps)} shown ({len(res.apps)} total) in {res.duration:.1f}s", file=sys.stderr)
                for k, v in res.errors.items():
                    print(f"warning: {k}: {v}", file=sys.stderr)
        elif a.cmd == "library":
            st = ctx.library.scan()
            items = ctx.db.library_items()
            if a.json:
                out(items)
            else:
                for i in items:
                    print(f"[{i['id']}] {i['os']:7} {i['category']:15} {i['name'][:30]:30} {i['version']:12} "
                          f"{i['format']:14} {human_bytes(i['size'])}")
                print(f"\n{st.total} item(s), {st.hashed} hashed, {st.removed} removed", file=sys.stderr)
        elif a.cmd == "catalog":
            apps = ctx.catalog.apps(ctx.system.os_family)
            if a.json:
                out(apps)
            else:
                for c in apps:
                    methods = [m.source_key for m in ctx.catalog.install_methods(c, ctx.sources)]
                    print(f"{c['id']:16} {c['name'][:30]:30} {c['category'][:26]:26} {','.join(methods) or '-'}")
        elif a.cmd == "updates":
            ctx.scanner.scan()
            chk = ctx.updater.check()
            if a.json:
                out([u.__dict__ for u in chk.updates])
            else:
                for u in chk.updates:
                    print(f"{u.app_name[:40]:40} {u.current_version:>18} -> {u.available_version:18} ({u.source})")
                for k, v in chk.errors.items():
                    print(f"warning: {k}: {v}", file=sys.stderr)
        elif a.cmd == "backups":
            bks = ctx.backup.sync()
            if a.json:
                out(bks)
            else:
                for b in bks:
                    print(f"{b['id'][:8]} {b['created']} {b['app_name'][:30]:30} {b['kinds']:40} {b['os']}/{b['arch']}")
        elif a.cmd == "verify-backup":
            b = next((x for x in ctx.backup.sync() if x["id"].startswith(a.backup_id)), None)
            if not b:
                print("backup not found", file=sys.stderr)
                return 2
            problems = ctx.backup.verify(b)
            print("OK" if not problems else "\n".join(problems))
            return 0 if not problems else 1
        elif a.cmd == "install":
            from .installer.engine import InstallRequest

            app = ctx.catalog.get(a.app_id)
            if not app:
                print(f"unknown catalog id: {a.app_id}", file=sys.stderr)
                return 2
            methods = ctx.catalog.install_methods(app, ctx.sources)
            m = next((x for x in methods if x.source_key == a.via), methods[0] if methods else None)
            if not m:
                print("no installation method available on this computer", file=sys.stderr)
                return 2
            plan = ctx.installer.plan(InstallRequest(app["name"], catalog_id=app["id"], source_key=m.source_key))
            return _confirm_and_run(plan.preview, a.yes, lambda: ctx.installer.execute(plan, on_output=print))
        elif a.cmd == "uninstall":
            src = ctx.sources.get(a.source)
            target = src.find_installed(a.package_id) if src else None
            if not target:
                print("not installed (or unknown source)", file=sys.stderr)
                return 2
            plan = ctx.uninstaller.plan(target)
            return _confirm_and_run(plan.preview, a.yes, lambda: ctx.uninstaller.execute(plan, on_output=print))
    except SnapCastError as e:
        print(f"error: {e.user_message}", file=sys.stderr)
        if e.detail:
            print(e.detail, file=sys.stderr)
        return 1
    finally:
        ctx.close()
    return 0


def _confirm_and_run(preview, yes: bool, action) -> int:
    print(f"== {preview.title} ==")
    if preview.summary:
        print(preview.summary)
    for c in preview.commands:
        print(f"  will run: {' '.join(c.argv)}" + ("   [administrator]" if c.needs_admin else ""))
    for x in preview.affected_packages[:40]:
        print(f"  - {x}")
    for w in preview.warnings:
        print(f"  ! {w}")
    if preview.integrity:
        print(f"  integrity: {preview.integrity}")
    if preview.blocked_reason:
        print(f"cannot continue: {preview.blocked_reason}", file=sys.stderr)
        return 1
    if not yes and input("Type 'yes' to continue: ").strip().lower() != "yes":
        print("cancelled")
        return 1
    res = action()
    print(res.message)
    if res.detail:
        print(res.detail)
    return 0 if res.ok else 1


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "cli":
        return _cli(argv[1:])
    if "--helper" in argv or "--open-drive" in argv:
        from .notifications.helper import run_helper

        return run_helper(open_drive="--open-drive" in argv, quiet_start="--quiet-start" in argv)
    home = None
    if "--home" in argv:
        i = argv.index("--home")
        home = argv[i + 1] if i + 1 < len(argv) else None
    from .ui.app import run_gui

    return run_gui(home)


if __name__ == "__main__":
    sys.exit(main())
