#!/usr/bin/env python3
"""Aperio v2 installer: the single shared implementation.

``install.sh`` and ``install.ps1`` are thin wrappers that find Python and
forward their arguments here, so macOS/Linux and Windows share one code
path, one set of exit codes, and one test suite. No network, no sudo,
and nothing outside the install prefix and the skill homes is written.
The installer never edits host settings or shell startup files; it only
copies files into the locations listed by ``--help``.

Exit codes (see docs/TESTING.md, "Installer exit-code contract"):
0 success, including ``--check`` when the installed version matches the
  source, and completed ``--dry-run`` runs;
1 failure after work started: for example a ``--check`` version
  mismatch, or an install/update that failed after its backup was
  taken -- even when the backup could not be moved back into place
  (the moved-aside library is restored instead, so a working install
  remains);
2 refusal or failure before guarantees apply: unsafe prefix, missing
  or invalid backup, refusing to overwrite a foreign skill file, a
  ``--rollback`` that could not complete, or conflicting modes.

Test-only fault injection: when APERIO_INSTALLER_FAULT is set to
"fail-launcher-and-backup-moves", renames of the launcher temp file
and of backup directories raise OSError. It exists only so tests can
exercise the restore paths without a shell; the installer never sets
it itself.
"""

from __future__ import annotations

import argparse
import os
import re
import secrets
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

MARKER = "aperio-v2-managed"
MIN_PYTHON = (3, 10)
BACKUP_KEEP = 5
BACKUP_GLOB = "aperio.backup.*"
FAULT_ENV = "APERIO_INSTALLER_FAULT"
FAULT_VALUE = "fail-launcher-and-backup-moves"
VERSION_PATTERN = re.compile(r'__version__\s*=\s*"([^"]+)"')


class InstallerError(Exception):
    """An installer failure with the exit code the contract assigns it."""

    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.message = message
        self.code = code


class Context:
    """Resolved paths and options for one installer run."""

    def __init__(self, root: Path, prefix: Path, skill_home: Path, home: Path,
                 layout: str, version: str, dry_run: bool, no_skill: bool) -> None:
        self.root = root
        self.prefix = prefix
        self.skill_home = skill_home
        self.home = home
        self.layout = layout
        self.version = version
        self.dry_run = dry_run
        self.no_skill = no_skill
        self.package_dir = root / "src" / "aperio"
        self.skill_source = root / "skill" / "aperio" / "SKILL.md"
        self.skill_refs = root / "skill" / "aperio" / "references"
        self.lib = prefix / "share" / "aperio"
        self.share = prefix / "share"
        self.bin_dir = prefix / "bin"
        self.bin_path = self.bin_dir / "aperio"
        self.launcher_path = self.bin_dir / "aperio_launcher.py"
        self.cmd_path = self.bin_dir / "aperio.cmd"

    def primary_launcher(self) -> Path:
        """The path a user runs: the script on POSIX, the .cmd on Windows."""
        if self.layout == "windows":
            return self.cmd_path
        return self.bin_path

    def skill_targets(self) -> list[Path]:
        """Skill homes to write: Claude always, Codex when it exists."""
        if self.no_skill:
            return []
        targets = [self.skill_home / "aperio"]
        codex_home = self.home / ".codex"
        if codex_home.is_dir():
            targets.append(codex_home / "skills" / "aperio")
        return targets


def _rename(src: Path, dst: Path) -> None:
    """Rename a file or directory, honouring the test-only fault hook."""
    name = str(src)
    if (os.environ.get(FAULT_ENV) == FAULT_VALUE
            and (".aperio-wrapper.tmp" in name or "aperio.backup." in name)):
        raise OSError("simulated rename failure (test-only fault injection)")
    os.replace(src, dst)


def _write_text(path: Path, value: str, dry_run: bool = False) -> None:
    """Write value plus a newline, atomically, or report it in a dry run."""
    if dry_run:
        print(f"would: write {path}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.tmp.{os.getpid()}"
    tmp.write_text(value + "\n", encoding="utf-8")
    try:
        _rename(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _home() -> Path:
    return Path(os.path.expanduser("~"))


def _resolve_prefix(raw: str) -> Path:
    if raw in ("", "/", "."):
        raise InstallerError(f"refusing unsafe prefix: {raw}", 2)
    resolved = Path(os.path.expanduser(raw)).resolve()
    if str(resolved) == resolved.anchor:
        raise InstallerError(f"refusing unsafe prefix: {raw}", 2)
    return resolved


def _source_version(root: Path) -> str:
    init = root / "src" / "aperio" / "__init__.py"
    try:
        text = init.read_text(encoding="utf-8")
    except OSError as exc:
        raise InstallerError(f"cannot read version from {init}: {exc}", 2) from exc
    match = VERSION_PATTERN.search(text)
    if not match:
        raise InstallerError(f"cannot determine version from {init}", 2)
    return match.group(1)


def _preflight(ctx: Context) -> None:
    missing = []
    if not ctx.package_dir.is_dir():
        missing.append(str(ctx.package_dir))
    if not (ctx.package_dir / "__init__.py").is_file():
        missing.append(str(ctx.package_dir / "__init__.py"))
    if not ctx.skill_source.is_file():
        missing.append(str(ctx.skill_source))
    if missing:
        raise InstallerError(
            "missing source file(s): " + ", ".join(missing)
            + "; run the installer from a clone of the repository", 2)


def _check_skill_overwrite(ctx: Context) -> None:
    for target in ctx.skill_targets():
        skill_file = target / "SKILL.md"
        if skill_file.is_file() and not (target / MARKER).is_file():
            raise InstallerError(
                f"refusing to overwrite existing {skill_file}. "
                "Move it aside or use --no-skill.", 2)


def _backup_name() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"aperio.backup.{stamp}.{os.getpid()}.{secrets.token_hex(4)}"


def _list_backups(share: Path) -> list[Path]:
    if not share.is_dir():
        return []
    return sorted(share.glob(BACKUP_GLOB), key=lambda p: p.name, reverse=True)


def _prune_backups(share: Path, keep: Path) -> None:
    """Keep the newest BACKUP_KEEP backups including the just-made one."""
    candidates = [b for b in _list_backups(share) if b != keep]
    for old in candidates[BACKUP_KEEP - 1:]:
        shutil.rmtree(old, ignore_errors=True)


def _create_backup(ctx: Context) -> Path | None:
    """Back up a previous managed install; None when there is none."""
    if not (ctx.lib / MARKER).is_file():
        return None
    ctx.share.mkdir(parents=True, exist_ok=True)
    backup = ctx.share / _backup_name()
    try:
        shutil.copytree(ctx.lib, backup, symlinks=False)
    except OSError as exc:
        shutil.rmtree(backup, ignore_errors=True)
        raise InstallerError(f"could not back up {ctx.lib}: {exc}", 1) from exc
    _prune_backups(ctx.share, keep=backup)
    return backup


def _clean_compiled(package_dir: Path) -> None:
    for current, dirs, files in os.walk(package_dir):
        if "__pycache__" in dirs:
            shutil.rmtree(Path(current) / "__pycache__", ignore_errors=True)
            dirs.remove("__pycache__")
        for name in files:
            if name.endswith(".pyc"):
                try:
                    (Path(current) / name).unlink()
                except OSError:
                    pass


def _launcher_text() -> str:
    return (
        "#!/usr/bin/env python3\n"
        '"""Aperio v2 launcher. Installed by install.py."""\n'
        "import sys\n"
        "from pathlib import Path\n"
        "sys.dont_write_bytecode = True\n"
        'sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "share" / "aperio"))\n'
        "from aperio.cli import main\n"
        "raise SystemExit(main())\n"
    )


def _write_launcher(ctx: Context) -> Path:
    """Write the launcher atomically and return the primary entry point."""
    ctx.bin_dir.mkdir(parents=True, exist_ok=True)
    tmp = ctx.bin_dir / ".aperio-wrapper.tmp"
    tmp.write_text(_launcher_text(), encoding="utf-8")
    try:
        if ctx.layout == "windows":
            target = ctx.launcher_path
            _rename(tmp, target)
            _write_text(
                ctx.cmd_path,
                '@echo off\nrem Aperio v2 launcher\npython "%~dp0aperio_launcher.py" %*',
            )
            return ctx.cmd_path
        _rename(tmp, ctx.bin_path)
        os.chmod(ctx.bin_path, 0o755)
        return ctx.bin_path
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _install_skill(ctx: Context, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ctx.skill_source, target / "SKILL.md")
    if ctx.skill_refs.is_dir():
        refs_dst = target / "references"
        refs_dst.mkdir(parents=True, exist_ok=True)
        for ref_file in sorted(ctx.skill_refs.glob("*.md")):
            shutil.copyfile(ref_file, refs_dst / ref_file.name)
    _write_text(target / "VERSION", ctx.version)
    _write_text(target / MARKER, MARKER)


def _remove_legacy_command(ctx: Context) -> bool:
    command_file = ctx.home / ".claude" / "commands" / "aperio.md"
    if command_file.is_file() and "Aperio v2" in _read_text(command_file):
        command_file.unlink()
        return True
    return False


def _self_check(ctx: Context) -> None:
    """Run the installed launcher's --version; fail clearly if it cannot."""
    if ctx.layout == "windows":
        if os.name == "nt":
            argv = ["cmd", "/c", str(ctx.cmd_path), "--version"]
        else:
            argv = [sys.executable, str(ctx.launcher_path), "--version"]
    else:
        argv = [str(ctx.bin_path), "--version"]
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=30)
    except OSError as exc:
        raise InstallerError(f"self-check failed: could not run {argv[0]}: {exc}", 1) from exc
    if result.returncode != 0 or f"aperio {ctx.version}" not in result.stdout:
        detail = (result.stdout + result.stderr).strip()
        message = (
            f"self-check failed: {argv[0]} --version did not report "
            f"aperio {ctx.version}"
        )
        if detail:
            message += f": {detail}"
        raise InstallerError(message, 1)


def _handle_install_failure(ctx: Context, backup: Path | None, exc: Exception) -> None:
    """Restore a backup after a failed install, then report the failure."""
    if backup is None:
        shutil.rmtree(ctx.lib, ignore_errors=True)
        for path in (ctx.bin_path, ctx.launcher_path, ctx.cmd_path):
            try:
                path.unlink()
            except OSError:
                pass
        raise InstallerError(f"install failed: {exc}; partial install removed", 1) from exc
    aside = Path(str(ctx.lib) + f".failed-restore.{os.getpid()}")
    shutil.rmtree(aside, ignore_errors=True)
    try:
        _rename(ctx.lib, aside)
    except OSError:
        raise InstallerError(
            f"update failed; could not move the partial {ctx.lib} aside: {exc}", 1) from exc
    try:
        _rename(backup, ctx.lib)
    except OSError:
        try:
            _rename(aside, ctx.lib)
        except OSError:
            pass
        raise InstallerError(
            f"update failed; could not restore {ctx.lib} from backup", 1) from exc
    shutil.rmtree(aside, ignore_errors=True)
    raise InstallerError(f"update failed; restored {ctx.lib} from backup", 1) from exc


def _print_summary(ctx: Context, primary: Path, skill_targets: list[Path]) -> None:
    print(f"installed Aperio {ctx.version}")
    print(f"  binary: {primary}")
    for index, target in enumerate(skill_targets):
        label = "skill" if index == 0 else "skill (codex)"
        print(f"  {label}:  {target}")
    bin_dir = str(ctx.bin_dir)
    path_dirs = os.environ.get("PATH", "").split(os.pathsep)
    if bin_dir in path_dirs:
        print(f"  PATH: {bin_dir} is already on PATH")
    elif ctx.layout == "windows":
        print(f"  note: add {bin_dir} to PATH, then open a new terminal")
    else:
        print(f"  note: add {bin_dir} to PATH")
        print(f'    export PATH="{bin_dir}:$PATH"')
    print("  next: aperio --version")


def _do_install(ctx: Context) -> int:
    _preflight(ctx)
    _check_skill_overwrite(ctx)
    targets = ctx.skill_targets()
    if ctx.dry_run:
        if (ctx.lib / MARKER).is_file():
            print(f"would: back up {ctx.lib} to a new backup under {ctx.share}")
        print(f"would: copy {ctx.package_dir} to {ctx.lib / 'aperio'}")
        print(f"would: write {ctx.lib / 'VERSION'}")
        print(f"would: write {ctx.lib / MARKER}")
        print(f"would: write {ctx.primary_launcher()}")
        for target in targets:
            print(f"would: write {target / 'SKILL.md'}")
        command_file = ctx.home / ".claude" / "commands" / "aperio.md"
        if not ctx.no_skill and command_file.is_file() and "Aperio v2" in _read_text(command_file):
            print(f"would: remove legacy {command_file}")
        print("dry run: no files changed")
        return 0
    backup = _create_backup(ctx)
    try:
        ctx.bin_dir.mkdir(parents=True, exist_ok=True)
        ctx.lib.mkdir(parents=True, exist_ok=True)
        package_dst = ctx.lib / "aperio"
        if package_dst.exists():
            shutil.rmtree(package_dst)
        shutil.copytree(ctx.package_dir, package_dst, symlinks=False)
        _clean_compiled(package_dst)
        _write_text(ctx.lib / "VERSION", ctx.version)
        _write_text(ctx.lib / MARKER, MARKER)
        primary = _write_launcher(ctx)
        for target in targets:
            _install_skill(ctx, target)
        if not ctx.no_skill:
            _remove_legacy_command(ctx)
        _self_check(ctx)
    except (OSError, InstallerError) as exc:
        _handle_install_failure(ctx, backup, exc)
    _print_summary(ctx, primary, targets)
    return 0


def _do_check(ctx: Context) -> int:
    version_file = ctx.lib / "VERSION"
    installed = version_file.read_text(encoding="utf-8").strip() if version_file.is_file() else "not installed"
    print(f"installed: {installed}")
    print(f"source:    {ctx.version}")
    if ctx.layout == "windows":
        launcher_ok = ctx.cmd_path.is_file()
    else:
        launcher_ok = ctx.bin_path.is_file() and os.access(ctx.bin_path, os.X_OK)
    if installed == ctx.version and launcher_ok:
        return 0
    return 1


def _do_rollback(ctx: Context) -> int:
    if not ctx.share.is_dir():
        raise InstallerError(f"no update backup found under {ctx.share} (no valid update backup)", 2)
    backup = next((b for b in _list_backups(ctx.share) if (b / MARKER).is_file()), None)
    if backup is None:
        raise InstallerError(f"no update backup found under {ctx.share} (no valid update backup)", 2)
    if ctx.dry_run:
        print(f"would: remove {ctx.lib}")
        print(f"would: restore {backup} to {ctx.lib}")
        return 0
    aside = Path(str(ctx.lib) + f".rollback-old.{os.getpid()}")
    shutil.rmtree(aside, ignore_errors=True)
    if ctx.lib.exists():
        try:
            _rename(ctx.lib, aside)
        except OSError as exc:
            raise InstallerError(
                f"could not move the current {ctx.lib} aside: {exc}", 2) from exc
    try:
        _rename(backup, ctx.lib)
    except OSError as exc:
        if aside.exists():
            try:
                _rename(aside, ctx.lib)
            except OSError:
                pass
        raise InstallerError(f"could not restore {backup} to {ctx.lib}: {exc}", 2) from exc
    shutil.rmtree(aside, ignore_errors=True)
    version_file = ctx.lib / "VERSION"
    version = version_file.read_text(encoding="utf-8").strip() if version_file.is_file() else ctx.version
    print(f"rolled back to {version}")
    return 0


def _remove_path(path: Path, dry_run: bool, is_dir: bool = False) -> None:
    if dry_run:
        print(f"would: remove {path}")
        return
    if is_dir:
        shutil.rmtree(path, ignore_errors=True)
    else:
        try:
            path.unlink()
        except OSError:
            pass
    print(f"removed {path}")


def _do_uninstall(ctx: Context) -> int:
    if (ctx.lib / MARKER).is_file():
        _remove_path(ctx.lib, ctx.dry_run, is_dir=True)
    else:
        print(f"not removing {ctx.lib}: marker missing")
    for path in (ctx.bin_path, ctx.launcher_path, ctx.cmd_path):
        if path.is_file() and "Aperio v2" in _read_text(path):
            _remove_path(path, ctx.dry_run)
    if not ctx.no_skill:
        for target in ctx.skill_targets():
            if (target / MARKER).is_file():
                for name in ("SKILL.md", "VERSION", MARKER):
                    candidate = target / name
                    if candidate.is_file():
                        _remove_path(candidate, ctx.dry_run)
                refs = target / "references"
                if refs.is_dir():
                    _remove_path(refs, ctx.dry_run, is_dir=True)
                if not ctx.dry_run:
                    try:
                        target.rmdir()
                    except OSError:
                        pass
                    print(f"removed Aperio files in {target}")
                else:
                    print(f"would: remove Aperio files in {target}")
        command_file = ctx.home / ".claude" / "commands" / "aperio.md"
        if command_file.is_file() and "Aperio v2" in _read_text(command_file):
            _remove_path(command_file, ctx.dry_run)
    for backup in _list_backups(ctx.share):
        if (backup / MARKER).is_file():
            _remove_path(backup, ctx.dry_run, is_dir=True)
    return 0


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="install.py",
        description=(
            "Install Aperio: copy src/aperio to <prefix>/share/aperio, "
            "write the aperio launcher to <prefix>/bin, and install the "
            "skill to the Claude skill home (and to Codex, when a Codex "
            "home exists). No network, no sudo, no host-settings or "
            "shell-startup edits. Run without options for a plain "
            "install, which always backs up a previous managed install "
            "first and then checks itself by running aperio --version."
        ),
    )
    parser.add_argument(
        "--prefix", default=None,
        help="install prefix (default: $HOME/.local or $APERIO_PREFIX)")
    parser.add_argument(
        "--no-skill", action="store_true",
        help="do not install the skill, and leave skill files alone on uninstall")
    parser.add_argument(
        "--dry-run", action="store_true",
        help="print actions without changing anything")
    parser.add_argument(
        "--check", action="store_true",
        help="report installed and source versions; no writes")
    parser.add_argument(
        "--update", action="store_true",
        help="back up the installed library, then install "
             "(a plain install does this backup too)")
    parser.add_argument(
        "--rollback", action="store_true",
        help="restore the most recent update backup")
    parser.add_argument(
        "--uninstall", action="store_true",
        help="remove files installed by this script, including backups")
    parser.add_argument(
        "--layout", choices=("posix", "windows"), default=None,
        help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def _run(args: argparse.Namespace) -> int:
    modes = [name for name, value in (
        ("--check", args.check), ("--update", args.update),
        ("--rollback", args.rollback), ("--uninstall", args.uninstall)) if value]
    if len(modes) > 1:
        raise InstallerError(
            f"{', '.join(modes)} cannot be combined; choose one mode.", 2)
    root = Path(__file__).resolve().parent
    home = _home()
    raw_prefix = args.prefix
    if raw_prefix is None:
        raw_prefix = os.environ.get("APERIO_PREFIX") or str(home / ".local")
    prefix = _resolve_prefix(raw_prefix)
    skill_home_raw = os.environ.get("APERIO_SKILL_HOME") or str(home / ".claude" / "skills")
    skill_home = Path(os.path.expanduser(skill_home_raw))
    layout = args.layout
    if layout is None:
        layout = "windows" if os.name == "nt" else "posix"
    version = _source_version(root)
    ctx = Context(root, prefix, skill_home, home, layout, version,
                  args.dry_run, args.no_skill)
    if args.check:
        return _do_check(ctx)
    if args.rollback:
        return _do_rollback(ctx)
    if args.uninstall:
        return _do_uninstall(ctx)
    return _do_install(ctx)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if sys.version_info < MIN_PYTHON:
        print(
            f"install.py: Python 3.10 or newer is required "
            f"(found {sys.version.split()[0]}).",
            file=sys.stderr)
        return 2
    try:
        return _run(args)
    except InstallerError as exc:
        print(f"install.py: {exc.message}", file=sys.stderr)
        return exc.code
    except OSError as exc:
        print(f"install.py: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
