"""FastAPI HTTP and WebSocket routes for on-demand Pi camera supervision."""

import asyncio
import contextlib
import time
from typing import Final

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect, status
from pydantic import ValidationError

from real_time_cam.application.camera_hub import AgentDesiredState, CameraControlHub
from real_time_cam.application.config_service import ConfigService
from real_time_cam.domain.errors import DomainError
from real_time_cam.presentation.backend.camera_dto import (
    CameraConfigDto,
    CameraDemandRequestDto,
    CameraStatusDto,
    PiAgentReportWireDto,
    build_agent_command_wire_dto,
    build_camera_status_dto,
    parse_agent_report_wire_dto,
)
from real_time_cam.presentation.backend.origin import (
    enforce_http_origin,
    is_origin_allowed,
)
from real_time_cam.presentation.backend.routes import _apply_or_raise_http_error

AGENT_PING_INTERVAL_S: Final[float] = 2.0
MS_PER_SECOND: Final[float] = 1000.0
MAX_SANE_RTT_MS: Final[float] = 5000.0


async def _send_viewer_snapshots(websocket: WebSocket, queue: asyncio.Queue) -> None:
    while True:
        snapshot = await queue.get()
        await websocket.send_text(build_camera_status_dto(snapshot).model_dump_json())


async def _wait_for_viewer_disconnect(websocket: WebSocket) -> None:
    # Receive explicitly: waiting only for outbound messages leaves a closed tab
    # registered forever when no agent is online to generate status updates.
    while True:
        message = await websocket.receive()
        if message["type"] == "websocket.disconnect":
            return


async def _stream_camera_to_viewer(websocket: WebSocket, hub: CameraControlHub) -> None:
    queue = hub.subscribe_viewer()
    tasks = (
        asyncio.create_task(_send_viewer_snapshots(websocket, queue)),
        asyncio.create_task(_wait_for_viewer_disconnect(websocket)),
    )
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        # Disconnect or server shutdown can cancel this coroutine while waiting
        # for the child tasks. Release demand before any cancellable await.
        hub.unsubscribe_viewer(queue)
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.gather(*tasks, return_exceptions=True)


async def _pump_commands_to_agent(
    websocket: WebSocket,
    cmd_queue: asyncio.Queue[AgentDesiredState],
    hub: CameraControlHub,
    config_service: ConfigService,
) -> None:
    while True:
        try:
            cmd = await asyncio.wait_for(cmd_queue.get(), timeout=AGENT_PING_INTERVAL_S)
        except TimeoutError:
            snap = hub.get_snapshot()
            cmd = AgentDesiredState(
                should_stream=snap.should_stream, config=snap.desired_config
            )
        now_ms = time.monotonic() * MS_PER_SECOND
        wire_dto = build_agent_command_wire_dto(
            cmd,
            gcs_mono_ms=now_ms,
            mediamtx=config_service.get_runtime_config().mediamtx,
        )
        await websocket.send_text(wire_dto.model_dump_json())


def _compute_rtt_ms(
    echo_mono_ms: float | None, prev_rtt_ms: float | None
) -> float | None:
    if echo_mono_ms is None:
        return prev_rtt_ms
    sample_ms = time.monotonic() * MS_PER_SECOND - echo_mono_ms
    if not (0.0 <= sample_ms <= MAX_SANE_RTT_MS):
        return prev_rtt_ms
    return round(sample_ms, 1)


async def _receive_reports_from_agent(
    websocket: WebSocket, hub: CameraControlHub
) -> None:
    last_rtt_ms: float | None = None
    while True:
        try:
            raw_text = await websocket.receive_text()
        except WebSocketDisconnect:
            return
        with contextlib.suppress(ValidationError, DomainError):
            wire_dto = PiAgentReportWireDto.model_validate_json(raw_text)
            last_rtt_ms = _compute_rtt_ms(wire_dto.echo_gcs_mono_ms, last_rtt_ms)
            hub.ingest_agent_report(
                parse_agent_report_wire_dto(wire_dto, pi_rtt_ms=last_rtt_ms)
            )


async def _bridge_pi_agent_socket(
    websocket: WebSocket, hub: CameraControlHub, config_service: ConfigService
) -> None:
    try:
        cmd_queue = hub.attach_agent()
    except RuntimeError:
        await websocket.close(
            code=status.WS_1008_POLICY_VIOLATION, reason="Agent already connected"
        )
        return
    tasks = (
        asyncio.create_task(
            _pump_commands_to_agent(websocket, cmd_queue, hub, config_service)
        ),
        asyncio.create_task(_receive_reports_from_agent(websocket, hub)),
    )
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        # A cancelled connection must never leave the single agent slot occupied.
        hub.detach_agent(cmd_queue)
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.gather(*tasks, return_exceptions=True)


def build_camera_http_router(
    hub: CameraControlHub, config_service: ConfigService
) -> APIRouter:
    """Build HTTP endpoints for camera status, live quality tuning, and demand."""
    router = APIRouter(tags=["camera"])

    @router.get("/api/camera/status")
    async def get_camera_status() -> CameraStatusDto:
        return build_camera_status_dto(hub.get_snapshot())

    @router.put("/api/camera/config")
    async def put_camera_config(
        body: CameraConfigDto, request: Request
    ) -> CameraStatusDto:
        enforce_http_origin(request)
        # Both the old /api/v1 endpoint and the live endpoint persist and update
        # the same hub. A failed write never changes the running configuration.
        _apply_or_raise_http_error(config_service=config_service, payload=body)
        return build_camera_status_dto(
            hub.update_config(config_service.get_stream_config())
        )

    @router.post("/api/camera/demand")
    async def post_camera_demand(
        body: CameraDemandRequestDto, request: Request
    ) -> CameraStatusDto:
        enforce_http_origin(request)
        snapshot = hub.set_operator_demand(
            want_stream=body.want_stream, force=body.force
        )
        return build_camera_status_dto(snapshot)

    return router


def build_camera_ws_router(
    hub: CameraControlHub, config_service: ConfigService
) -> APIRouter:
    """Build WebSocket endpoints for browser viewers and the Pi camera agent."""
    router = APIRouter(tags=["camera"])

    @router.websocket("/ws/camera")
    async def stream_camera_status(websocket: WebSocket) -> None:
        if not is_origin_allowed(
            websocket.headers.get("origin"), websocket.headers.get("host")
        ):
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return
        await websocket.accept()
        await _stream_camera_to_viewer(websocket, hub)

    @router.websocket("/ws/pi-agent")
    async def connect_pi_agent(websocket: WebSocket) -> None:
        if not is_origin_allowed(
            websocket.headers.get("origin"), websocket.headers.get("host")
        ):
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return
        await websocket.accept()
        await _bridge_pi_agent_socket(websocket, hub, config_service)

    return router
