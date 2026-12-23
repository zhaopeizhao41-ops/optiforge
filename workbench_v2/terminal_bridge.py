"""Embedded interactive CLI workspace shell bridged over WebSocket."""
from __future__ import annotations

import asyncio
from collections import deque
from copy import deepcopy
import json
import os
from pathlib import Path
from typing import Any, Callable

from core.workbench_client import SERVICE_FILE
from workbench_v2.agent_bridge import _terminate_proc
from workbench_v2.harness_discovery import scrub_child_env

MAX_SCROLLBACK_CHUNKS = 200


class TerminalManager:
    """Manages one workspace CLI shell process with pre-injected OptiForge MCP env vars."""

    def __init__(
        self,
        workspace_root: Path,
        *,
        service_url_provider: Callable[[], str] | None = None,
        service_file: Path | str = SERVICE_FILE,
        ensure_credentials: Callable[[], None] | None = None,
    ) -> None:
        self.workspace_root = Path(workspace_root)
        self.service_url_provider = service_url_provider
        self.service_file = str(service_file)
        self.ensure_credentials = ensure_credentials
        self.proc: asyncio.subprocess.Process | None = None
        self._clients: set[Any] = set()
        self._lock = asyncio.Lock()
        self._scrollback: deque[dict[str, str]] = deque(maxlen=MAX_SCROLLBACK_CHUNKS)
        self._tasks: list[asyncio.Task] = []
        self._closing = False

    def _build_env(self) -> dict[str, str]:
        env = scrub_child_env(os.environ)
        env["OPTIFORGE_SERVICE_FILE"] = self.service_file
        svc_url = self.service_url_provider() if self.service_url_provider else None
        if svc_url:
            env["OPTIFORGE_SERVICE_URL"] = svc_url
        env["PYTHONIOENCODING"] = "utf-8"
        return env

    async def _broadcast(self, payload: dict[str, Any]) -> None:
        text = json.dumps(payload, ensure_ascii=False)
        async with self._lock:
            targets = list(self._clients)
        if not targets:
            return
        dead = []
        for ws in targets:
            try:
                await ws.send_text(text)
            except Exception:
                dead.append(ws)
        if dead:
            async with self._lock:
                for ws in dead:
                    self._clients.discard(ws)

    async def _pump_stream(self, stream: asyncio.StreamReader | None, label: str) -> None:
        if stream is None:
            return
        try:
            while not self._closing:
                chunk = await stream.read(4096)
                if not chunk:
                    break
                text = chunk.decode("utf-8", errors="replace")
                entry = {"stream": label, "data": text}
                self._scrollback.append(entry)
                await self._broadcast({"type": "output", **entry})
        except asyncio.CancelledError:
            raise
        except Exception:
            pass

    async def ensure_started(self) -> None:
        if self.ensure_credentials is not None:
            await asyncio.to_thread(self.ensure_credentials)
        if self.proc is not None and self.proc.returncode is None:
            return
        self._closing = False
        env = self._build_env()
        if os.name == "nt":
            cmd = ["powershell.exe", "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", "-"]
        else:
            cmd = ["/bin/sh"]
        self.proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(self.workspace_root),
            env=env,
        )
        self._tasks = [
            asyncio.create_task(self._pump_stream(self.proc.stdout, "stdout")),
            asyncio.create_task(self._pump_stream(self.proc.stderr, "stderr")),
        ]
        if os.name == "nt" and self.proc.stdin is not None:
            init_cmd = (
                "$OutputEncoding = [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)\r\n"
            )
            self.proc.stdin.write(init_cmd.encode("utf-8"))
            await self.proc.stdin.drain()

    async def connect(self, websocket) -> None:
        await self.ensure_started()
        async with self._lock:
            self._clients.add(websocket)
        svc_url = self.service_url_provider() if self.service_url_provider else None
        await websocket.send_text(json.dumps({
            "type": "ready",
            "cwd": str(self.workspace_root),
            "scrollback": deepcopy(list(self._scrollback)),
            "env_injected": [
                "OPTIFORGE_SERVICE_FILE",
                *(["OPTIFORGE_SERVICE_URL"] if svc_url else []),
            ],
        }, ensure_ascii=False))

    async def disconnect(self, websocket) -> None:
        async with self._lock:
            self._clients.discard(websocket)

    async def write_input(self, data: str) -> None:
        await self.ensure_started()
        if self.proc is None or self.proc.stdin is None:
            return
        payload = data.encode("utf-8")
        self.proc.stdin.write(payload)
        await self.proc.stdin.drain()

    def clear_scrollback(self) -> None:
        self._scrollback.clear()

    async def restart(self) -> None:
        await self.close(keep_clients=True)
        self._scrollback.clear()
        await self.ensure_started()
        await self._broadcast({"type": "restarted", "cwd": str(self.workspace_root)})

    async def close(self, *, keep_clients: bool = False) -> None:
        self._closing = True
        proc = self.proc
        self.proc = None
        await _terminate_proc(proc)
        for task in self._tasks:
            if not task.done():
                task.cancel()
                try:
                    await task
                except BaseException:
                    pass
        self._tasks.clear()
        if not keep_clients:
            async with self._lock:
                clients = list(self._clients)
                self._clients.clear()
            for ws in clients:
                try:
                    await ws.close()
                except Exception:
                    pass
