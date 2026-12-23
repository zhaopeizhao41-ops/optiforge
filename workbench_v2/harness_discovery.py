"""Deterministic 5-stage harness executable discovery, child env/PATH injection, and proxy detection.

Modeled after CodexHost (`packages/harness-discovery`) and Agentero (`acp/client.rs`).
"""
from __future__ import annotations

from collections.abc import Mapping
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any
from urllib.parse import urlparse


def _is_windows(platform_name: str | None = None) -> bool:
    return (platform_name or os.name) == "nt"


def _semver_sort_key(name: str) -> tuple[tuple[int, ...], str]:
    """Return a descending-friendly numeric SemVer key (e.g. v24.1.0 > v22.14.0)."""
    nums = tuple(int(part) for part in re.findall(r"\d+", name))
    return (nums, name.lower())


def _safe_subdirs(directory: Path) -> list[str]:
    try:
        if not directory.is_dir():
            return []
        return sorted(
            [p.name for p in directory.iterdir() if p.is_dir()],
            key=_semver_sort_key,
            reverse=True,
        )
    except OSError:
        return []


def _env_ci(env: Mapping[str, str], key: str) -> str | None:
    if key in env:
        return env[key]
    low = key.lower()
    for k, v in env.items():
        if k.lower() == low:
            return v
    return None


def _dir_exists(path: Path | None) -> bool:
    if path is None:
        return False
    try:
        return path.is_dir()
    except OSError:
        return False


def _file_exists(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def _npm_global_dir(env: Mapping[str, str] | None = None) -> Path | None:
    eff_env = env if env is not None else os.environ
    env_prefix = _env_ci(eff_env, "NPM_CONFIG_PREFIX")
    if env_prefix:
        p = Path(env_prefix)
        if _dir_exists(p):
            return p
    appdata = _env_ci(eff_env, "APPDATA")
    candidates = [
        (Path(appdata) / "npm") if appdata else None,
    ]
    for candidate in candidates:
        if _dir_exists(candidate):
            return candidate
    if shutil.which("npm"):
        try:
            proc = subprocess.run(
                ["npm", "prefix", "-g"],
                capture_output=True,
                text=True,
                timeout=1.5,
                check=False,
            )
            out = (proc.stdout or "").strip()
            if out and _dir_exists(Path(out)):
                return Path(out)
        except Exception:
            pass
    return None


def version_manager_bin_dirs(
    home: Path,
    env: Mapping[str, str] | None = None,
    platform_name: str | None = None,
) -> list[Path]:
    """Return Node.js version manager & package-manager global bin dirs, newest SemVer first."""
    eff_env = env if env is not None else os.environ
    is_win = _is_windows(platform_name)
    dirs: list[Path] = []

    def add_dir(p: Path | None) -> None:
        if p is not None:
            dirs.append(p)

    def add_versioned(root: Path, *tail: str) -> None:
        for ver in _safe_subdirs(root):
            add_dir(root.joinpath(ver, *tail))

    if is_win:
        appdata = _env_ci(eff_env, "APPDATA") or str(home / "AppData" / "Roaming")
        localapp = _env_ci(eff_env, "LOCALAPPDATA") or str(home / "AppData" / "Local")
        nvm_home = _env_ci(eff_env, "NVM_HOME") or _env_ci(eff_env, "NVM_DIR")
        add_versioned(Path(nvm_home) if nvm_home else Path(appdata) / "nvm")
        fnm_root = _env_ci(eff_env, "FNM_DIR")
        add_versioned(
            Path(fnm_root) / "node-versions" if fnm_root else Path(appdata) / "fnm" / "node-versions",
            "installation",
        )
        volta_home = _env_ci(eff_env, "VOLTA_HOME")
        if volta_home:
            add_dir(Path(volta_home) / "bin")
        add_dir(Path(localapp) / "Volta" / "bin")
        add_dir(home / ".bun" / "bin")
        pnpm_home = _env_ci(eff_env, "PNPM_HOME")
        if pnpm_home:
            add_dir(Path(pnpm_home))
        add_dir(Path(localapp) / "pnpm")
        add_dir(Path(appdata) / "npm")
        add_dir(home / "scoop" / "shims")
        add_dir(Path(localapp) / "Microsoft" / "WinGet" / "Links")
        add_dir(home / ".local" / "bin")
        add_dir(home / ".cargo" / "bin")
    else:
        nvm_dir = _env_ci(eff_env, "NVM_DIR")
        add_versioned((Path(nvm_dir) if nvm_dir else home / ".nvm") / "versions" / "node", "bin")
        fnm_roots = [
            Path(r) for r in [_env_ci(eff_env, "FNM_DIR")] if r
        ] + [
            home / ".local" / "share" / "fnm",
            home / "Library" / "Application Support" / "fnm",
        ]
        for root in fnm_roots:
            add_versioned(root / "node-versions", "installation", "bin")
        volta_home = Path(_env_ci(eff_env, "VOLTA_HOME") or (home / ".volta"))
        add_versioned(volta_home / "tools" / "image" / "node", "bin")
        add_dir(volta_home / "bin")
        asdf_home = Path(_env_ci(eff_env, "ASDF_DATA_DIR") or (home / ".asdf"))
        add_versioned(asdf_home / "installs" / "nodejs", "bin")
        add_dir(asdf_home / "shims")
        nodenv_home = Path(_env_ci(eff_env, "NODENV_ROOT") or (home / ".nodenv"))
        add_versioned(nodenv_home / "versions", "bin")
        add_dir(nodenv_home / "shims")
        for prefix in (Path("/opt/homebrew/opt"), Path("/usr/local/opt")):
            for sub in _safe_subdirs(prefix):
                if sub.startswith("node@"):
                    add_dir(prefix / sub / "bin")
        add_dir(home / ".bun" / "bin")
        pnpm_home = _env_ci(eff_env, "PNPM_HOME")
        if pnpm_home:
            add_dir(Path(pnpm_home))
        add_dir(home / ".local" / "share" / "pnpm")
        add_dir(home / "Library" / "pnpm")
        add_dir(home / ".local" / "bin")
        add_dir(home / ".cargo" / "bin")
        add_dir(Path("/opt/homebrew/bin"))
        add_dir(Path("/usr/local/bin"))

    # Deduplicate preserving order
    seen: set[str] = set()
    out: list[Path] = []
    for d in dirs:
        key = str(d).lower() if is_win else str(d)
        if key not in seen:
            seen.add(key)
            out.append(d)
    return out


def expand_install_root(
    template: str,
    home: Path,
    env: Mapping[str, str] | None = None,
) -> Path | None:
    """Expand `~` and `${VAR}` templates for per-harness install roots."""
    eff_env = env if env is not None else os.environ
    local_app = _env_ci(eff_env, "LOCALAPPDATA") or str(home / "AppData" / "Local")
    app_data = _env_ci(eff_env, "APPDATA") or str(home / "AppData" / "Roaming")
    variables: dict[str, str] = {
        "HOME": str(home),
        "USERPROFILE": str(home),
        "LOCALAPPDATA": local_app,
        "APPDATA": app_data,
    }
    raw = template.strip()
    if not raw:
        return None
    if raw == "~":
        raw = str(home)
    elif raw.startswith(("~/", "~\\")):
        raw = str(home) + raw[1:]

    unresolved = False

    def _sub(match: re.Match[str]) -> str:
        nonlocal unresolved
        key = match.group(1)
        val = variables.get(key) or _env_ci(eff_env, key)
        if not val:
            unresolved = True
            return ""
        return val

    expanded = re.sub(r"\$\{(\w+)\}", _sub, raw)
    if unresolved or not expanded:
        return None
    return Path(expanded)


def _candidate_in_dir(name: str, directory: Path, is_win: bool) -> str | None:
    if not _dir_exists(directory):
        return None
    exts = (".exe", ".cmd", ".bat", ".ps1", "") if is_win else ("",)
    # If name already has an extension on Windows, check exact first
    if is_win and Path(name).suffix:
        p = directory / name
        if _file_exists(p):
            return str(p)
    for ext in exts:
        candidate = directory / f"{name}{ext}"
        if _file_exists(candidate):
            return str(candidate)
    return None


def _resolve_explicit_token(
    token: str,
    path_str: str | None,
    is_win: bool,
) -> str | None:
    cleaned = token.strip().strip('"').strip("'")
    if not cleaned:
        return None
    expanded = Path(os.path.expanduser(cleaned))
    if "/" in cleaned or "\\" in cleaned or expanded.is_absolute():
        if _file_exists(expanded):
            return str(expanded.resolve())
        if is_win and not expanded.suffix:
            for ext in (".exe", ".cmd", ".bat", ".ps1"):
                cand = expanded.with_suffix(ext)
                if _file_exists(cand):
                    return str(cand.resolve())
        return None
    # Bare command name looked up strictly against provided PATH (or process PATH)
    found = shutil.which(cleaned, path=path_str)
    if found:
        return found
    return None


def resolve_harness_executable(
    names: list[str],
    *,
    configured: str | None = None,
    env_var: str | None = None,
    install_roots: list[str] | None = None,
    extra_dirs: list[Path] | None = None,
    home: Path | None = None,
    env: Mapping[str, str] | None = None,
    platform_name: str | None = None,
) -> tuple[str | None, str | None]:
    """5-stage deterministic harness executable lookup:

    1. Explicit configured command (no silent fallback if invalid)
    2. Agent-specific environment variable (no silent fallback if invalid)
    3. Current process PATH
    4. Declared per-harness installRoots
    5. Node.js version manager & extra directories (newest SemVer first)
    """
    eff_env = env if env is not None else os.environ
    eff_home = home if home is not None else Path.home()
    is_win = _is_windows(platform_name)
    path_str = _env_ci(eff_env, "PATH")

    # Stage 1: Explicitly configured command — strict, never silently fall back
    if configured is not None and configured.strip():
        resolved = _resolve_explicit_token(configured, path_str, is_win)
        return (resolved, "configured") if resolved else (None, "configured_missing")

    # Stage 2: Environment variable override — strict, never silently fall back
    if env_var:
        env_val = _env_ci(eff_env, env_var)
        if env_val and env_val.strip():
            resolved = _resolve_explicit_token(env_val, path_str, is_win)
            return (resolved, "env") if resolved else (None, "env_missing")

    # Stage 3: Process PATH
    for name in names:
        found = shutil.which(name, path=path_str)
        if found:
            return found, "path"

    # Stage 4: Per-harness installRoots
    for tmpl in install_roots or []:
        folder = expand_install_root(tmpl, eff_home, eff_env)
        if not folder:
            continue
        for name in names:
            hit = _candidate_in_dir(name, folder, is_win)
            if hit:
                return hit, "install-root"

    # Stage 5: Version managers + common directories
    vm_dirs = list(extra_dirs or [])
    for d in version_manager_bin_dirs(eff_home, eff_env, platform_name=platform_name):
        if d not in vm_dirs:
            vm_dirs.append(d)

    for folder in vm_dirs:
        for name in names:
            hit = _candidate_in_dir(name, folder, is_win)
            if hit:
                return hit, "version-manager"

    return None, None


def validate_proxy_url(raw_url: str) -> str:
    """Validate and normalize an HTTP/HTTPS/SOCKS5 proxy URL."""
    val = (raw_url or "").strip()
    if not val:
        return ""
    if "://" not in val:
        val = f"http://{val}"
    parsed = urlparse(val)
    if parsed.scheme.lower() not in {"http", "https", "socks5", "socks5h"} or not parsed.netloc:
        raise ValueError(f"Invalid proxy URL: {raw_url}")
    return val


def detect_system_proxy(env: Mapping[str, str] | None = None) -> str | None:
    """Best-effort read-only detection of active system or environment proxy."""
    eff_env = env if env is not None else os.environ
    for key in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY"):
        val = _env_ci(eff_env, key)
        if val and val.strip():
            try:
                return validate_proxy_url(val)
            except ValueError:
                pass
    if os.name == "nt":
        try:
            import winreg  # type: ignore

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
            ) as key:
                enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
                if int(enabled or 0) == 1:
                    server, _ = winreg.QueryValueEx(key, "ProxyServer")
                    if isinstance(server, str) and server.strip():
                        # ProxyServer can be `host:port` or `http=host:port;https=host:port`
                        raw = server.strip()
                        if "=" in raw:
                            parts = dict(
                                item.split("=", 1) for item in raw.split(";") if "=" in item
                            )
                            raw = parts.get("https") or parts.get("http") or next(iter(parts.values()), "")
                        if raw:
                            return validate_proxy_url(raw)
        except Exception:
            pass
    return None


def merge_no_proxy(existing: str | None) -> str:
    """Ensure localhost loopback entries are always excluded from proxy routing."""
    defaults = ["localhost", "127.0.0.1", "::1"]
    tokens = [t.strip() for t in (existing or "").split(",") if t.strip()]
    seen = {t.lower() for t in tokens}
    for d in defaults:
        if d.lower() not in seen:
            tokens.append(d)
            seen.add(d.lower())
    return ",".join(tokens)


_SCRUB_EXACT_ENV_KEYS = frozenset({
    "OPTIFORGE_SESSION_TOKEN",
    "GITHUB_TOKEN",
    "GH_TOKEN",
    "NPM_TOKEN",
    "SSH_AUTH_SOCK",
    "SSH_AGENT_PID",
    "GPG_AGENT_INFO",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "DATABASE_URL",
    "REDIS_URL",
    "STRIPE_API_KEY",
    "STRIPE_SECRET_KEY",
    "SLACK_TOKEN",
    "SLACK_BOT_TOKEN",
    "TELEGRAM_BOT_TOKEN",
    "TWILIO_AUTH_TOKEN",
    "SENDGRID_API_KEY",
    "CLOUDFLARE_API_TOKEN",
    "DIGITALOCEAN_ACCESS_TOKEN",
    "HEROKU_API_KEY",
    "VERCEL_TOKEN",
    "NETLIFY_AUTH_TOKEN",
    "HF_TOKEN",
    "HUGGING_FACE_HUB_TOKEN",
    "KUBECONFIG",
    "VAULT_TOKEN",
    "OP_SERVICE_ACCOUNT_TOKEN",
    "ONEPASSWORD_TOKEN",
    "SENTRY_AUTH_TOKEN",
})

_SCRUB_ENV_PREFIXES = (
    "AWS_",
    "AZURE_",
    "GCP_",
    "PYPI_",
    "TWINE_",
    "DOCKER_",
    "NPM_CONFIG__AUTH",
    "CI_JOB_TOKEN",
    "GITLAB_",
    "BITBUCKET_",
    "CIRCLE_",
    "TRAVIS_",
    "JENKINS_",
    "TERRAFORM_",
    "TF_VAR_",
    "PULUMI_",
    "DATADOG_",
)

_CMD_BATCH_META_CHARS = frozenset("&|<>^%!\r\n\x00")


def _is_scrubbed_env_key(key: str) -> bool:
    up = str(key or "").strip().upper()
    if not up:
        return True
    if up in _SCRUB_EXACT_ENV_KEYS:
        return True
    return any(up.startswith(prefix) for prefix in _SCRUB_ENV_PREFIXES)


def scrub_child_env(base_env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return a copy of ``base_env`` with unrelated host secret credentials removed."""
    src = base_env if base_env is not None else os.environ
    return {k: v for k, v in src.items() if not _is_scrubbed_env_key(k)}


def build_child_env(
    base_env: Mapping[str, str] | None = None,
    *,
    extra_env: Mapping[str, str] | None = None,
    proxy_enabled: bool = False,
    proxy_url: str | None = None,
    executable_path: str | None = None,
    node_path: str | None = None,
    extra_path_dirs: list[Path] | None = None,
) -> dict[str, str]:
    """Construct child subprocess environment with secret scrubbing, proxy injection, and PATH completion."""
    child_env = scrub_child_env(base_env)
    is_win = _is_windows()

    if extra_env:
        for k, v in extra_env.items():
            if k and v is not None and str(k).strip().upper() != "OPTIFORGE_SESSION_TOKEN":
                child_env[str(k)] = str(v)

    # Clear AppImage loader env if inherited on Linux desktop launches
    for appimg_key in ("LD_LIBRARY_PATH", "LD_PRELOAD"):
        if appimg_key in child_env and "appimage" in child_env.get(appimg_key, "").lower():
            child_env[appimg_key] = ""

    if proxy_enabled and proxy_url and proxy_url.strip():
        norm_proxy = validate_proxy_url(proxy_url)
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            child_env[key] = norm_proxy
        no_proxy_val = merge_no_proxy(_env_ci(child_env, "NO_PROXY"))
        child_env["NO_PROXY"] = no_proxy_val
        child_env["no_proxy"] = no_proxy_val

    path_key = next((k for k in child_env if k.lower() == "path"), "PATH")
    existing_dirs = [p for p in child_env.get(path_key, "").split(os.pathsep) if p]
    seen_dirs = {p.lower() if is_win else p for p in existing_dirs}

    prepend_dirs: list[str] = []
    if executable_path:
        try:
            exe_parent = str(Path(executable_path).resolve().parent)
            prepend_dirs.append(exe_parent)
        except OSError:
            pass
    for d in extra_path_dirs or []:
        prepend_dirs.append(str(d))

    # Append node runtime dir (withNodeRuntimeOnPath semantics: fallback without overriding shim's node)
    append_dirs: list[str] = []
    if node_path:
        try:
            append_dirs.append(str(Path(node_path).resolve().parent))
        except OSError:
            pass

    final_dirs: list[str] = []
    final_seen: set[str] = set()
    for p in prepend_dirs:
        key = p.lower() if is_win else p
        if p and key not in final_seen:
            final_seen.add(key)
            final_dirs.append(p)
    for p in existing_dirs:
        key = p.lower() if is_win else p
        if key not in final_seen:
            final_seen.add(key)
            final_dirs.append(p)
    for p in append_dirs:
        key = p.lower() if is_win else p
        if p and key not in final_seen:
            final_seen.add(key)
            final_dirs.append(p)

    child_env[path_key] = os.pathsep.join(final_dirs)
    return child_env


def wrap_windows_command(cmd: list[str]) -> list[str]:
    """Wrap Windows .cmd/.bat/.ps1 entrypoints cleanly so asyncio subprocess exec works."""
    if os.name != "nt" or not cmd:
        return cmd
    lower = cmd[0].lower()
    if lower.endswith((".cmd", ".bat")):
        for arg in cmd:
            if any(ch in str(arg) for ch in _CMD_BATCH_META_CHARS):
                raise ValueError(f"Unsafe shell metacharacter rejected in Windows batch argument: {arg!r}")
        return ["cmd.exe", "/d", "/s", "/c", *cmd]
    if lower.endswith(".ps1"):
        for arg in cmd:
            if any(ch in str(arg) for ch in ("\r", "\n", "\x00")):
                raise ValueError(f"Unsafe control character rejected in PowerShell script argument: {arg!r}")
        return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", *cmd]
    return cmd
