"""FastAPI application factory mounting REST routes and offline static web UI."""

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Final

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from real_time_cam.application.camera_hub import CameraControlHub
from real_time_cam.application.config_service import ConfigService
from real_time_cam.infrastructure.network.lan_discovery import (
    start_gcs_discovery_responder,
)
from real_time_cam.presentation.backend.camera_router import (
    build_camera_http_router,
    build_camera_ws_router,
)
from real_time_cam.presentation.backend.routes import build_api_router

DEFAULT_WEB_ASSETS_DIR: Final[Path] = Path(__file__).resolve().parents[1] / "web"


def create_backend_app(
    config_service: ConfigService,
    camera_hub: CameraControlHub | None = None,
    web_root: Path = DEFAULT_WEB_ASSETS_DIR,
    enable_lan_discovery: bool = True,
    advertised_http_port: int | None = None,
) -> FastAPI:
    """Build FastAPI app with offline-safe settings, REST API, and static web UI.

    Swagger/ReDoc HTML views are disabled because their default templates pull
    scripts from external CDNs, violating the offline drone LAN requirement.
    The machine-readable schema remains available locally at ``/api/openapi.json``.

    Args:
        config_service: Persisted stream-configuration use-case service.
        camera_hub: On-demand Pi-agent coordinator (live quality + demand).
            When ``None``, a hub seeded from the persisted config is created.
        web_root: Directory containing the static web UI.
        enable_lan_discovery: Start the UDP auto-discovery responder so the
            Pi ``xerox-cam-agent`` finds this laptop without SSH / manual IP.
    """
    if not web_root.is_dir():
        msg = f"Static web directory does not exist: '{web_root}'"
        raise FileNotFoundError(msg)

    hub = camera_hub or CameraControlHub(
        initial_config=config_service.get_stream_config()
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
        transport = None
        if enable_lan_discovery:
            runtime = config_service.get_runtime_config()
            transport = await start_gcs_discovery_responder(
                http_port=advertised_http_port or runtime.server.port,
                rtsp_port=runtime.mediamtx.rtsp_port,
            )
            if transport is None:
                logging.getLogger(__name__).warning(
                    "LAN discovery unavailable (UDP port 14551 busy); "
                    "set --gcs-host on the Pi agent explicitly."
                )
        try:
            yield
        finally:
            if transport is not None:
                transport.close()

    app = FastAPI(
        title="XeroxUAV Camera Configurator",
        version="0.2.0",
        docs_url=None,
        redoc_url=None,
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    app.include_router(build_api_router(config_service, camera_hub=hub))
    app.include_router(build_camera_http_router(hub, config_service))
    app.include_router(build_camera_ws_router(hub, config_service))
    app.mount("/", StaticFiles(directory=web_root, html=True), name="web-ui")
    return app
