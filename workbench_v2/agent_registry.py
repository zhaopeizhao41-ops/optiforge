"""Persistent universal Agent Registry, proxy settings, overrides, and probe telemetry."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shlex
import threading
from typing import Any
from urllib.parse import urlparse
import uuid

from workbench_v2.harness_discovery import detect_system_proxy, validate_proxy_url

DEFAULT_REGISTRY_PATH = Path.home() / ".optiforge" / "agent-registry.json"
DEFAULT_PROXY_URL = "http://127.0.0.1:7890"

_RESERVED_BUILTIN_IDS = {
    "antigravity", "codex", "claude", "gemini", "cursor", "opencode", "qwen",
    "kimi", "copilot", "cline", "goose", "kiro", "codebuddy", "auggie", "kilo",
    "minimax", "glm", "amp", "mistral", "trae", "deepseek", "hermes", "pi",
    "qoder", "grok", "custom",
}

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def resolve_api_key(stored_key: str | None) -> str:
    """Resolve stored API key literal or `env:VAR_NAME` indirection."""
    raw = str(stored_key or "").strip()
    if not raw:
        return ""
    if raw.lower().startswith("env:"):
        var_name = raw[4:].strip()
        return os.environ.get(var_name, "") if var_name else ""
    return raw


def mask_api_key(stored_key: str | None) -> str:
    """Return a non-secret display preview of a stored API key."""
    raw = str(stored_key or "").strip()
    if not raw:
        return ""
    if raw.lower().startswith("env:"):
        return raw
    if len(raw) <= 8:
        return "***"
    return f"{raw[:3]}...{raw[-4:]}"


def _slugify(raw: str) -> str:
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", (raw or "").strip().lower()).strip("-_")
    if not cleaned:
        cleaned = f"agent-{uuid.uuid4().hex[:6]}"
    if not cleaned[0].isalnum():
        cleaned = f"a-{cleaned}"
    return cleaned[:48]


def _validate_http_url(raw_url: str) -> str:
    val = (raw_url or "").strip()
    if not val:
        raise ValueError("base_url is required for openai_compat agents")
    parsed = urlparse(val)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"base_url must use http:// or https://: {raw_url}")
    return val.rstrip("/")


def _sanitize_custom_agent_public(entry: dict[str, Any]) -> dict[str, Any]:
    out = deepcopy(entry)
    if out.get("transport") == "openai_compat":
        raw_key = str(out.pop("api_key", "") or "")
        out["has_api_key"] = bool(raw_key.strip())
        out["api_key_preview"] = mask_api_key(raw_key)
    else:
        out.pop("api_key", None)
    return out


class AgentRegistry:
    """Thread-safe persistent JSON store for universal ACP & OpenAI-compat agents."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else DEFAULT_REGISTRY_PATH
        self._lock = threading.RLock()
        self._state = self._load()

    def _default_state(self) -> dict[str, Any]:
        return {
            "version": 1,
            "default_agent_id": "antigravity",
            "proxy_enabled": False,
            "proxy_url": DEFAULT_PROXY_URL,
            "custom_agents": [],
            "overrides": {},
            "probes": {},
        }

    def _load(self) -> dict[str, Any]:
        base = self._default_state()
        if not self.path.is_file():
            return base
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return base
        if not isinstance(data, dict):
            return base
        base["default_agent_id"] = str(data.get("default_agent_id") or "antigravity")
        base["proxy_enabled"] = bool(data.get("proxy_enabled", False))
        base["proxy_url"] = str(data.get("proxy_url") or DEFAULT_PROXY_URL)
        raw_custom = data.get("custom_agents")
        base["custom_agents"] = [dict(x) for x in raw_custom if isinstance(x, dict) and x.get("id")] if isinstance(raw_custom, list) else []
        raw_ov = data.get("overrides")
        base["overrides"] = {str(k): dict(v) for k, v in raw_ov.items() if isinstance(v, dict)} if isinstance(raw_ov, dict) else {}
        raw_pr = data.get("probes")
        base["probes"] = {str(k): dict(v) for k, v in raw_pr.items() if isinstance(v, dict)} if isinstance(raw_pr, dict) else {}
        return base

    def _save_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f"{self.path.name}.{uuid.uuid4().hex[:8]}.tmp")
        try:
            tmp.write_text(json.dumps(self._state, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)
        finally:
            tmp.unlink(missing_ok=True)

    def get_proxy(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": bool(self._state.get("proxy_enabled", False)),
                "url": str(self._state.get("proxy_url") or DEFAULT_PROXY_URL),
                "detected_system_proxy": detect_system_proxy(),
            }

    def set_proxy(self, enabled: bool, url: str | None = None) -> dict[str, Any]:
        with self._lock:
            norm_url = str(self._state.get("proxy_url") or DEFAULT_PROXY_URL)
            if url is not None:
                trimmed = str(url).strip()
                norm_url = validate_proxy_url(trimmed) if trimmed else ""
            if bool(enabled) and not norm_url:
                raise ValueError("Proxy URL cannot be empty when proxy is enabled")
            changed = (
                bool(self._state.get("proxy_enabled")) != bool(enabled)
                or str(self._state.get("proxy_url") or "") != norm_url
            )
            self._state["proxy_enabled"] = bool(enabled)
            if norm_url:
                self._state["proxy_url"] = norm_url
            if changed:
                self._state["probes"] = {}
            self._save_locked()
            return {
                "enabled": bool(self._state["proxy_enabled"]),
                "url": str(self._state["proxy_url"]),
                "detected_system_proxy": detect_system_proxy(),
            }

    def list_custom_agents(self, *, include_secrets: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            items = self._state.get("custom_agents") or []
            if include_secrets:
                return deepcopy(items)
            return [_sanitize_custom_agent_public(item) for item in items]

    def get_custom_agent(self, agent_id: str, *, include_secrets: bool = False) -> dict[str, Any] | None:
        aid = str(agent_id or "").strip().lower()
        if not aid:
            return None
        with self._lock:
            for item in self._state.get("custom_agents") or []:
                if str(item.get("id") or "").lower() == aid:
                    return deepcopy(item) if include_secrets else _sanitize_custom_agent_public(item)
        return None

    def upsert_custom_agent(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("Invalid agent payload")
        transport = str(payload.get("transport") or "acp").strip().lower()
        if transport not in {"acp", "openai_compat"}:
            raise ValueError(f"Unsupported transport: {transport}")

        name = str(payload.get("name") or "").strip()
        raw_id = str(payload.get("id") or "").strip().lower()
        if not raw_id:
            base_slug = _slugify(name or transport)
            aid = base_slug if base_slug.startswith("custom-") else f"custom-{base_slug}"
            aid = aid[:48]
        else:
            aid = raw_id
        if not _SLUG_RE.match(aid):
            raise ValueError("Invalid agent id: use lowercase letters, digits, hyphens, or underscores")
        if aid in _RESERVED_BUILTIN_IDS:
            raise ValueError(f"Agent id `{aid}` is reserved for a built-in catalog agent")
        if not name:
            name = aid

        with self._lock:
            existing_idx = next(
                (i for i, x in enumerate(self._state["custom_agents"]) if x.get("id") == aid),
                None,
            )
            existing = self._state["custom_agents"][existing_idx] if existing_idx is not None else None

            if transport == "acp":
                raw_cmd = str(payload.get("command") or "").strip()
                if not raw_cmd:
                    raise ValueError("command is required for ACP agents")
                raw_args = payload.get("args")
                if isinstance(raw_args, list):
                    cmd_str = raw_cmd
                    args_list = [str(a) for a in raw_args if str(a).strip()]
                else:
                    parts = shlex.split(raw_cmd, posix=(os.name != "nt"))
                    cmd_str = parts[0] if parts else raw_cmd
                    args_list = parts[1:] if len(parts) > 1 else []
                raw_env = payload.get("env")
                env_dict = (
                    {str(k).strip(): str(v) for k, v in raw_env.items() if str(k).strip() and v is not None}
                    if isinstance(raw_env, dict)
                    else {}
                )
                entry: dict[str, Any] = {
                    "id": aid,
                    "name": name,
                    "transport": "acp",
                    "command": cmd_str,
                    "args": args_list,
                    "env": env_dict,
                    "updated_at": _now_iso(),
                }
            else:
                base_url = _validate_http_url(str(payload.get("base_url") or ""))
                incoming_key = payload.get("api_key")
                if (incoming_key is None or str(incoming_key) == "") and existing and existing.get("transport") == "openai_compat":
                    api_key = str(existing.get("api_key") or "")
                else:
                    api_key = str(incoming_key or "").strip()
                default_model = str(payload.get("default_model") or "").strip()
                preset = str(payload.get("preset") or "custom").strip().lower() or "custom"
                entry = {
                    "id": aid,
                    "name": name,
                    "transport": "openai_compat",
                    "preset": preset,
                    "base_url": base_url,
                    "api_key": api_key,
                    "default_model": default_model,
                    "updated_at": _now_iso(),
                }

            if existing_idx is not None:
                self._state["custom_agents"][existing_idx] = entry
            else:
                self._state["custom_agents"].append(entry)
            self._state.setdefault("probes", {}).pop(aid, None)
            self._save_locked()
            return _sanitize_custom_agent_public(entry)

    def delete_custom_agent(self, agent_id: str) -> bool:
        aid = str(agent_id or "").strip().lower()
        if not aid:
            return False
        with self._lock:
            before = len(self._state["custom_agents"])
            self._state["custom_agents"] = [x for x in self._state["custom_agents"] if x.get("id") != aid]
            removed = len(self._state["custom_agents"]) < before
            if removed:
                self._state.setdefault("probes", {}).pop(aid, None)
                self._save_locked()
            return removed

    def set_agent_override(
        self,
        agent_id: str,
        *,
        command: str | None = None,
        args: list[str] | None = None,
        env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        aid = str(agent_id or "").strip().lower()
        if not aid:
            raise ValueError("agent_id is required")
        with self._lock:
            ov = {
                "command": str(command).strip() if command else "",
                "args": [str(a) for a in (args or [])],
                "env": {str(k): str(v) for k, v in (env or {}).items() if str(k).strip()},
                "updated_at": _now_iso(),
            }
            if not ov["command"] and not ov["args"] and not ov["env"]:
                self._state.setdefault("overrides", {}).pop(aid, None)
            else:
                self._state.setdefault("overrides", {})[aid] = ov
            self._state.setdefault("probes", {}).pop(aid, None)
            self._save_locked()
            return deepcopy(ov)

    def get_agent_override(self, agent_id: str) -> dict[str, Any] | None:
        aid = str(agent_id or "").strip().lower()
        with self._lock:
            ov = (self._state.get("overrides") or {}).get(aid)
            return deepcopy(ov) if isinstance(ov, dict) else None

    def record_probe(self, agent_id: str, probe_result: dict[str, Any]) -> dict[str, Any]:
        aid = str(agent_id or "").strip().lower()
        clean = {
            "ok": bool(probe_result.get("ok")),
            "transport": str(probe_result.get("transport") or "acp"),
            "agent_name": probe_result.get("agent_name"),
            "agent_version": probe_result.get("agent_version"),
            "protocol_version": probe_result.get("protocol_version"),
            "auth_methods": deepcopy(probe_result.get("auth_methods") or []),
            "capabilities": deepcopy(probe_result.get("capabilities") or {}),
            "models_count": probe_result.get("models_count"),
            "error": probe_result.get("error"),
            "probed_at": str(probe_result.get("probed_at") or _now_iso()),
        }
        with self._lock:
            self._state.setdefault("probes", {})[aid] = clean
            self._save_locked()
            return deepcopy(clean)

    def get_probe(self, agent_id: str) -> dict[str, Any] | None:
        aid = str(agent_id or "").strip().lower()
        with self._lock:
            p = (self._state.get("probes") or {}).get(aid)
            return deepcopy(p) if isinstance(p, dict) else None

    def public_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "status": "success",
                "version": self._state.get("version", 1),
                "default_agent_id": self._state.get("default_agent_id", "antigravity"),
                "proxy": self.get_proxy(),
                "custom_agents": self.list_custom_agents(include_secrets=False),
                "overrides": deepcopy(self._state.get("overrides") or {}),
                "probes": deepcopy(self._state.get("probes") or {}),
            }
