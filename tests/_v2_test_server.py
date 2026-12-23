"""Reusable loopback Uvicorn test server wrapping hardened workbench_v2.app."""
from __future__ import annotations

import asyncio
from pathlib import Path
import secrets
import socket
import threading
import time

import uvicorn

from core.workbench_client import SERVICE_FILE
from workbench_v2.app import create_app, write_v2_service_file


class TestWorkbenchV2Server:
    """In-process loopback HTTP/WS server running workbench_v2.app in a daemon thread."""

    __test__ = False

    def __init__(
        self,
        engine,
        *,
        port: int = 0,
        dist: Path | str | None = None,
        model_import: bool = True,
        output_root: Path | str | None = None,
        desktop_mode: bool = False,
        demo_mode: bool = False,
        allow_shell: bool = False,
        allow_dev_origin: bool = False,
        token: str | None = None,
        bootstrap_token: str | None = None,
        service_file: Path | str | None = None,
        registry_path: Path | str | None = None,
        model_cache_path: Path | str | None = None,
        chat_history_path: Path | str | None = None,
    ) -> None:
        self.engine = engine
        self.token = token or secrets.token_urlsafe(32)
        self.bootstrap_token = None if desktop_mode else (bootstrap_token or secrets.token_urlsafe(32))

        self._sock: socket.socket | None = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", port))
        self.server_port: int = self._sock.getsockname()[1]
        self._sock.setblocking(False)
        self.url: str = f"http://127.0.0.1:{self.server_port}"

        try:
            self.app = create_app(
                engine,
                dist=dist,
                model_import=model_import,
                desktop_mode=desktop_mode,
                demo_mode=demo_mode,
                output_root=output_root,
                token=self.token,
                service_url_provider=lambda: self.url,
                service_file=service_file,
                registry_path=registry_path,
                model_cache_path=model_cache_path,
                chat_history_path=chat_history_path,
                allow_shell=allow_shell,
                allow_dev_origin=allow_dev_origin,
                bootstrap_token=self.bootstrap_token,
                bound_port=self.server_port,
            )
        except Exception:
            self._close_socket()
            raise

        self.ui = self.app.state.optiforge_ui
        config = uvicorn.Config(
            self.app,
            host="127.0.0.1",
            port=self.server_port,
            log_level="error",
            access_log=False,
        )
        self._server = uvicorn.Server(config)
        self._server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        self._thread: threading.Thread | None = None
        self._error: BaseException | None = None

    def _close_socket(self) -> None:
        sock = self._sock
        self._sock = None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    async def _serve(self) -> None:
        assert self._sock is not None
        try:
            await self._server.serve(sockets=[self._sock])
        except BaseException as exc:
            self._error = exc
            raise
        finally:
            self._close_socket()

    def serve_forever(self, poll_interval: float | None = None) -> None:
        del poll_interval  # Kept for drop-in signature compatibility with ThreadingHTTPServer.
        asyncio.run(self._serve())

    def start(self, timeout: float = 5.0) -> "TestWorkbenchV2Server":
        if self._thread is None:
            self._thread = threading.Thread(
                target=self.serve_forever,
                name=f"optiforge-v2-test-{self.server_port}",
                daemon=True,
            )
            self._thread.start()
        deadline = time.monotonic() + timeout
        while not self._server.started and time.monotonic() < deadline:
            if self._error is not None:
                raise self._error
            if not self._thread.is_alive():
                raise RuntimeError("TestWorkbenchV2Server exited before starting")
            time.sleep(0.005)
        if not self._server.started:
            raise TimeoutError(f"TestWorkbenchV2Server did not start within {timeout}s")
        return self

    def shutdown(self, timeout: float = 5.0) -> None:
        self.engine.state.close()
        self._server.should_exit = True
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)

    def server_close(self) -> None:
        self.shutdown()
        self._close_socket()

    def __enter__(self) -> "TestWorkbenchV2Server":
        return self.start()

    def __exit__(self, *_exc) -> None:
        self.server_close()


def write_test_service_file(server: TestWorkbenchV2Server, path: Path | str = SERVICE_FILE) -> None:
    instance_id = server.engine.state.context()["service_instance_id"]
    write_v2_service_file(server.url, server.token, instance_id, path)
