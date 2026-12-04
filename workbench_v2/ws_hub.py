"""WebSocket event hub bridging synchronous WorkbenchState events to ASGI clients."""
from __future__ import annotations

import asyncio
from copy import deepcopy
import json
from typing import Any

from core.workbench_snapshot import json_safe
from core.workbench_state import PROTOCOL_VERSION


class WorkbenchEventHub:
    """Broadcasts WorkbenchState events and UI follow commands to WebSocket clients."""

    def __init__(self, state, ui_controller, capabilities_provider):
        self.state = state
        self.ui = ui_controller
        self.capabilities_provider = capabilities_provider
        self._clients: set[Any] = set()
        self._lock = asyncio.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task | None = None
        self._stop = False

    def start(self) -> None:
        self._stop = False
        self._loop = asyncio.get_running_loop()
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._pump(), name="optiforge-ws-pump")

    async def stop(self) -> None:
        self._stop = True
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        async with self._lock:
            clients = list(self._clients)
            self._clients.clear()
        for ws in clients:
            try:
                await ws.close()
            except Exception:
                pass

    async def connect(self, websocket) -> None:
        async with self._lock:
            self._clients.add(websocket)
        await self.push_hello(websocket)

    async def disconnect(self, websocket) -> None:
        async with self._lock:
            self._clients.discard(websocket)

    def _serialize(self, payload: dict[str, Any]) -> str:
        return json.dumps(json_safe({"protocol_version": PROTOCOL_VERSION, **payload}),
                          ensure_ascii=False, allow_nan=False)

    async def push_hello(self, websocket) -> None:
        state = self.state.read()
        payload = {
            "type": "hello",
            "service_instance_id": state["service_instance_id"],
            "capabilities": self.capabilities_provider(),
            "state": state,
            "ui": self.ui.status(),
        }
        await websocket.send_text(self._serialize(payload))

    async def broadcast(self, payload: dict[str, Any]) -> None:
        text = self._serialize(payload)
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

    def notify_ui_follow(self, page: str, focus: dict[str, Any] | None = None,
                         command_ids: list[str] | None = None) -> None:
        """Thread-safe hint from EngineWorker thread when Follow Agent triggers."""
        loop = self._loop
        if loop is None or loop.is_closed() or self._stop:
            return
        payload = {
            "type": "ui_follow",
            "page": page,
            "focus": deepcopy(focus) if focus else None,
            "command_ids": list(command_ids or []),
        }
        try:
            loop.call_soon_threadsafe(lambda: asyncio.create_task(self.broadcast(payload)))
        except RuntimeError:
            pass

    async def _pump(self) -> None:
        state_snap = self.state.read()
        instance_id = state_snap["service_instance_id"]
        cursor = state_snap["event_seq"]
        while not self._stop and not self.state.closed:
            try:
                batch = await asyncio.to_thread(self.state.wait_events, instance_id, cursor, 1000)
                if batch.get("closed"):
                    break
                events = batch.get("events") or []
                reset = bool(batch.get("reset_required"))
                cursor = batch.get("next_seq", cursor)
                instance_id = batch.get("service_instance_id", instance_id)
                if events or reset:
                    await self.broadcast({
                        "type": "events",
                        "service_instance_id": instance_id,
                        "events": events,
                        "next_seq": cursor,
                        "reset_required": reset,
                    })
            except asyncio.CancelledError:
                break
            except Exception:
                await asyncio.sleep(0.25)
