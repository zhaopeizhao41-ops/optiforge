"""ACP reverse-request client capabilities: workspace-jailed fs/read_text_file & terminal/*.

Modeled after Agentero (`src-tauri/src/features/agent/acp/terminal.rs`).
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
import shutil
import subprocess
from typing import Any
import uuid


DEFAULT_OUTPUT_BYTE_LIMIT = 1024 * 1024  # 1 MiB (per Agentero)
MAX_FS_READ_BYTES = 512 * 1024
_PROTECTED_DIR_NAMES = frozenset({"workbench_service"})
_PROTECTED_FILE_NAMES = frozenset({"service.json", "agent_conversations.json"})


def _is_protected_workbench_path(resolved: Path) -> bool:
    parts_low = [p.lower() for p in resolved.parts]
    if any(part in _PROTECTED_DIR_NAMES for part in parts_low):
        return True
    if resolved.name.lower() in _PROTECTED_FILE_NAMES:
        return True
    return False


def _resolve_within_roots(raw_path: str, base_dir: Path, allowed_roots: list[Path]) -> Path:
    if not raw_path or not isinstance(raw_path, str):
        raise ValueError("Path must be a non-empty string")
    candidate = Path(raw_path).expanduser()
    if not candidate.is_absolute():
        candidate = base_dir / candidate
    resolved = candidate.resolve()
    roots = [r.resolve() for r in allowed_roots if r is not None]
    if not any(resolved == root or resolved.is_relative_to(root) for root in roots):
        raise PermissionError(f"Access denied outside workspace roots: {raw_path}")
    if _is_protected_workbench_path(resolved):
        raise PermissionError(f"Access denied to protected workbench path: {raw_path}")
    return resolved


class AcpWorkspaceFs:
    """Read-only workspace-jailed file reader for ACP `fs/read_text_file`."""

    def __init__(self, allowed_roots: list[Path], max_bytes: int = MAX_FS_READ_BYTES) -> None:
        self.allowed_roots = [Path(r).resolve() for r in allowed_roots if r is not None]
        self.base_dir = self.allowed_roots[0] if self.allowed_roots else Path.cwd().resolve()
        self.max_bytes = max_bytes

    def read_text_file(
        self,
        path_str: str,
        *,
        line: int | None = None,
        limit: int | None = None,
    ) -> dict[str, str]:
        resolved = _resolve_within_roots(path_str, self.base_dir, self.allowed_roots)
        if not resolved.is_file():
            raise FileNotFoundError(f"File not found: {path_str}")
        with resolved.open("rb") as fh:
            raw = fh.read(self.max_bytes)
        text = raw.decode("utf-8", errors="replace")
        if line is not None or limit is not None:
            lines = text.splitlines(keepends=True)
            start = max(0, (int(line) - 1) if line is not None else 0)
            if limit is not None:
                count = max(0, int(limit))
                text = "".join(lines[start : start + count])
            else:
                text = "".join(lines[start:])
        return {"content": text}


class _ManagedTerminal:
    def __init__(self, terminal_id: str, byte_limit: int) -> None:
        self.terminal_id = terminal_id
        self.byte_limit = max(1024, min(int(byte_limit), DEFAULT_OUTPUT_BYTE_LIMIT))
        self.proc: asyncio.subprocess.Process | None = None
        self.output_buf = bytearray()
        self.truncated = False
        self.exit_code: int | None = None
        self.done_event = asyncio.Event()
        self._tasks: list[asyncio.Task] = []

    def append_bytes(self, chunk: bytes) -> None:
        if not chunk:
            return
        self.output_buf.extend(chunk)
        if len(self.output_buf) > self.byte_limit:
            overflow = len(self.output_buf) - self.byte_limit
            del self.output_buf[:overflow]
            self.truncated = True

    def output_text(self) -> str:
        return bytes(self.output_buf).decode("utf-8", errors="replace")

    def exit_status_payload(self) -> dict[str, Any] | None:
        if not self.done_event.is_set():
            return None
        return {"exitCode": self.exit_code, "signal": None}


def _resolve_terminal_argv(command: str, args: list[str] | None) -> list[str]:
    cmd = str(command or "").strip()
    if not cmd:
        raise ValueError("terminal/create requires command")
    clean_args = [str(a) for a in (args or [])]
    found = shutil.which(cmd)
    if not found:
        cand = Path(cmd)
        if cand.is_file():
            found = str(cand.resolve())
    if not found:
        raise PermissionError(f"Executable not found directly (shell fallback disabled): {cmd}")
    return [found, *clean_args]


async def _terminate_terminal_proc(proc: asyncio.subprocess.Process | None) -> None:
    if proc is None or proc.returncode is not None:
        return
    pid = proc.pid
    try:
        proc.terminate()
    except ProcessLookupError:
        return
    try:
        await asyncio.wait_for(proc.wait(), timeout=1.2)
        return
    except asyncio.TimeoutError:
        pass
    if os.name == "nt" and pid:
        try:
            subprocess.run(
                ["taskkill", "/pid", str(pid), "/T", "/F"],
                capture_output=True,
                check=False,
                timeout=3,
            )
        except Exception:
            pass
    try:
        proc.kill()
    except ProcessLookupError:
        pass
    try:
        await asyncio.wait_for(proc.wait(), timeout=1.0)
    except Exception:
        pass


class AcpTerminalManager:
    """Headless ACP `terminal/*` capability manager scoped to workspace roots."""

    def __init__(
        self,
        workspace_root: Path,
        allowed_roots: list[Path],
        child_env: dict[str, str] | None = None,
        default_output_limit: int = DEFAULT_OUTPUT_BYTE_LIMIT,
    ) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.allowed_roots = [Path(r).resolve() for r in allowed_roots if r is not None] or [self.workspace_root]
        self.child_env = dict(child_env if child_env is not None else os.environ)
        self.default_output_limit = default_output_limit
        self._terminals: dict[str, _ManagedTerminal] = {}

    async def create(self, params: dict[str, Any]) -> dict[str, str]:
        command = str(params.get("command") or "").strip()
        if not command:
            raise ValueError("terminal/create requires command")
        args = params.get("args") if isinstance(params.get("args"), list) else []
        raw_cwd = params.get("cwd")
        if raw_cwd:
            cwd_path = _resolve_within_roots(str(raw_cwd), self.workspace_root, self.allowed_roots)
            if not cwd_path.is_dir():
                raise ValueError(f"Terminal cwd is not a directory: {raw_cwd}")
        else:
            cwd_path = self.workspace_root

        env = dict(self.child_env)
        for item in params.get("env") or []:
            if isinstance(item, dict) and item.get("name"):
                env[str(item["name"])] = str(item.get("value") or "")

        byte_limit = int(params.get("outputByteLimit") or self.default_output_limit)
        argv = _resolve_terminal_argv(command, args)
        tid = f"term-{uuid.uuid4().hex[:10]}"
        term = _ManagedTerminal(tid, byte_limit)

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(cwd_path),
            env=env,
            creationflags=creationflags,
        )
        term.proc = proc
        self._terminals[tid] = term

        async def _pump(stream: asyncio.StreamReader | None) -> None:
            if stream is None:
                return
            while True:
                chunk = await stream.read(4096)
                if not chunk:
                    break
                term.append_bytes(chunk)

        async def _waiter() -> None:
            try:
                await asyncio.gather(_pump(proc.stdout), _pump(proc.stderr))
                rc = await proc.wait()
                term.exit_code = rc
            except Exception:
                term.exit_code = proc.returncode
            finally:
                term.done_event.set()

        term._tasks.append(asyncio.create_task(_waiter()))
        return {"terminalId": tid}

    def output(self, terminal_id: str) -> dict[str, Any]:
        term = self._terminals.get(str(terminal_id or ""))
        if not term:
            raise KeyError(f"Unknown terminalId: {terminal_id}")
        payload: dict[str, Any] = {
            "output": term.output_text(),
            "truncated": term.truncated,
        }
        status = term.exit_status_payload()
        if status is not None:
            payload["exitStatus"] = status
        return payload

    async def wait_for_exit(self, terminal_id: str, timeout: float = 60.0) -> dict[str, Any]:
        term = self._terminals.get(str(terminal_id or ""))
        if not term:
            raise KeyError(f"Unknown terminalId: {terminal_id}")
        await asyncio.wait_for(term.done_event.wait(), timeout=timeout)
        return {"exitCode": term.exit_code, "signal": None}

    async def kill(self, terminal_id: str) -> dict[str, Any]:
        term = self._terminals.get(str(terminal_id or ""))
        if not term:
            raise KeyError(f"Unknown terminalId: {terminal_id}")
        await _terminate_terminal_proc(term.proc)
        try:
            await asyncio.wait_for(term.done_event.wait(), timeout=1.5)
        except asyncio.TimeoutError:
            term.done_event.set()
        return {}

    async def release(self, terminal_id: str) -> dict[str, Any]:
        tid = str(terminal_id or "")
        term = self._terminals.pop(tid, None)
        if not term:
            return {}
        await _terminate_terminal_proc(term.proc)
        for task in term._tasks:
            if not task.done():
                task.cancel()
                try:
                    await task
                except BaseException:
                    pass
        return {}

    async def close_all(self) -> None:
        for tid in list(self._terminals.keys()):
            await self.release(tid)
