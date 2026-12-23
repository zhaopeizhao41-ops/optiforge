"""Local CLI token & estimated-cost usage aggregator (Claude Code + Codex JSONL + Live ACP)."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any

# Indicative USD per 1M tokens: (input, output, cache_read, cache_write)
_MODEL_PRICING: list[tuple[str, tuple[float, float, float, float]]] = [
    ("claude-opus-5", (15.0, 75.0, 1.5, 18.75)),
    ("claude-opus-4", (15.0, 75.0, 1.5, 18.75)),
    ("claude-sonnet-4", (3.0, 15.0, 0.3, 3.75)),
    ("claude-haiku-4", (1.0, 5.0, 0.1, 1.25)),
    ("claude-3-5-haiku", (0.8, 4.0, 0.08, 1.0)),
    ("gpt-5.3-codex", (2.0, 8.0, 0.5, 2.0)),
    ("gpt-5.2-codex", (2.0, 8.0, 0.5, 2.0)),
    ("gpt-5.1-codex-mini", (0.5, 2.0, 0.125, 0.5)),
    ("gpt-5", (2.0, 8.0, 0.5, 2.0)),
    ("o3", (2.0, 8.0, 0.5, 2.0)),
    ("o4-mini", (1.1, 4.4, 0.275, 1.1)),
    ("gemini-3", (2.0, 12.0, 0.5, 2.0)),
    ("gemini-2.5-pro", (1.25, 10.0, 0.31, 1.25)),
    ("gemini-2.5-flash", (0.15, 0.60, 0.0375, 0.15)),
]

_DEFAULT_PRICE = (2.0, 8.0, 0.4, 2.0)

# Cache parsed numeric event records by (path, mtime_ns, size)
_FILE_CACHE: dict[str, tuple[int, int, list[dict[str, Any]]]] = {}


def estimate_cost_usd(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
) -> float:
    low = (model or "").lower()
    in_p, out_p, cr_p, cw_p = _DEFAULT_PRICE
    for prefix, rates in _MODEL_PRICING:
        if prefix in low:
            in_p, out_p, cr_p, cw_p = rates
            break
    cost = (
        input_tokens * in_p
        + output_tokens * out_p
        + cache_read_tokens * cr_p
        + cache_write_tokens * cw_p
    ) / 1_000_000.0
    return round(cost, 6)


def _to_int(val: Any) -> int:
    try:
        n = int(val)
        return max(0, n)
    except (TypeError, ValueError):
        return 0


def _parse_date(ts: Any, fallback_ts: float) -> str:
    if isinstance(ts, str) and len(ts) >= 10 and ts[4] == "-" and ts[7] == "-":
        return ts[:10]
    return datetime.fromtimestamp(fallback_ts, tz=timezone.utc).strftime("%Y-%m-%d")


def _parse_claude_file(path: Path, mtime: float) -> list[dict[str, Any]]:
    by_msg_id: dict[str, dict[str, Any]] = {}
    anon_records: list[dict[str, Any]] = []
    session_key = f"claude:{path.stem}"

    try:
        raw_lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return []

    for line in raw_lines:
        if '"usage"' not in line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        msg = obj.get("message")
        if not isinstance(msg, dict):
            continue
        usage = msg.get("usage")
        if not isinstance(usage, dict):
            continue
        model = str(msg.get("model") or obj.get("model") or "").strip()
        if not model or model == "<synthetic>":
            continue

        inp = _to_int(usage.get("input_tokens"))
        out = _to_int(usage.get("output_tokens"))
        cw = _to_int(usage.get("cache_creation_input_tokens"))
        cr = _to_int(usage.get("cache_read_input_tokens"))
        total = _to_int(usage.get("total_tokens")) or (inp + out + cw + cr)
        if total <= 0:
            continue

        comp_details = usage.get("completion_tokens_details") or {}
        out_details = usage.get("output_tokens_details") or {}
        reasoning = _to_int(comp_details.get("reasoning_tokens") or out_details.get("thinking_tokens"))

        rec = {
            "provider": "claude",
            "session": str(obj.get("sessionId") or session_key),
            "date": _parse_date(obj.get("timestamp"), mtime),
            "model": model,
            "input_tokens": inp,
            "output_tokens": out,
            "cache_read_tokens": cr,
            "cache_write_tokens": cw,
            "reasoning_tokens": reasoning,
            "total_tokens": total,
        }
        mid = msg.get("id") or obj.get("uuid")
        if isinstance(mid, str) and mid:
            prev = by_msg_id.get(mid)
            if prev is None or rec["total_tokens"] >= prev["total_tokens"]:
                by_msg_id[mid] = rec
        else:
            anon_records.append(rec)

    return list(by_msg_id.values()) + anon_records


def _parse_codex_file(path: Path, mtime: float) -> list[dict[str, Any]]:
    by_resp_id: dict[str, dict[str, Any]] = {}
    anon_records: list[dict[str, Any]] = []
    current_model = "codex"
    session_key = f"codex:{path.stem}"

    try:
        raw_lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return []

    for line in raw_lines:
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        etype = obj.get("type")
        payload = obj.get("payload")
        if not isinstance(payload, dict):
            continue

        if etype == "turn_context":
            m = payload.get("model")
            if isinstance(m, str) and m.strip():
                current_model = m.strip()
            continue

        usage = None
        if etype == "token_usage_record" and isinstance(payload.get("usage"), dict):
            usage = payload["usage"]
        elif etype == "event_msg" and payload.get("type") == "token_count":
            info = payload.get("info")
            if isinstance(info, dict) and isinstance(info.get("last_token_usage"), dict):
                usage = info["last_token_usage"]

        if not isinstance(usage, dict):
            continue

        inp_raw = _to_int(usage.get("input_tokens"))
        cr = _to_int(usage.get("cached_input_tokens") or usage.get("cache_read_input_tokens"))
        cw = _to_int(usage.get("cache_write_input_tokens"))
        # In Codex API usage, input_tokens includes cached_input_tokens; separate non-cached input.
        non_cached_inp = max(0, inp_raw - cr) if inp_raw >= cr else inp_raw
        out = _to_int(usage.get("output_tokens"))
        reasoning = _to_int(usage.get("reasoning_output_tokens"))
        total = _to_int(usage.get("total_tokens")) or (inp_raw + cw + out)
        if total <= 0:
            continue

        rec = {
            "provider": "codex",
            "session": str(payload.get("session_id") or payload.get("thread_id") or session_key),
            "date": _parse_date(obj.get("timestamp"), mtime),
            "model": current_model,
            "input_tokens": non_cached_inp,
            "output_tokens": out,
            "cache_read_tokens": cr,
            "cache_write_tokens": cw,
            "reasoning_tokens": reasoning,
            "total_tokens": total,
        }
        rid = payload.get("response_id")
        if isinstance(rid, str) and rid:
            prev = by_resp_id.get(rid)
            if prev is None or rec["total_tokens"] >= prev["total_tokens"]:
                by_resp_id[rid] = rec
        else:
            anon_records.append(rec)

    return list(by_resp_id.values()) + anon_records


def _scan_dir(root: Path | None, parser) -> list[dict[str, Any]]:
    if root is None or not root.exists():
        return []
    records: list[dict[str, Any]] = []
    try:
        files = list(root.rglob("*.jsonl"))
    except OSError:
        return []
    for fpath in files:
        try:
            st = fpath.stat()
        except OSError:
            continue
        key = str(fpath)
        cached = _FILE_CACHE.get(key)
        if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            records.extend(cached[2])
        else:
            parsed = parser(fpath, st.st_mtime)
            _FILE_CACHE[key] = (st.st_mtime_ns, st.st_size, parsed)
            records.extend(parsed)
    return records


def _empty_bucket() -> dict[str, Any]:
    return {
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "reasoning_tokens": 0,
        "total_tokens": 0,
        "estimated_usd": 0.0,
        "turns": 0,
        "sessions": 0,
    }


def _aggregate(records: list[dict[str, Any]]) -> dict[str, Any]:
    bucket = _empty_bucket()
    sessions: set[str] = set()
    cost_sum = 0.0
    for r in records:
        bucket["input_tokens"] += r["input_tokens"]
        bucket["output_tokens"] += r["output_tokens"]
        bucket["cache_read_tokens"] += r["cache_read_tokens"]
        bucket["cache_write_tokens"] += r["cache_write_tokens"]
        bucket["reasoning_tokens"] += r["reasoning_tokens"]
        bucket["total_tokens"] += r["total_tokens"]
        bucket["turns"] += 1
        sessions.add(r["session"])
        cost_sum += estimate_cost_usd(
            r["model"],
            r["input_tokens"],
            r["output_tokens"],
            r["cache_read_tokens"],
            r["cache_write_tokens"],
        )
    bucket["sessions"] = len(sessions)
    bucket["estimated_usd"] = round(cost_sum, 4)
    return bucket


def collect_usage_report(
    live_sessions: dict[str, Any] | None = None,
    *,
    claude_root: Path | None = None,
    codex_root: Path | None = None,
    include_external_cli: bool = False,
) -> dict[str, Any]:
    """Collect privacy-safe token & estimated cost analytics across live ACP and optional local CLIs."""
    all_records: list[dict[str, Any]] = []
    if include_external_cli:
        home = Path.home()
        c_root = claude_root if claude_root is not None else (home / ".claude" / "projects")
        x_root = codex_root if codex_root is not None else (home / ".codex" / "sessions")
        all_records = _scan_dir(c_root, _parse_claude_file) + _scan_dir(x_root, _parse_codex_file)

    now_utc = datetime.now(timezone.utc)
    today_str = now_utc.strftime("%Y-%m-%d")
    d7_cutoff = (now_utc - timedelta(days=6)).strftime("%Y-%m-%d")
    d30_cutoff = (now_utc - timedelta(days=29)).strftime("%Y-%m-%d")

    live_map: dict[str, Any] = {}
    live_records: list[dict[str, Any]] = []
    if isinstance(live_sessions, dict):
        for aid, u in live_sessions.items():
            if not isinstance(u, dict):
                continue
            live_map[aid] = u
            tot = _to_int(u.get("total_tokens"))
            if tot > 0 or _to_int(u.get("turns")) > 0:
                live_records.append({
                    "provider": "live_acp",
                    "session": f"acp:{aid}",
                    "date": today_str,
                    "model": str(u.get("model") or aid),
                    "input_tokens": _to_int(u.get("input_tokens")),
                    "output_tokens": _to_int(u.get("output_tokens")),
                    "cache_read_tokens": _to_int(u.get("cached_tokens")),
                    "cache_write_tokens": 0,
                    "reasoning_tokens": _to_int(u.get("thought_tokens")),
                    "total_tokens": tot,
                })

    combined = all_records + live_records
    windows = {
        "today": _aggregate([r for r in combined if r["date"] == today_str]),
        "last_7d": _aggregate([r for r in combined if r["date"] >= d7_cutoff]),
        "last_30d": _aggregate([r for r in combined if r["date"] >= d30_cutoff]),
        "all_time": _aggregate(combined),
    }

    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in combined:
        if r["date"] >= d7_cutoff:
            by_date[r["date"]].append(r)

    daily_7d: list[dict[str, Any]] = []
    for offset in range(6, -1, -1):
        d = (now_utc - timedelta(days=offset)).strftime("%Y-%m-%d")
        agg = _aggregate(by_date.get(d, []))
        daily_7d.append({
            "date": d,
            "total_tokens": agg["total_tokens"],
            "input_tokens": agg["input_tokens"] + agg["cache_read_tokens"] + agg["cache_write_tokens"],
            "output_tokens": agg["output_tokens"],
            "estimated_usd": agg["estimated_usd"],
        })

    by_provider = {
        "claude": _aggregate([r for r in combined if r["provider"] == "claude"]),
        "codex": _aggregate([r for r in combined if r["provider"] == "codex"]),
        "live_acp": _aggregate(live_records),
    }

    by_model_buckets: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in combined:
        by_model_buckets[(r["model"], r["provider"])].append(r)

    by_model: list[dict[str, Any]] = []
    for (model, prov), recs in by_model_buckets.items():
        agg = _aggregate(recs)
        by_model.append({
            "model": model,
            "provider": prov,
            "input_tokens": agg["input_tokens"],
            "output_tokens": agg["output_tokens"],
            "cache_tokens": agg["cache_read_tokens"] + agg["cache_write_tokens"],
            "total_tokens": agg["total_tokens"],
            "estimated_usd": agg["estimated_usd"],
            "turns": agg["turns"],
        })
    by_model.sort(key=lambda item: item["total_tokens"], reverse=True)

    return {
        "status": "success",
        "generated_at": now_utc.isoformat(timespec="seconds"),
        "is_estimate": True,
        "include_external_cli": bool(include_external_cli),
        "windows": windows,
        "daily_7d": daily_7d,
        "by_provider": by_provider,
        "by_model": by_model[:12],
        "live_sessions": live_map,
    }
