"""REST API route handlers delegating configuration use-cases to ``ConfigService``."""

from typing import Final

from fastapi import APIRouter, HTTPException, Request, status

from real_time_cam.application.camera_hub import CameraControlHub
from real_time_cam.application.config_service import ConfigService
from real_time_cam.domain.errors import ConfigPersistenceError, InvalidStreamConfigError
from real_time_cam.presentation.backend.origin import enforce_http_origin
from real_time_cam.presentation.backend.schemas import (
    ClientBootstrapDto,
    HealthResponseDto,
    StreamConfigDto,
)

API_V1_PREFIX: Final[str] = "/api/v1"


def build_api_router(
    config_service: ConfigService,
    camera_hub: CameraControlHub | None = None,
) -> APIRouter:
    """Create ``/api/v1`` router wired to ``config_service`` via closure DI.

    When ``camera_hub`` is provided, stream-config writes are applied
    **live** to the Pi agent (restarting GStreamer with the new quality)
    in addition to being persisted to TOML.
    """
    router = APIRouter(prefix=API_V1_PREFIX, tags=["configuration"])

    @router.get("/health")
    async def get_health() -> HealthResponseDto:
        """Return lightweight liveness status."""
        return HealthResponseDto()

    @router.get("/config")
    async def get_bootstrap_config(request: Request) -> ClientBootstrapDto:
        """Return MediaMTX playback settings, active stream config, and bounds."""
        scheme = request.url.scheme or "http"
        host_header = request.headers.get("host", "")
        return ClientBootstrapDto.from_domain(
            config_service.get_runtime_config(),
            request_host=host_header,
            scheme=scheme,
        )

    @router.get("/config/stream")
    async def get_stream_config() -> StreamConfigDto:
        """Return currently persisted camera stream encoding settings."""
        return StreamConfigDto.from_domain(config_service.get_stream_config())

    @router.put("/config/stream")
    async def put_stream_config(
        payload: StreamConfigDto, request: Request
    ) -> StreamConfigDto:
        """Validate, persist, and **live-apply** updated stream settings."""
        enforce_http_origin(request)
        _apply_or_raise_http_error(
            config_service=config_service,
            payload=payload,
        )
        _sync_camera_hub(camera_hub, config_service)
        return StreamConfigDto.from_domain(config_service.get_stream_config())

    @router.post("/config/stream/reset")
    async def reset_stream_config(request: Request) -> StreamConfigDto:
        """Restore stream encoding settings to default ``960x600 @ 30 Hz``."""
        enforce_http_origin(request)
        try:
            config_service.reset_stream_to_default()
        except ConfigPersistenceError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=str(exc),
            ) from exc
        _sync_camera_hub(camera_hub, config_service)
        return StreamConfigDto.from_domain(config_service.get_stream_config())

    return router


def _sync_camera_hub(hub: CameraControlHub | None, service: ConfigService) -> None:
    if hub is not None:
        hub.update_config(service.get_stream_config())


def _apply_or_raise_http_error(
    config_service: ConfigService,
    payload: StreamConfigDto,
) -> None:
    """Apply stream update and translate domain/persistence errors to HTTP codes."""
    try:
        config_service.apply_stream_config(payload.to_domain())
    except InvalidStreamConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except ConfigPersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
