"""Safe SHA-256-verified installer & live model cache for official ACP Registry agents."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import shutil
import stat
import sys
import tarfile
from typing import Any
from urllib.parse import urlparse
import urllib.request
import zipfile

REGISTRY_URL = "https://cdn.agentclientprotocol.com/registry/v1/latest/registry.json"
ANTIGRAVITY_CLI_MANIFEST_ROOT = "https://antigravity-cli-auto-updater-974169037036.us-central1.run.app"
DEFAULT_BIN_DIR = Path.home() / ".optiforge" / "acp-bin"
DEFAULT_MODEL_CACHE_PATH = Path.home() / ".optiforge" / "acp-models-cache.json"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def platform_key() -> str:
    sys_name = platform.system().lower()
    machine = platform.machine().lower()
    is_arm = machine in {"arm64", "aarch64"}
    if sys_name.startswith("win"):
        return "windows-aarch64" if is_arm else "windows-x86_64"
    if sys_name == "darwin":
        return "darwin-aarch64" if is_arm else "darwin-x86_64"
    return "linux-aarch64" if is_arm else "linux-x86_64"


def find_installed_binary(
    registry_id: str,
    binary_names: list[str] | None = None,
    *,
    base_dir: Path | None = None,
) -> tuple[str | None, list[str]]:
    """Locate an already-installed ACP binary under base_dir/registry_id."""
    root = (base_dir or DEFAULT_BIN_DIR) / registry_id
    if not root.exists():
        return None, []

    manifest_path = root / "manifest.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            cmd_path = manifest.get("cmd_path")
            if isinstance(cmd_path, str) and Path(cmd_path).is_file():
                args = [str(a) for a in (manifest.get("args") or [])]
                return cmd_path, args
        except Exception:
            pass

    names_low = {n.lower() for n in (binary_names or []) if n}
    if not names_low:
        return None, []
    try:
        for p in root.rglob("*"):
            if p.is_file() and p.name.lower() in names_low:
                return str(p), []
    except OSError:
        pass
    return None, []


def fetch_registry_agent(registry_id: str, timeout: float = 15.0) -> dict[str, Any]:
    req = urllib.request.Request(REGISTRY_URL, headers={"User-Agent": "OptiForge-Studio/3.1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    for entry in data.get("agents") or []:
        if entry.get("id") == registry_id:
            return entry
    raise RuntimeError(f"Agent `{registry_id}` not found in ACP Registry.")


def _fetch_package_bytes(
    source_url: str,
    *,
    timeout: float,
    user_agent: str,
    allow_local: bool = False,
) -> bytes:
    raw = str(source_url or "").strip()
    if not raw:
        raise RuntimeError("Package download URL is empty.")
    parsed = urlparse(raw)
    scheme = parsed.scheme.lower()
    if scheme == "https":
        if not parsed.netloc:
            raise RuntimeError(f"Invalid HTTPS URL: {raw}")
        req = urllib.request.Request(raw, headers={"User-Agent": user_agent})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    if allow_local and not raw.startswith("\\\\") and scheme not in {"http", "file", "ftp"}:
        local_src = Path(raw)
        if local_src.is_file():
            return local_src.read_bytes()
    raise RuntimeError(f"Refused non-HTTPS package URL (local/UNC/plain HTTP disallowed): {raw}")


def _safe_extract_zip(blob: bytes, target_dir: Path) -> None:
    root_resolved = target_dir.resolve()
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        for info in zf.infolist():
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise RuntimeError(f"Unsafe zip symlink rejected: {info.filename}")
            rel = info.filename
            if not rel or rel.endswith("/"):
                continue
            if rel.startswith(("/", "\\")) or ".." in Path(rel).parts:
                raise RuntimeError(f"Unsafe zip path outside target dir: {rel}")
            dest = (target_dir / rel).resolve()
            if not dest.is_relative_to(root_resolved):
                raise RuntimeError(f"Unsafe zip path outside target dir: {rel}")
        zf.extractall(target_dir)


def _safe_extract_tar_gz(blob: bytes, target_dir: Path) -> None:
    root_resolved = target_dir.resolve()
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tf:
        for member in tf.getmembers():
            if (
                member.issym()
                or member.islnk()
                or member.isdev()
                or member.isfifo()
                or not (member.isfile() or member.isdir())
            ):
                raise RuntimeError(f"Unsafe tar member type rejected: {member.name}")
            name = member.name
            if not name or name.startswith(("/", "\\")) or ".." in Path(name).parts:
                raise RuntimeError(f"Unsafe tar path outside target dir: {name}")
            dest = (target_dir / name).resolve()
            if not dest.is_relative_to(root_resolved):
                raise RuntimeError(f"Unsafe tar path outside target dir: {name}")
        if sys.version_info >= (3, 12):
            tf.extractall(target_dir, filter="data")
        else:
            tf.extractall(target_dir)


def antigravity_cli_manifest_url() -> str:
    sys_name = platform.system().lower()
    machine = platform.machine().lower()
    is_arm = machine in {"arm64", "aarch64"}
    if sys_name.startswith("win"):
        slug = "windows_arm64" if is_arm else "windows_amd64"
    elif sys_name == "darwin":
        slug = "darwin_arm64" if is_arm else "darwin_amd64"
    else:
        slug = "linux_arm64" if is_arm else "linux_amd64"
    return f"{ANTIGRAVITY_CLI_MANIFEST_ROOT}/manifests/{slug}.json"


def default_antigravity_cli_dir() -> Path:
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA")
        base = Path(local_app) if local_app else (Path.home() / "AppData" / "Local")
        return base / "agy" / "bin"
    return Path.home() / ".local" / "bin"


def install_antigravity_cli(
    *,
    target_dir: Path | None = None,
    manifest: dict[str, Any] | None = None,
    timeout: float = 120.0,
    allow_local: bool = False,
) -> dict[str, Any]:
    """Download, SHA-512 verify, and install the official Google Antigravity `agy` CLI."""
    if manifest is None:
        manifest_url = antigravity_cli_manifest_url()
        req = urllib.request.Request(manifest_url, headers={"User-Agent": "OptiForge-Studio/3.2"})
        with urllib.request.urlopen(req, timeout=20.0) as resp:
            manifest = json.loads(resp.read().decode("utf-8"))

    if not isinstance(manifest, dict) or not manifest.get("url"):
        raise RuntimeError("Invalid Antigravity CLI updater manifest.")

    dl_url = str(manifest["url"])
    expected_sha512 = str(manifest.get("sha512") or "").strip().lower()
    version = str(manifest.get("version") or "")
    if not expected_sha512:
        raise RuntimeError("Refusing to install `agy` CLI without a required SHA-512 digest.")

    blob = _fetch_package_bytes(
        dl_url,
        timeout=timeout,
        user_agent="OptiForge-Studio/3.2",
        allow_local=allow_local,
    )

    actual_sha512 = hashlib.sha512(blob).hexdigest().lower()
    if actual_sha512 != expected_sha512:
        raise RuntimeError(
            f"SHA-512 verification failed for `agy` CLI: expected {expected_sha512}, got {actual_sha512}."
        )

    dest_dir = Path(target_dir) if target_dir is not None else default_antigravity_cli_dir()
    dest_dir.mkdir(parents=True, exist_ok=True)
    exe_name = "agy.exe" if os.name == "nt" else "agy"
    final_exe = (dest_dir / exe_name).resolve()
    tmp_exe = dest_dir / f".{exe_name}.tmp"
    try:
        tmp_exe.write_bytes(blob)
        if os.name != "nt":
            tmp_exe.chmod(tmp_exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        os.replace(tmp_exe, final_exe)
    finally:
        tmp_exe.unlink(missing_ok=True)

    return {
        "status": "success",
        "registry_id": "antigravity-acp",
        "version": version,
        "executable": str(final_exe),
        "args": ["acp"],
    }


def install_registry_agent(
    registry_id: str,
    *,
    base_dir: Path | None = None,
    entry: dict[str, Any] | None = None,
    timeout: float = 120.0,
    allow_local: bool = False,
) -> dict[str, Any]:
    """Download, SHA-256 verify, and safely extract a binary ACP Registry package."""
    if registry_id == "antigravity-acp" and entry is None and base_dir is None:
        return install_antigravity_cli(timeout=timeout, allow_local=allow_local)
    agent_entry = entry if entry is not None else fetch_registry_agent(registry_id)
    bin_map = (agent_entry.get("distribution") or {}).get("binary") or {}
    pkey = platform_key()
    dist = bin_map.get(pkey)
    if not isinstance(dist, dict) or not dist.get("archive") or not dist.get("cmd"):
        raise RuntimeError(f"No binary distribution available for `{registry_id}` on {pkey}.")

    archive_url = str(dist["archive"])
    expected_sha = str(dist.get("sha256") or "").strip().lower()
    if not expected_sha:
        raise RuntimeError(f"Refusing to install `{registry_id}` without a required SHA-256 digest.")
    raw_cmd = str(dist["cmd"]).lstrip("./").lstrip(".\\")
    cmd_args = [str(a) for a in (dist.get("args") or [])]

    blob = _fetch_package_bytes(
        archive_url,
        timeout=timeout,
        user_agent="OptiForge-Studio/3.1",
        allow_local=allow_local,
    )

    actual_sha = hashlib.sha256(blob).hexdigest().lower()
    if actual_sha != expected_sha:
        raise RuntimeError(
            f"SHA-256 verification failed for `{registry_id}`: expected {expected_sha}, got {actual_sha}."
        )

    root_dir = base_dir or DEFAULT_BIN_DIR
    target_dir = root_dir / registry_id
    staging_dir = root_dir / f".{registry_id}.staging"
    shutil.rmtree(staging_dir, ignore_errors=True)
    staging_dir.mkdir(parents=True, exist_ok=True)

    try:
        lower_url = archive_url.lower()
        if lower_url.endswith(".zip") or zipfile.is_zipfile(io.BytesIO(blob)):
            _safe_extract_zip(blob, staging_dir)
        else:
            _safe_extract_tar_gz(blob, staging_dir)

        exe_path = (staging_dir / raw_cmd).resolve()
        if not exe_path.is_file():
            cmd_name = Path(raw_cmd).name.lower()
            found = next((p for p in staging_dir.rglob("*") if p.is_file() and p.name.lower() == cmd_name), None)
            if not found:
                raise RuntimeError(f"Extracted `{registry_id}` archive did not contain `{raw_cmd}`.")
            exe_path = found.resolve()

        if os.name != "nt":
            exe_path.chmod(exe_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP)

        rel_exe = exe_path.relative_to(staging_dir.resolve())
        shutil.rmtree(target_dir, ignore_errors=True)
        shutil.move(str(staging_dir), str(target_dir))
        final_exe = (target_dir / rel_exe).resolve()

        manifest = {
            "registry_id": registry_id,
            "name": str(agent_entry.get("name") or registry_id),
            "version": str(agent_entry.get("version") or ""),
            "platform": pkey,
            "cmd_path": str(final_exe),
            "args": cmd_args,
            "installed_at": _now_iso(),
        }
        (target_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        return {
            "status": "success",
            "registry_id": registry_id,
            "version": manifest["version"],
            "executable": str(final_exe),
            "args": cmd_args,
        }
    finally:
        shutil.rmtree(staging_dir, ignore_errors=True)


def load_model_cache(cache_path: Path | None = None) -> dict[str, Any]:
    path = cache_path or DEFAULT_MODEL_CACHE_PATH
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


_EFFORT_ORDER = {"low": 0, "medium": 1, "high": 2, "xhigh": 3}


def _normalize_efforts(raw: Any) -> list[str]:
    if not isinstance(raw, (list, tuple, set)):
        return []
    seen: set[str] = set()
    cleaned: list[str] = []
    for item in raw:
        val = str(item or "").strip().lower()
        if val and val not in seen:
            seen.add(val)
            cleaned.append(val)
    cleaned.sort(key=lambda e: (_EFFORT_ORDER.get(e, 99), e))
    return cleaned


def get_cached_agent_models(
    agent_id: str,
    *,
    cache_path: Path | None = None,
) -> tuple[list[dict[str, Any]], str | None]:
    cache = load_model_cache(cache_path)
    entry = cache.get(agent_id)
    if not isinstance(entry, dict):
        return [], None
    models: list[dict[str, Any]] = []
    for item in entry.get("models") or []:
        if isinstance(item, dict) and item.get("value"):
            m: dict[str, Any] = {
                "value": str(item["value"]),
                "name": str(item.get("name") or item["value"]),
            }
            efforts = _normalize_efforts(item.get("efforts"))
            if efforts:
                m["efforts"] = efforts
            models.append(m)
    cur = entry.get("current_model")
    return models, str(cur) if cur else None


def save_agent_models(
    agent_id: str,
    models: list[dict[str, Any]],
    current_model: str | None = None,
    *,
    cache_path: Path | None = None,
    preserve_richer_cache: bool = False,
) -> None:
    if not models and not current_model:
        return
    path = cache_path or DEFAULT_MODEL_CACHE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    cache = load_model_cache(path)
    prev_entry = cache.get(agent_id)
    prev_models = prev_entry.get("models") or [] if isinstance(prev_entry, dict) else []
    prev_efforts_by_id: dict[str, list[str]] = {}
    for pm in prev_models:
        if isinstance(pm, dict):
            pval = str(pm.get("value") or pm.get("id") or "")
            peff = _normalize_efforts(pm.get("efforts"))
            if pval and peff:
                prev_efforts_by_id[pval] = peff

    norm: list[dict[str, Any]] = []
    seen: set[str] = set()
    for m in models or []:
        val = str(m.get("value") or m.get("id") or "")
        if val and val not in seen:
            seen.add(val)
            efforts = _normalize_efforts(m.get("efforts")) or prev_efforts_by_id.get(val, [])
            item_out: dict[str, Any] = {"value": val, "name": str(m.get("name") or val)}
            if efforts:
                item_out["efforts"] = efforts
            norm.append(item_out)
    if preserve_richer_cache and len(norm) <= 3 and len(prev_models) > len(norm):
        for pm in prev_models:
            if not isinstance(pm, dict):
                continue
            pval = str(pm.get("value") or pm.get("id") or "")
            if pval and pval not in seen:
                seen.add(pval)
                peff = _normalize_efforts(pm.get("efforts"))
                item_out = {"value": pval, "name": str(pm.get("name") or pval)}
                if peff:
                    item_out["efforts"] = peff
                norm.append(item_out)
    if current_model and current_model not in seen:
        cur_eff = prev_efforts_by_id.get(str(current_model), [])
        cur_item: dict[str, Any] = {"value": str(current_model), "name": str(current_model)}
        if cur_eff:
            cur_item["efforts"] = cur_eff
        norm.insert(0, cur_item)
    cache[agent_id] = {
        "models": norm,
        "current_model": str(current_model) if current_model else None,
        "updated_at": _now_iso(),
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
