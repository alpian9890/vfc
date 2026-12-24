"""Binary-only installer with trusted-prefix manifests and staged removal."""

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid

from vie import __version__
from vie.adapters.browser.provider import validate_elf
from vie.adapters.storage.config import ConfigStore
from vie.adapters.storage.files import atomic_write, check_dir, file_error, file_lock, read_bytes, owner_permissions
from vie.adapters.storage.paths import StatePaths
from vie.core.errors import AppError, ExitCode
from vie.presentation.prompts import Terminal


def digest(path: Path) -> str:
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise file_error("Target checksum harus regular file.")
        return hashlib.file_digest(handle, "sha256").hexdigest()


def outer_executable() -> Path | None:
    compiled = globals().get("__compiled__")
    if compiled is None:
        return None
    # Nuitka documents argv[0] as the outer onefile path; never sys.executable.
    candidate = Path(sys.argv[0])
    if not candidate.is_absolute():
        selected = shutil.which(str(candidate))
        if not selected:
            return None
        candidate = Path(selected)
    return candidate.resolve(strict=True)


def trusted_chain(path: Path) -> None:
    for directory in (path, *path.parents):
        try:
            info = directory.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISDIR(info.st_mode):
            raise file_error(f"Komponen prefix bukan direktori biasa: {directory}")
        # /tmp is allowed as a test/user prefix parent when sticky; not as managed prefix.
        if info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX:
            raise file_error(f"Parent prefix dapat ditulis pihak lain: {directory}")
        if os.geteuid() == 0 and info.st_uid != 0:
            raise file_error(f"Operasi root menolak prefix di bawah parent user-writable: {directory}")
        if os.geteuid() != 0 and info.st_uid not in {0, os.geteuid()}:
            raise file_error(f"Owner parent prefix tidak tepercaya: {directory}")


class Installation:
    def __init__(self, paths: StatePaths, terminal: Terminal):
        self.paths, self.terminal = paths, terminal

    def prefix(self, selected=None) -> Path:
        if selected is None:
            outer = outer_executable()
            if outer and outer.name == "vie" and outer.parent.name == "bin":
                selected = outer.parent.parent
        prefix = Path(selected or "/usr/local")
        if not prefix.is_absolute() or prefix == Path("/") or ".." in prefix.parts:
            raise file_error("Prefix harus path absolut yang spesifik, tanpa '..'.")
        trusted_chain(prefix)
        if prefix.exists() and prefix.stat().st_mode & 0o022:
            raise file_error("Prefix tidak boleh group/world writable.")
        return prefix

    def targets(self, prefix: Path) -> tuple[Path, Path]:
        return prefix / "bin" / "vie", prefix / "share" / "viefaucet" / "install.json"

    def manifest(self, prefix: Path, *, readonly: bool = False) -> dict | None:
        target, manifest = self.targets(prefix)
        trusted_chain(manifest.parent)
        owner = os.geteuid()
        if readonly and manifest.exists() and not manifest.is_symlink():
            owner = manifest.lstat().st_uid
            if owner not in {0, os.geteuid()}:
                raise file_error("Owner manifest tidak tepercaya.")
        raw = read_bytes(manifest, owner, private=False)
        if raw is None:
            return None
        try:
            info = manifest.lstat()
            if info.st_mode & 0o022:
                raise ValueError
            data = json.loads(raw)
            if type(data["schema_version"]) is not int or data["schema_version"] != 1 or data["mode"] != "binary" or data["prefix"] != str(prefix) or data["executable"] != str(target):
                raise ValueError
            if not re.fullmatch(r"[a-f0-9]{64}", data["binary_sha256"]):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise file_error("Manifest instalasi tidak valid/tidak tepercaya.") from None
        return data

    def writable(self, prefix: Path) -> None:
        existing = prefix
        while not existing.exists():
            existing = existing.parent
        if not os.access(existing, os.W_OK | os.X_OK):
            raise file_error(f"Tidak punya izin pada {existing}. Gunakan sudo vie install atau --prefix \"$HOME/.local\".")
        target, manifest = self.targets(prefix)
        for parent in (target.parent, manifest.parent):
            trusted_chain(parent)
            if parent.exists() and not os.access(parent, os.W_OK | os.X_OK):
                raise file_error(f"Tidak punya izin pada {parent}; gunakan sudo atau prefix user-local.")

    def verify_candidate(self, source: Path) -> str:
        if outer_executable() == source.resolve():
            return __version__
        if os.geteuid() == 0:
            raise file_error("Kandidat --binary asing tidak dieksekusi sebagai root. Uji/install kandidat sebagai user biasa atau gunakan self-install artifact vie yang sudah berjalan.")
        try:
            result = subprocess.run([str(source), "--version"], stdin=subprocess.DEVNULL,
                                    capture_output=True, timeout=10, check=False)
            output = result.stdout[:256].decode("ascii", "strict").strip()
            match = re.fullmatch(r"vie ([0-9][A-Za-z0-9.+-]*)", output)
            if result.returncode or not match:
                raise ValueError
            return match.group(1)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            raise file_error("Kandidat tidak lolos smoke test vie --version.") from None

    def install(self, *, prefix=None, binary=None, force=False, no_env=False, dry_run=False, shell=None) -> dict:
        prefix = self.prefix(prefix)
        target, manifest = self.targets(prefix)
        source = Path(binary) if binary is not None else outer_executable()
        if source is None:
            raise AppError("binary_required", "Mode source memerlukan --binary <artifact-vie>. Build belum dilakukan; source installer tidak disediakan MVP.", ExitCode.USAGE)
        if not source.is_absolute():
            source = source.absolute()
        validate_elf(source, allowed_owner=self.paths.user.uid)
        if source.stat().st_size > 1073741824:
            raise file_error("Kandidat executable melebihi batas 1 GiB.")
        self.writable(prefix)
        existing = self.manifest(prefix)
        if target.is_symlink():
            raise file_error("Executable target berupa symlink; instalasi ditolak.")
        if target.exists() and (not existing or digest(target) != existing["binary_sha256"]) and not force:
            raise file_error("Target asing/berubah; ditolak tanpa --force yang eksplisit.")
        if self.paths.root.exists():
            self.paths.check()
        plan = {"prefix": str(prefix), "executable": str(target), "source": str(source),
                "manifest": str(manifest), "state": str(self.paths.root), "owner": self.paths.user.name,
                "dry_run": dry_run, "candidate_verification": "not_checked" if dry_run else "required"}
        if dry_run:
            return plan
        # Check candidate before mutating target prefix, including when upgrading self.
        version = self.verify_candidate(source)
        prefix.mkdir(mode=0o755, parents=True, exist_ok=True)
        target.parent.mkdir(mode=0o755, exist_ok=True)
        manifest.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        trusted_chain(target.parent)
        trusted_chain(manifest.parent)
        with file_lock(manifest.parent / ".install.lock", os.geteuid(), os.getegid()):
            current = self.manifest(prefix)
            if target.is_symlink() or (target.exists() and (not current or digest(target) != current["binary_sha256"]) and not force):
                raise file_error("Target berubah setelah preflight; instalasi dibatalkan.")
            backup = target.with_name(f".vie-backup-{uuid.uuid4().hex}")
            descriptor, temporary = tempfile.mkstemp(prefix=".vie-install-", dir=target.parent)
            moved_old = False
            published = committed = False
            old_manifest = read_bytes(manifest, os.geteuid(), private=False)
            source_checksum = digest(source)
            try:
                with os.fdopen(descriptor, "wb") as output:
                    source_fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW)
                    with os.fdopen(source_fd, "rb") as input_file:
                        shutil.copyfileobj(input_file, output, 262144)
                    os.fchmod(output.fileno(), 0o755)
                    output.flush()
                    os.fsync(output.fileno())
                checksum = digest(Path(temporary))
                if checksum != source_checksum:
                    raise file_error("Kandidat berubah saat disalin; instalasi dibatalkan.")
                if target.exists():
                    os.replace(target, backup)
                    moved_old = True
                os.replace(temporary, target)
                published = True
                record = {"schema_version": 1, "app_version": version, "commit_sha": None,
                          "mode": "binary", "prefix": str(prefix), "executable": str(target),
                          "binary_sha256": checksum, "installed_at": datetime.now(timezone.utc).isoformat(),
                          "installed_by_uid": os.geteuid()}
                atomic_write(manifest, json.dumps(record, indent=2).encode(), os.geteuid(), os.getegid(), mode=0o644)
                committed = True
            except BaseException:
                try:
                    if published:
                        target.unlink(missing_ok=True)
                    if moved_old:
                        os.replace(backup, target)
                        moved_old = False
                    if old_manifest is not None:
                        atomic_write(manifest, old_manifest, os.geteuid(), os.getegid(), mode=0o644)
                    elif manifest.exists():
                        manifest.unlink()
                except OSError:
                    raise AppError("install_recovery", f"Rollback belum selesai. Periksa {target}, {manifest}, dan backup {backup}; jangan hapus backup sebelum dipulihkan.", ExitCode.IO) from None
                raise
            finally:
                Path(temporary).unlink(missing_ok=True)
                if committed and moved_old:
                    backup.unlink(missing_ok=True)
        try:
            # Keep lock order prefix -> state, including a recheck after publication.
            with file_lock(manifest.parent / ".install.lock", os.geteuid(), os.getegid()):
                current = self.manifest(prefix)
                if not current or current["binary_sha256"] != checksum or not target.exists() or digest(target) != checksum:
                    raise file_error("Instalasi berubah sebelum inisialisasi state.")
                ConfigStore(self.paths).initialize()
                if not no_env:
                    user = self.paths.user
                    if not self.paths.env.exists() and not self.paths.env.is_symlink():
                        key = (shell or {}).get("CLOAKBROWSER_LICENSE_KEY", "")
                        if any(c in key for c in ("\r", "\n", '"')):
                            raise file_error("License env tidak dapat disimpan dalam format yang didukung.")
                        content = f'CLOAKBROWSER_LICENSE_KEY="{key}"\n' if "CLOAKBROWSER_LICENSE_KEY" in (shell or {}) else "# Environment privat vie; nilai shell menang.\n"
                        atomic_write(self.paths.env, content.encode(), user.uid, user.gid)
        except (AppError, OSError):
            raise AppError("state_setup_failed", f"Tahap publikasi program selesai, tetapi inisialisasi state gagal/instalasi berubah. Periksa {target}, ownership/config, lalu ulangi; sesi lama dipertahankan.", ExitCode.IO) from None
        return {**plan, "version": version, "sha256": checksum, "candidate_verification": "OK"}

    def uninstall(self, *, prefix=None, yes=False, keep_config=False, dry_run=False) -> dict:
        prefix = self.prefix(prefix)
        target, manifest = self.targets(prefix)
        existing = self.manifest(prefix)
        self.writable(prefix)
        if target.is_symlink() or (target.exists() and (not existing or digest(target) != existing["binary_sha256"])):
            raise file_error("Executable asing/berubah atau manifest hilang; penghapusan ditolak.")
        has_state = self.paths.check()
        planned = [str(path) for path in (target, manifest) if path.exists()]
        if has_state and not keep_config:
            planned.append(str(self.paths.root))
        result = {"prefix": str(prefix), "targets": planned, "keep_config": keep_config, "dry_run": dry_run}
        if dry_run or not planned:
            return result
        if not yes:
            self.terminal.say("Target penghapusan: " + ", ".join(planned))
            if not self.terminal.confirm("Do you want to uninstall this app?"):
                return {**result, "cancelled": True}
        # Never delete state while another vie process owns a profile lock.
        from contextlib import ExitStack, nullcontext
        with ExitStack() as stack:
            if manifest.parent.exists():
                stack.enter_context(file_lock(manifest.parent / ".install.lock", os.geteuid(), os.getegid()))
            if self.paths.check() != has_state:
                raise file_error("State berubah setelah preflight/konfirmasi; ulangi rencana uninstall.")
            if self.paths.locks.exists():
                check_dir(self.paths.locks, self.paths.user.uid)
                for lock in self.paths.locks.glob("*.lock"):
                    stack.enter_context(file_lock(lock, self.paths.user.uid, self.paths.user.gid, blocking=False))
            # Revalidate everything immediately before staging removals.
            current = self.manifest(prefix)
            if target.is_symlink() or (target.exists() and (not current or digest(target) != current["binary_sha256"])):
                raise file_error("Target berubah setelah konfirmasi; penghapusan ditolak.")
            staged = []
            try:
                for source in (target, manifest, *([self.paths.root] if has_state and not keep_config else [])):
                    if not source.exists():
                        continue
                    temporary = source.with_name(f".{source.name}-uninstall-{uuid.uuid4().hex}")
                    with owner_permissions(self.paths.user.uid, self.paths.user.gid) if source == self.paths.root else nullcontext():
                        os.replace(source, temporary)
                    staged.append((source, temporary))
            except BaseException:
                for source, temporary in reversed(staged):
                    with owner_permissions(self.paths.user.uid, self.paths.user.gid) if source == self.paths.root else nullcontext():
                        os.replace(temporary, source)
                raise
            for source, temporary in staged:
                try:
                    if temporary.is_dir():
                        if not shutil.rmtree.avoids_symlink_attacks:
                            raise OSError("unsafe rmtree implementation")
                        with owner_permissions(self.paths.user.uid, self.paths.user.gid):
                            shutil.rmtree(temporary)
                    else:
                        temporary.unlink()
                except OSError:
                    raise AppError("uninstall_cleanup", f"Program dinonaktifkan; cleanup belum selesai pada {temporary}. Hanya hapus target staging yang ditampilkan setelah memeriksa ownership.", ExitCode.IO) from None
        return {**result, "removed": True}
