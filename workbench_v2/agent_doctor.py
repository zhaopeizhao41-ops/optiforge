"""Agent Doctor probing 5-stage CLIs, ACP adapters, Registry binaries, real models, proxy & custom hosts."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import sys
from typing import Any

from workbench_v2.acp_installer import find_installed_binary, get_cached_agent_models
from workbench_v2.agent_registry import AgentRegistry
from workbench_v2.harness_discovery import (
    _npm_global_dir,
    detect_system_proxy,
    resolve_harness_executable,
    version_manager_bin_dirs,
)


def _dir_exists(path: Path | None) -> bool:
    if path is None:
        return False
    try:
        return path.exists()
    except OSError:
        return False


def _probe_extra_dirs(home: Path) -> list[Path]:
    local_app = Path(os.environ.get("LOCALAPPDATA", "")) if os.environ.get("LOCALAPPDATA") else None
    app_data = Path(os.environ.get("APPDATA", "")) if os.environ.get("APPDATA") else None
    npm_dir = _npm_global_dir()
    raw_dirs = [
        npm_dir,
        *version_manager_bin_dirs(home),
        home / ".claude" / "local",
        home / ".gemini" / "antigravity" / "bin",
        (app_data / "Antigravity" / "bin") if app_data else None,
        (local_app / "Programs" / "antigravity" / "bin") if local_app else None,
        (local_app / "Programs" / "cursor" / "resources" / "app" / "bin") if local_app else None,
        (local_app / "Programs" / "TRAE SOLO CN" / "bin") if local_app else None,
        home / ".optiforge" / "acp-bin",
    ]
    seen: set[str] = set()
    out: list[Path] = []
    for d in raw_dirs:
        if d is None:
            continue
        key = str(d).lower() if os.name == "nt" else str(d)
        if key not in seen:
            seen.add(key)
            out.append(d)
    return out


_EFFORT_SUFFIX_RE = re.compile(r"^(?P<base>.+)-(?P<effort>low|medium|high|xhigh)$")
_EFFORT_LABEL_RE = re.compile(r"\s*\((?:low|medium|high|xhigh)\)$", re.I)
_EFFORT_ORDER = {"low": 0, "medium": 1, "high": 2, "xhigh": 3}


def _sort_efforts(efforts: Any) -> list[str]:
    if not isinstance(efforts, (list, tuple, set)):
        return []
    seen: set[str] = set()
    cleaned: list[str] = []
    for e in efforts:
        v = str(e or "").strip().lower()
        if v and v not in seen:
            seen.add(v)
            cleaned.append(v)
    cleaned.sort(key=lambda e: (_EFFORT_ORDER.get(e, 99), e))
    return cleaned


def _redact_home_path(value: str | None, home: Path) -> str | None:
    """Replace leading user home directory paths with `~` in public diagnostic display strings."""
    if not value:
        return value
    out = str(value)
    candidates: list[str] = []
    real_home = Path.home()
    for p in (home, home.resolve(), real_home, real_home.resolve()):
        s = str(p).rstrip("/\\")
        if s and s not in candidates:
            candidates.append(s)
        posix_s = s.replace("\\", "/")
        if posix_s and posix_s not in candidates:
            candidates.append(posix_s)
    flags = re.IGNORECASE if os.name == "nt" else 0
    for prefix in sorted(candidates, key=len, reverse=True):
        out = re.sub(re.escape(prefix) + r"(?=[/\\]|$)", "~", out, flags=flags)
    return out


def parse_antigravity_models(output: str) -> list[dict[str, Any]]:
    """Parse `agy models` output grouping multi-effort models while keeping single-variant ones unsplit."""
    rows: list[tuple[str, str, str, str, str | None]] = []
    for line in (output or "").splitlines():
        raw = line.strip()
        if not raw or "\t" not in raw:
            continue
        mid, label = raw.split("\t", 1)
        mid = mid.strip()
        label = label.strip() or mid
        if not mid:
            continue
        m = _EFFORT_SUFFIX_RE.match(mid)
        if m:
            base = m.group("base")
            base_label = _EFFORT_LABEL_RE.sub("", label).strip() or label
            rows.append((mid, label, base, base_label, m.group("effort").lower()))
        else:
            rows.append((mid, label, mid, label, None))

    grouped: dict[str, list[tuple[str, str, str, str, str | None]]] = {}
    order: list[str] = []
    for row in rows:
        base = row[2]
        if base not in grouped:
            grouped[base] = []
            order.append(base)
        grouped[base].append(row)

    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for base in order:
        items = grouped[base]
        efforts = _sort_efforts([it[4] for it in items if it[4]])
        # Single-variant models with effort suffix (e.g. gpt-oss-120b-medium) remain unsplit
        if len(items) == 1 and items[0][4]:
            mid, lbl = items[0][0], items[0][1]
            efforts = []
        else:
            mid, lbl = base, items[0][3]
        if mid not in seen:
            seen.add(mid)
            entry: dict[str, Any] = {"value": mid, "name": lbl}
            if efforts:
                entry["efforts"] = efforts
            out.append(entry)
    return out


def merge_acp_models(
    primary_models: list[dict[str, Any]],
    legacy_models: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Merge configOptions models with any ungrouped/additional models from ACP `models.availableModels`."""
    merged: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    for m in primary_models or []:
        if not isinstance(m, dict):
            continue
        val = str(m.get("value") or m.get("id") or "").strip()
        if not val or val in by_id:
            continue
        item: dict[str, Any] = {"value": val, "name": str(m.get("name") or val)}
        if m.get("description"):
            item["description"] = str(m["description"])
        efforts = _sort_efforts(m.get("efforts"))
        if efforts:
            item["efforts"] = efforts
        by_id[val] = item
        merged.append(item)

    grouped: dict[str, list[tuple[str, str, str, str, str | None, list[str]]]] = {}
    for m in legacy_models or []:
        if not isinstance(m, dict):
            continue
        raw_id = str(m.get("modelId") or m.get("id") or m.get("value") or "").strip()
        if not raw_id:
            continue
        raw_label = str(m.get("name") or raw_id).strip()
        raw_efforts = _sort_efforts(m.get("efforts"))
        match = _EFFORT_SUFFIX_RE.match(raw_id)
        if match and not raw_efforts:
            base = match.group("base")
            base_lbl = _EFFORT_LABEL_RE.sub("", raw_label).strip() or raw_label
            row = (raw_id, raw_label, base, base_lbl, match.group("effort").lower(), [])
        else:
            base = raw_id
            row = (raw_id, raw_label, base, raw_label, None, raw_efforts)
        grouped.setdefault(base, []).append(row)

    for base, items in grouped.items():
        multi_efforts = _sort_efforts([it[4] for it in items if it[4]]) if (len(items) > 1 and any(it[4] for it in items)) else []
        explicit_efforts = _sort_efforts([e for it in items for e in it[5]])
        efforts = explicit_efforts or multi_efforts

        if base in by_id:
            if efforts and not by_id[base].get("efforts"):
                by_id[base]["efforts"] = efforts
            continue

        if len(items) == 1 and items[0][4]:
            val, name = items[0][0], items[0][1]
            efforts = []
        elif len(items) > 1 and any(it[4] for it in items):
            val, name = base, items[0][3]
        else:
            val, name = items[0][0], items[0][1]
        if val in by_id:
            if efforts and not by_id[val].get("efforts"):
                by_id[val]["efforts"] = efforts
            continue
        if val:
            entry_out: dict[str, Any] = {"value": val, "name": name}
            if efforts:
                entry_out["efforts"] = efforts
            by_id[val] = entry_out
            merged.append(entry_out)
    return merged


def discover_local_models(
    agent_id: str,
    home: Path,
    *,
    cache_path: Path | None = None,
    include_external_history: bool = False,
) -> tuple[list[dict[str, Any]], str | None]:
    """Discover real configured & previously used models for an agent without hardcoded fakes."""
    by_id: dict[str, dict[str, Any]] = {}
    models: list[dict[str, Any]] = []
    configured: str | None = None

    def add_model(val: Any, label: str | None = None, efforts: Any = None) -> None:
        if not isinstance(val, str):
            return
        v = val.strip()
        if not v or v == "<synthetic>":
            return
        clean_efforts = _sort_efforts(efforts)
        existing = by_id.get(v)
        if existing is not None:
            if clean_efforts and not existing.get("efforts"):
                existing["efforts"] = clean_efforts
            if label and existing.get("name") == v and label != v:
                existing["name"] = label
            return
        item: dict[str, Any] = {"value": v, "name": label or v}
        if clean_efforts:
            item["efforts"] = clean_efforts
        by_id[v] = item
        models.append(item)

    # 1. Live-discovered models cached from real ACP or OpenAI-compat handshakes
    cached_models, cached_current = get_cached_agent_models(agent_id, cache_path=cache_path)
    for cm in cached_models:
        add_model(cm.get("value"), cm.get("name"), cm.get("efforts"))
    if cached_current:
        configured = cached_current

    # 2. Agent-specific local configuration & recent session telemetry
    if agent_id == "codex":
        cfg_toml = home / ".codex" / "config.toml"
        if cfg_toml.is_file():
            try:
                for line in cfg_toml.read_text(encoding="utf-8", errors="ignore").splitlines():
                    m = re.match(r'^\s*model\s*=\s*["\']([^"\']+)["\']', line)
                    if m:
                        configured = m.group(1).strip()
                        add_model(configured)
                        break
            except OSError:
                pass
        mc = home / ".codex" / "models_cache.json"
        if mc.is_file():
            try:
                raw_mc = json.loads(mc.read_text(encoding="utf-8", errors="ignore"))
                for item in raw_mc.get("models") or []:
                    if isinstance(item, dict):
                        slug = item.get("slug") or item.get("id")
                        raw_levels = item.get("supported_reasoning_levels") or []
                        codex_efforts = [
                            (lv.get("effort") if isinstance(lv, dict) else lv)
                            for lv in raw_levels
                        ]
                        add_model(
                            slug,
                            str(item.get("display_name") or item.get("name") or slug),
                            codex_efforts,
                        )
            except Exception:
                pass
        if include_external_history:
            sess_dir = home / ".codex" / "sessions"
            if sess_dir.is_dir():
                try:
                    files = sorted(sess_dir.rglob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:15]
                except OSError:
                    files = []
                for fpath in files:
                    try:
                        for line in fpath.read_text(encoding="utf-8", errors="ignore").splitlines():
                            if '"turn_context"' not in line:
                                continue
                            obj = json.loads(line)
                            if obj.get("type") == "turn_context":
                                mdl = (obj.get("payload") or {}).get("model")
                                add_model(mdl)
                    except Exception:
                        continue

    elif agent_id == "claude":
        settings_json = home / ".claude" / "settings.json"
        if settings_json.is_file():
            try:
                cs = json.loads(settings_json.read_text(encoding="utf-8", errors="ignore"))
                if isinstance(cs.get("model"), str) and cs["model"].strip():
                    configured = cs["model"].strip()
                    add_model(configured)
            except Exception:
                pass
        if include_external_history:
            proj_dir = home / ".claude" / "projects"
            if proj_dir.is_dir():
                try:
                    files = sorted(proj_dir.rglob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:20]
                except OSError:
                    files = []
                for fpath in files:
                    try:
                        for line in fpath.read_text(encoding="utf-8", errors="ignore").splitlines():
                            if '"model"' not in line:
                                continue
                            obj = json.loads(line)
                            mdl = (obj.get("message") or {}).get("model")
                            add_model(mdl)
                    except Exception:
                        continue

    elif agent_id == "antigravity":
        for rel in (".gemini/antigravity-acp/settings.json", ".gemini/antigravity-cli/settings.json"):
            p = home / rel
            if p.is_file():
                try:
                    data = json.loads(p.read_text(encoding="utf-8", errors="ignore"))
                    mdl = data.get("model")
                    if isinstance(mdl, dict):
                        mdl = mdl.get("name")
                    if isinstance(mdl, str) and mdl.strip():
                        configured = configured or mdl.strip()
                        add_model(mdl.strip())
                except Exception:
                    pass

    elif agent_id == "gemini":
        p = home / ".gemini" / "settings.json"
        if p.is_file():
            try:
                data = json.loads(p.read_text(encoding="utf-8", errors="ignore"))
                mdl = data.get("model")
                if isinstance(mdl, dict):
                    mdl = mdl.get("name")
                if isinstance(mdl, str) and mdl.strip():
                    configured = configured or mdl.strip()
                    add_model(mdl.strip())
            except Exception:
                pass

    if configured and configured in by_id:
        models.sort(key=lambda m: 0 if m["value"] == configured else 1)
    elif models and not configured:
        if agent_id == "antigravity" and "gemini-4-neon" in by_id:
            configured = "gemini-4-neon"
            models.sort(key=lambda m: 0 if m["value"] == configured else 1)
        else:
            configured = models[0]["value"]

    return models, configured


_NPM_ROOTS = ["~/.local/bin", "${APPDATA}/npm"]


def _cat(
    aid: str,
    name: str,
    vendor: str,
    cli_bins: list[str],
    *,
    registry_id: str | None = None,
    priority: str = "ecosystem",
    transport: str = "acp",
    acp_bins: list[str] | None = None,
    acp_bin_args: list[str] | None = (),
    env_var: str | None = None,
    install_roots: list[str] | None = None,
    login_command: str | None = None,
    install_hint: str | None = None,
    install_hint_zh: str | None = None,
    install_hint_en: str | None = None,
    npx_pkg: str | None = None,
    npx_args: list[str] | None = None,
    cfg_paths: list[str] | None = None,
    app_dirs: list[str] | None = None,
    supports_acp: bool = True,
    registry_installable: bool = False,
) -> dict[str, Any]:
    resolved_args = list(acp_bin_args) if acp_bin_args is not None else None
    entry: dict[str, Any] = {
        "id": aid,
        "registry_id": aid if registry_id is None and supports_acp else registry_id,
        "name": name,
        "vendor": vendor,
        "priority": priority,
        "transport": transport,
        "cli_bins": list(cli_bins),
        "acp_bins": list(cli_bins) if acp_bins is None else list(acp_bins),
        "acp_bin_args": resolved_args,
        "npx_pkg": npx_pkg,
        "npx_args": list(npx_args) if npx_args is not None else (list(resolved_args or []) if npx_pkg else []),
        "cfg_paths": list(cfg_paths) if cfg_paths is not None else [f".{aid}"],
        "supports_acp": supports_acp,
        "registry_installable": registry_installable,
    }
    if env_var:
        entry["env_var"] = env_var
    if install_roots:
        entry["install_roots"] = list(install_roots)
    if login_command:
        entry["login_command"] = login_command
    if install_hint_zh or install_hint:
        entry["install_hint_zh"] = install_hint_zh or install_hint
    if install_hint_en or install_hint:
        entry["install_hint_en"] = install_hint_en or install_hint
    if app_dirs:
        entry["app_dirs"] = list(app_dirs)
    return entry


_CATALOG: list[dict[str, Any]] = [
    _cat("antigravity", "Antigravity", "Google", ["agy", "agy_acp_server"], registry_id="antigravity-acp", priority="primary", acp_bin_args=None, env_var="OPTIFORGE_ANTIGRAVITY_COMMAND", install_roots=["${LOCALAPPDATA}/agy/bin", "~/.local/bin", "~/.gemini/antigravity/bin"], login_command="agy acp --login", install_hint_zh="可一键下载官方 ACP 服务或安装 CLI：irm https://antigravity.google/cli/install.ps1 | iex", install_hint_en="Install official ACP binary or run `irm https://antigravity.google/cli/install.ps1 | iex`", cfg_paths=[".gemini/antigravity", ".gemini/antigravity-acp", ".gemini/antigravity-cli"], app_dirs=["Programs/antigravity"], registry_installable=True),
    _cat("codex", "Codex", "OpenAI", ["codex"], registry_id="codex-acp", priority="primary", acp_bins=["codex-acp"], env_var="OPTIFORGE_CODEX_COMMAND", install_roots=_NPM_ROOTS, login_command="codex login", install_hint="npm i -g @openai/codex @agentclientprotocol/codex-acp", npx_pkg="@agentclientprotocol/codex-acp"),
    _cat("claude", "Claude Code", "Anthropic", ["claude"], registry_id="claude-acp", priority="primary", acp_bins=["claude-agent-acp"], env_var="OPTIFORGE_CLAUDE_COMMAND", install_roots=["~/.claude/local", *_NPM_ROOTS], login_command="claude", install_hint="npm i -g @anthropic-ai/claude-code @agentclientprotocol/claude-agent-acp", npx_pkg="@agentclientprotocol/claude-agent-acp"),
    _cat("gemini", "Gemini CLI", "Google", ["gemini"], acp_bin_args=["--acp"], env_var="OPTIFORGE_GEMINI_COMMAND", install_roots=_NPM_ROOTS, login_command="gemini", npx_pkg="@google/gemini-cli"),
    _cat("cursor", "Cursor", "Cursor", ["cursor-agent", "cursor"], acp_bins=["cursor-agent"], acp_bin_args=["acp"], env_var="OPTIFORGE_CURSOR_COMMAND", install_roots=["${LOCALAPPDATA}/Programs/cursor/resources/app/bin", "~/.local/bin"], login_command="cursor-agent login", app_dirs=["Programs/cursor"], registry_installable=True),
    _cat("opencode", "OpenCode", "OpenCode", ["opencode"], acp_bin_args=["acp"], env_var="OPTIFORGE_OPENCODE_COMMAND", install_roots=["~/.opencode/bin", "~/.local/bin"], cfg_paths=[".config/opencode"], registry_installable=True),
    _cat("deepseek", "DeepSeek Harness", "DeepSeek", ["dsh"], registry_id="dsh", acp_bin_args=["--profile", "acp"], env_var="OPTIFORGE_DEEPSEEK_COMMAND", install_roots=_NPM_ROOTS, install_hint="npm i -g @deepseek-ai/dsh@latest", npx_pkg="@deepseek-ai/dsh", cfg_paths=[".dsh", ".deepseek"]),
    _cat("hermes", "Hermes Agent", "NousResearch", ["hermes"], acp_bin_args=["acp"], env_var="OPTIFORGE_HERMES_COMMAND", install_roots=["~/.local/bin"], install_hint_zh="安装 NousResearch Hermes Agent 后可直接通过 `hermes acp` 接入。", install_hint_en="Install Hermes Agent and connect via `hermes acp`."),
    _cat("pi", "Pi Agent", "Pi", ["pi", "pi-acp"], registry_id="pi-acp", acp_bins=["pi-acp"], env_var="OPTIFORGE_PI_COMMAND", install_roots=_NPM_ROOTS, install_hint="npm i -g @earendil-works/pi-coding-agent pi-acp", npx_pkg="pi-acp"),
    _cat("qoder", "Qoder CLI", "Alibaba", ["qodercli", "qodercn"], registry_id="qodercli", acp_bin_args=["--acp"], env_var="OPTIFORGE_QODER_COMMAND", install_roots=_NPM_ROOTS, login_command="qodercli login", install_hint="npm i -g @qoder-ai/qodercli && qodercli login", npx_pkg="@qoder-ai/qodercli"),
    _cat("grok", "Grok Build", "xAI", ["grok"], registry_id="grok-build", acp_bin_args=["agent", "stdio"], env_var="OPTIFORGE_GROK_COMMAND", install_roots=_NPM_ROOTS, install_hint="npm i -g @xai-official/grok", npx_pkg="@xai-official/grok"),
    _cat("qwen", "Qwen Code", "Alibaba", ["qwen"], registry_id="qwen-code", acp_bin_args=["--acp"], npx_pkg="@qwen-code/qwen-code"),
    _cat("kimi", "Kimi Code", "Moonshot", ["kimi"], registry_id="kimi-code", acp_bin_args=["acp"], install_roots=["~/.kimi-code/bin", "~/.local/bin"], npx_pkg="@moonshot-ai/kimi-code"),
    _cat("copilot", "GitHub Copilot", "GitHub", ["copilot"], registry_id="github-copilot-cli", acp_bin_args=["--acp"], npx_pkg="@github/copilot"),
    _cat("cline", "Cline", "Cline", ["cline"], acp_bin_args=["--acp"], npx_pkg="cline"),
    _cat("goose", "Goose", "Block", ["goose"], acp_bin_args=["acp"], cfg_paths=[".config/goose"], registry_installable=True),
    _cat("kiro", "Kiro CLI", "AWS", ["kiro-cli"], acp_bin_args=["acp"], login_command="kiro-cli login"),
    _cat("codebuddy", "CodeBuddy", "Tencent", ["codebuddy"], registry_id="codebuddy-code", acp_bin_args=["--acp"], install_roots=["${LOCALAPPDATA}/codebuddy/bin", "~/.local/bin"], npx_pkg="@tencent-ai/codebuddy-code"),
    _cat("auggie", "Auggie CLI", "Augment", ["auggie"], acp_bin_args=["--acp"], npx_pkg="@augmentcode/auggie", cfg_paths=[".augment"]),
    _cat("kilo", "Kilo Code", "Kilo", ["kilo"], acp_bin_args=["acp"], npx_pkg="@kilocode/cli", cfg_paths=[".kilocode"], registry_installable=True),
    _cat("minimax", "MiniMax Code", "MiniMax", ["mcode", "minimax-code"], registry_id="minimax-code", acp_bin_args=["acp"], npx_pkg="@minimax-ai/code-acp"),
    _cat("glm", "GLM Agent", "Zhipu", ["glm-acp-agent"], registry_id="glm-acp-agent", npx_pkg="glm-acp-agent"),
    _cat("amp", "Amp", "Sourcegraph", ["amp-acp", "amp"], registry_id="amp-acp", acp_bins=["amp-acp"], cfg_paths=[".config/amp"], registry_installable=True),
    _cat("mistral", "Mistral Vibe", "Mistral", ["vibe-acp"], registry_id="mistral-vibe", cfg_paths=[".vibe"], registry_installable=True),
    _cat("trae", "TRAE", "ByteDance", ["trae-solo-cn", "trae"], registry_id=None, transport="mcp", acp_bins=[], install_roots=["${LOCALAPPDATA}/Programs/TRAE SOLO CN/bin", "${LOCALAPPDATA}/Programs/Trae/bin"], app_dirs=["Programs/TRAE SOLO CN", "Programs/Trae"], supports_acp=False),
]

SUPPORTED_AGENT_IDS = {entry["id"] for entry in _CATALOG} | {"custom"}


def _evaluate_entry(
    spec: dict[str, Any],
    *,
    home: Path,
    local_app: Path | None,
    extra_dirs: list[Path],
    npx_bin: str | None,
    bin_dir: Path | None = None,
    model_cache_path: Path | None = None,
    override: dict[str, Any] | None = None,
    last_probe: dict[str, Any] | None = None,
    include_external_history: bool = False,
) -> dict[str, Any]:
    aid = spec["id"]
    ov_cmd = (override or {}).get("command") or None
    ov_args = list((override or {}).get("args") or []) if override and override.get("args") else None

    cli_bin, cli_source = (
        resolve_harness_executable(
            spec["cli_bins"],
            install_roots=spec.get("install_roots"),
            extra_dirs=extra_dirs,
            home=home,
        )
        if spec.get("cli_bins")
        else (None, None)
    )
    acp_bin, acp_source = (
        resolve_harness_executable(
            spec["acp_bins"],
            configured=ov_cmd,
            env_var=spec.get("env_var"),
            install_roots=spec.get("install_roots"),
            extra_dirs=extra_dirs,
            home=home,
        )
        if (spec.get("acp_bins") or ov_cmd)
        else (None, None)
    )
    reg_args: list[str] = []

    if not acp_bin and not ov_cmd and spec.get("registry_id"):
        bin_candidates = [
            f"{n}.exe" if os.name == "nt" and not n.endswith(".exe") else n
            for n in (spec.get("acp_bins") or [])
        ]
        acp_bin, reg_args = find_installed_binary(spec["registry_id"], bin_candidates, base_dir=bin_dir)
        if acp_bin:
            acp_source = "registry-bin"

    if aid == "cursor" and not acp_bin and cli_bin and "cursor-agent" in cli_bin.lower():
        acp_bin = cli_bin
        acp_source = cli_source

    cfg_detected = any(_dir_exists(home / rel) for rel in spec.get("cfg_paths", []))
    app_installed = bool(
        local_app and any(_dir_exists(local_app / rel) for rel in spec.get("app_dirs", []))
    )

    acp_exec: list[str] | None = None
    acp_command: str | None = None
    npx_pkg = spec.get("npx_pkg")
    npx_args = list(spec.get("npx_args") or [])
    discovered_from = acp_source or cli_source

    if acp_bin:
        if ov_args is not None:
            bin_args = ov_args
        elif reg_args:
            bin_args = reg_args
        elif aid == "antigravity":
            exe_name = Path(acp_bin).name.lower()
            bin_args = ["acp"] if exe_name.startswith("agy") and "server" not in exe_name else []
        else:
            bin_args = list(spec.get("acp_bin_args") or [])
        acp_exec = [acp_bin, *bin_args]
        acp_command = " ".join([acp_bin, *bin_args]).strip()
    elif npx_bin and npx_pkg and spec.get("supports_acp"):
        acp_exec = [npx_bin, "-y", npx_pkg, *npx_args]
        acp_command = " ".join(["npx", "-y", npx_pkg, *npx_args]).strip()
        discovered_from = discovered_from or "npx"

    if acp_bin:
        status = "ready"
    elif cli_bin and acp_exec:
        status = "adapter_via_npx"
    elif npx_pkg and npx_bin and spec.get("supports_acp"):
        status = "npx_on_demand"
    elif cli_bin or cfg_detected or app_installed:
        status = "external_mcp_ready"
    else:
        status = "missing"

    detected_locally = bool(cli_bin or acp_bin or cfg_detected or app_installed)
    supports_acp = bool(spec.get("supports_acp") and acp_exec is not None)
    registry_installable = bool(spec.get("registry_installable") and not acp_bin)

    detected_models, configured_model = discover_local_models(
        aid, home, cache_path=model_cache_path, include_external_history=include_external_history
    )

    display_acp_command = _redact_home_path(acp_command, home)
    display_cli_path = _redact_home_path(cli_bin or acp_bin, home)
    display_acp_path = _redact_home_path(acp_bin, home)

    if status == "ready":
        hint_zh = f"已就绪：{display_acp_command}"
        hint_en = f"Ready locally via `{display_acp_command}`."
    elif status == "adapter_via_npx":
        hint_zh = f"已检测到本地 CLI，可通过 `{display_acp_command}` 一键连接。"
        hint_en = f"CLI detected; connect one-click via `{display_acp_command}`."
    elif status == "npx_on_demand":
        hint_zh = f"未预装原生二进制，点击连接将通过 `{display_acp_command}` 按需拉起。"
        hint_en = f"Run on-demand via `{display_acp_command}`."
    elif status == "external_mcp_ready":
        if registry_installable:
            hint_zh = "已检测到本地客户端，可点击一键安装官方 ACP 服务或通过 MCP 联动。"
            hint_en = "Client detected; click to install official ACP binary or bridge via MCP."
        else:
            hint_zh = f"已检测到 {spec['name']} 本地安装，可通过 MCP 桥接配置文件联动。"
            hint_en = f"{spec['name']} detected locally; connect via MCP config below."
    else:
        hint_zh = spec.get("install_hint_zh") or f"未检测到 {spec['name']} 本地命令行或配置目录。"
        hint_en = spec.get("install_hint_en") or f"{spec['name']} CLI or config directory not found locally."

    return {
        "id": aid,
        "registry_id": spec.get("registry_id"),
        "registry_installable": registry_installable,
        "is_custom": False,
        "name": spec["name"],
        "vendor": spec["vendor"],
        "priority": spec["priority"],
        "transport": spec.get("transport", "acp"),
        "status": status,
        "detected_locally": detected_locally,
        "discovered_from": discovered_from,
        "cli_path": display_cli_path,
        "acp_adapter_path": display_acp_path,
        "config_detected": cfg_detected or app_installed,
        "acp_command": display_acp_command,
        "acp_exec": acp_exec,
        "login_command": spec.get("login_command"),
        "install_hint_zh": spec.get("install_hint_zh"),
        "install_hint_en": spec.get("install_hint_en"),
        "supports_acp": supports_acp,
        "supports_chat": supports_acp,
        "supports_mcp": True,
        "detected_models": detected_models,
        "configured_model": configured_model,
        "default_models": [m["value"] for m in detected_models],
        "desktop_permissions": None,
        "last_probe": last_probe,
        "hint": hint_zh,
        "hint_zh": hint_zh,
        "hint_en": hint_en,
    }


def _evaluate_custom_entry(
    entry: dict[str, Any],
    *,
    home: Path,
    model_cache_path: Path | None = None,
    last_probe: dict[str, Any] | None = None,
    include_external_history: bool = False,
) -> dict[str, Any]:
    aid = str(entry["id"])
    transport = str(entry.get("transport") or "acp")
    detected_models, configured_model = discover_local_models(
        aid, home, cache_path=model_cache_path, include_external_history=include_external_history
    )
    if transport == "openai_compat":
        def_model = str(entry.get("default_model") or "").strip()
        if def_model and not any(m["value"] == def_model for m in detected_models):
            detected_models.insert(0, {"value": def_model, "name": def_model})
        if def_model and not configured_model:
            configured_model = def_model
        base_url = str(entry.get("base_url") or "")
        preset = str(entry.get("preset") or "custom").upper()
        hint_zh = f"OpenAI 兼容接口 ({preset}) · {base_url}"
        hint_en = f"OpenAI-compatible ({preset}) · {base_url}"
        acp_command = None
        acp_exec = None
        supports_acp = False
        cli_path = base_url
    else:
        cmd_str = str(entry.get("command") or "").strip()
        args_list = [str(a) for a in (entry.get("args") or [])]
        resolved_cmd, src = resolve_harness_executable([cmd_str], extra_dirs=_probe_extra_dirs(home), home=home)
        acp_exec = [resolved_cmd or cmd_str, *args_list]
        acp_command = _redact_home_path(" ".join([cmd_str, *args_list]).strip(), home)
        hint_zh = f"自定义 ACP · `{acp_command}`"
        hint_en = f"Custom ACP · `{acp_command}`"
        supports_acp = True
        cli_path = _redact_home_path(resolved_cmd or cmd_str, home)
        preset = src or "custom"

    return {
        "id": aid,
        "registry_id": None,
        "registry_installable": False,
        "is_custom": True,
        "name": str(entry.get("name") or aid),
        "vendor": str(entry.get("preset") or ("HTTP API" if transport == "openai_compat" else "Custom")).title(),
        "priority": "custom",
        "transport": transport,
        "status": "ready",
        "detected_locally": True,
        "discovered_from": "registry",
        "cli_path": cli_path,
        "acp_adapter_path": None,
        "config_detected": True,
        "acp_command": acp_command,
        "acp_exec": acp_exec,
        "base_url": entry.get("base_url"),
        "has_api_key": entry.get("has_api_key", False),
        "api_key_preview": entry.get("api_key_preview", ""),
        "default_model": entry.get("default_model", ""),
        "login_command": None,
        "supports_acp": supports_acp,
        "supports_chat": True,
        "supports_mcp": False,
        "detected_models": detected_models,
        "configured_model": configured_model,
        "default_models": [m["value"] for m in detected_models],
        "desktop_permissions": None,
        "last_probe": last_probe,
        "hint": hint_zh,
        "hint_zh": hint_zh,
        "hint_en": hint_en,
    }


def _resolve_python_executable(workspace_root: Path) -> str | None:
    """Prefer the active backend Python interpreter or workspace .venv over global PATH Python."""
    if not getattr(sys, "frozen", False) and sys.executable:
        cur = Path(sys.executable)
        if "python" in cur.name.lower() and _dir_exists(cur):
            return str(cur)
    venv_candidates = (
        [workspace_root / ".venv" / "Scripts" / "python.exe"]
        if os.name == "nt"
        else [workspace_root / ".venv" / "bin" / "python", workspace_root / ".venv" / "bin" / "python3"]
    )
    for cand in venv_candidates:
        if _dir_exists(cand):
            return str(cand)
    return shutil.which("python")


def detect_agents(
    workspace_root: Path,
    service_url: str | None = None,
    service_file: str | None = None,
    *,
    home_override: Path | None = None,
    bin_dir_override: Path | None = None,
    model_cache_path: Path | None = None,
    registry: AgentRegistry | None = None,
    include_external_history: bool = False,
) -> dict[str, Any]:
    """Probe local CLIs (5-stage), official ACP Registry binaries, custom hosts, models & proxy."""
    home = home_override if home_override is not None else Path.home()
    local_app = (
        None
        if home_override is not None
        else (Path(os.environ.get("LOCALAPPDATA", "")) if os.environ.get("LOCALAPPDATA") else None)
    )
    extra_dirs = _probe_extra_dirs(home)

    toolchains = {
        "node": resolve_harness_executable(["node"], extra_dirs=extra_dirs, home=home)[0],
        "npx": resolve_harness_executable(["npx"], extra_dirs=extra_dirs, home=home)[0],
        "uv": resolve_harness_executable(["uv"], extra_dirs=extra_dirs, home=home)[0],
        "python": _resolve_python_executable(workspace_root),
    }

    bridge_path = str((workspace_root / "mcp_bridge.py").resolve())
    server_path = str((workspace_root / "server.py").resolve())
    svc_file = service_file or str((workspace_root / "output" / "workbench_service" / "service.json").resolve())

    eff_registry = registry
    if eff_registry is None and home_override is None:
        eff_registry = AgentRegistry()

    agents = [
        _evaluate_entry(
            spec,
            home=home,
            local_app=local_app,
            extra_dirs=extra_dirs,
            npx_bin=toolchains["npx"],
            bin_dir=bin_dir_override,
            model_cache_path=model_cache_path,
            override=eff_registry.get_agent_override(spec["id"]) if eff_registry else None,
            last_probe=eff_registry.get_probe(spec["id"]) if eff_registry else None,
            include_external_history=include_external_history,
        )
        for spec in _CATALOG
    ]

    custom_entries = eff_registry.list_custom_agents(include_secrets=False) if eff_registry else []
    for ce in custom_entries:
        agents.append(
            _evaluate_custom_entry(
                ce,
                home=home,
                model_cache_path=model_cache_path,
                last_probe=eff_registry.get_probe(ce["id"]) if eff_registry else None,
                include_external_history=include_external_history,
            )
        )

    # Do not freeze an ephemeral --port 0 URL into static external MCP configs;
    # mcp_bridge.py dynamically discovers the live URL from OPTIFORGE_SERVICE_FILE.
    mcp_env = {
        "OPTIFORGE_SERVICE_FILE": svc_file,
    }
    py_exe = toolchains["python"] or "python"
    mcp_config = {
        "mcpServers": {
            "optiforge": {
                "command": py_exe,
                "args": ["-B", bridge_path],
                "env": mcp_env,
            }
        }
    }
    toml_env_lines = "\n".join(f"{k} = {json.dumps(v)}" for k, v in mcp_env.items())
    codex_toml = (
        "[mcp_servers.optiforge]\n"
        f"command = {json.dumps(py_exe)}\n"
        f"args = [{json.dumps('-B')}, {json.dumps(bridge_path)}]\n"
        "\n[mcp_servers.optiforge.env]\n"
        f"{toml_env_lines}\n"
    )
    json_str = json.dumps(mcp_config, ensure_ascii=False, indent=2)

    detected_count = sum(1 for a in agents if a["detected_locally"])
    proxy_info = (
        eff_registry.get_proxy()
        if eff_registry
        else {"enabled": False, "url": "http://127.0.0.1:7890", "detected_system_proxy": detect_system_proxy()}
    )

    return {
        "status": "success",
        "registry_version": "1.0.0",
        "catalog_count": len(_CATALOG),
        "custom_count": len(custom_entries),
        "detected_count": detected_count,
        "toolchains": toolchains,
        "proxy": proxy_info,
        "agents": agents,
        "mcp_bridge": {
            "bridge_script": bridge_path,
            "server_script": server_path,
            "service_url": service_url,
            "snippet": mcp_config,
            "configs": {
                "codex_toml": codex_toml,
                "claude_json": json_str,
                "antigravity_json": json_str,
                "cursor_json": json_str,
            },
        },
    }
