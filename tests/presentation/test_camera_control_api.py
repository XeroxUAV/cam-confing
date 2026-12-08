"""Camera API, Pi-agent, viewer demand and persistent live-quality integration."""

import asyncio
import time
from http import HTTPStatus
from pathlib import Path
from typing import cast

import pytest
from fastapi import WebSocket
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from real_time_cam.application.camera_hub import CameraControlHub
from real_time_cam.application.config_service import ConfigService
from real_time_cam.domain.constants import DEFAULT_MEDIAMTX_RTSP_PORT
from real_time_cam.domain.entities import RtspTransport
from real_time_cam.infrastructure.persistence.toml_config_repository import (
    TomlConfigRepository,
)
from real_time_cam.presentation.backend.app_factory import create_backend_app
from real_time_cam.presentation.backend.camera_router import (
    _bridge_pi_agent_socket,
    _stream_camera_to_viewer,
)

QUALITY = {
    "resolution": "1920x1200",
    "fps_hz": 25,
    "bitrate_kbps": 4000,
    "encoder_kind": "software_x264",
    "rtsp_transport": "tcp",
}


def _make_client(tmp_path: Path) -> TestClient:
    service = ConfigService(TomlConfigRepository(tmp_path / "backend.toml"))
    hub = CameraControlHub(initial_config=service.get_stream_config(), idle_grace_s=0)
    return TestClient(
        create_backend_app(service, camera_hub=hub, enable_lan_discovery=False)
    )


def test_viewer_wakes_agent_live_change_persists_and_disconnect_stops(
    tmp_path: Path,
) -> None:
    with (
        _make_client(tmp_path) as client,
        client.websocket_connect("/ws/pi-agent") as agent,
    ):
        assert agent.receive_json()["should_stream"] is False
        with client.websocket_connect("/ws/camera") as viewer:
            assert viewer.receive_json()["should_stream"] is True
            assert agent.receive_json()["should_stream"] is True
            response = client.put("/api/camera/config", json=QUALITY)
            assert response.status_code == HTTPStatus.OK
            assert response.json()["config"] == QUALITY
            cmd = agent.receive_json()
            assert cmd["config"] == QUALITY
            assert cmd["mediamtx_rtsp_port"] == DEFAULT_MEDIAMTX_RTSP_PORT
            assert cmd["mediamtx_stream_path"] == "cam"
            agent.send_json(
                {
                    "stream_state": "streaming",
                    "config": cmd["config"],
                    "device_path": "/dev/video2",
                    "camera_name": "Arducam",
                    "usb_speed_mbps": 5000,
                    "cpu_percent": 24.0,
                    "cpu_temp_celsius": 49.0,
                    "echo_gcs_mono_ms": cmd["gcs_mono_ms"],
                }
            )
            received = [viewer.receive_json(), viewer.receive_json()]
            live = next(s for s in received if s["stream_state"] == "streaming")
            assert live["active_config"] == QUALITY
            assert live["pi_rtt_ms"] is not None
            assert client.get("/api/v1/config/stream").json() == QUALITY
            repo = TomlConfigRepository(tmp_path / "backend.toml")
            assert (
                repo.load_or_create_default().stream.rtsp_transport == RtspTransport.TCP
            )
        assert agent.receive_json()["should_stream"] is False


def test_direct_consumers_can_force_demand_without_web_page(tmp_path: Path) -> None:
    with (
        _make_client(tmp_path) as client,
        client.websocket_connect("/ws/pi-agent") as agent,
    ):
        assert agent.receive_json()["should_stream"] is False
        response = client.post(
            "/api/camera/demand", json={"want_stream": True, "force": True}
        )
        assert response.json()["viewer_count"] == 0
        assert response.json()["forced_stream"] is True
        assert agent.receive_json()["should_stream"] is True
        response = client.post("/api/camera/demand", json={"want_stream": False})
        assert response.json()["forced_stream"] is False
        assert agent.receive_json()["should_stream"] is False
        assert (
            client.post(
                "/api/camera/demand", json={"want_stream": True, "forse": True}
            ).status_code
            == HTTPStatus.UNPROCESSABLE_ENTITY
        )


def test_viewer_disconnect_detected_without_any_pi_agent(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        with client.websocket_connect("/ws/camera") as viewer:
            assert viewer.receive_json()["viewer_count"] == 1
        # Explicit receive-side disconnect monitoring works even with no status updates.
        deadline = time.monotonic() + 2
        while (
            client.get("/api/camera/status").json()["viewer_count"]
            and time.monotonic() < deadline
        ):
            time.sleep(0.01)
        assert client.get("/api/camera/status").json()["viewer_count"] == 0


def test_quality_validation_is_identical_on_both_apis_and_origin_protected(
    tmp_path: Path,
) -> None:
    with _make_client(tmp_path) as client:
        for endpoint in ("/api/camera/config", "/api/v1/config/stream"):
            bad = {**QUALITY, "encoder_kind": "hardware_v4l2"}
            assert (
                client.put(endpoint, json=bad).status_code
                == HTTPStatus.UNPROCESSABLE_ENTITY
            )
            assert (
                client.put(endpoint, json={**QUALITY, "fps_hz": 61}).status_code
                == HTTPStatus.UNPROCESSABLE_ENTITY
            )
            assert (
                client.put(endpoint, json={**QUALITY, "typo": 1}).status_code
                == HTTPStatus.UNPROCESSABLE_ENTITY
            )
            assert (
                client.put(
                    endpoint, json=QUALITY, headers={"origin": "https://evil.example"}
                ).status_code
                == HTTPStatus.FORBIDDEN
            )
        assert (
            client.post(
                "/api/camera/demand",
                json={"want_stream": True},
                headers={"origin": "https://evil.example"},
            ).status_code
            == HTTPStatus.FORBIDDEN
        )
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect(
                "/ws/camera", headers={"origin": "https://evil.example"}
            ),
        ):
            pass
        assert (
            client.put(
                "/api/v1/config/stream",
                json=QUALITY,
                headers={"origin": "http://testserver"},
            ).status_code
            == HTTPStatus.OK
        )
        assert client.get("/api/camera/status").json()["config"] == QUALITY
        assert client.post("/api/v1/config/stream/reset").status_code == HTTPStatus.OK
        assert (
            client.get("/api/camera/status").json()["config"]["rtsp_transport"] == "udp"
        )


def test_second_agent_is_rejected_and_original_keeps_control(tmp_path: Path) -> None:
    with (
        _make_client(tmp_path) as client,
        client.websocket_connect("/ws/pi-agent") as agent,
    ):
        assert agent.receive_json()["should_stream"] is False
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect("/ws/pi-agent") as second,
        ):
            second.receive_json()
        client.post("/api/camera/demand", json={"want_stream": True, "force": True})
        assert agent.receive_json()["should_stream"] is True


class _SlowClosingSocket:
    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.cancelling = asyncio.Event()
        self.release = asyncio.Event()

    async def send_text(self, _text: str) -> None:
        self.started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancelling.set()
            await self.release.wait()

    async def receive(self) -> dict[str, str]:
        await asyncio.Event().wait()
        return {"type": "websocket.disconnect"}

    async def receive_text(self) -> str:
        await asyncio.Event().wait()
        return ""


def test_cancellation_always_releases_viewer_and_single_agent_slot(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        hub = CameraControlHub(idle_grace_s=0)
        service = ConfigService(TomlConfigRepository(tmp_path / "cancel.toml"))
        viewer_socket = _SlowClosingSocket()
        agent_socket = _SlowClosingSocket()
        tasks = [
            asyncio.create_task(
                _stream_camera_to_viewer(cast(WebSocket, viewer_socket), hub)
            ),
            asyncio.create_task(
                _bridge_pi_agent_socket(cast(WebSocket, agent_socket), hub, service)
            ),
        ]
        try:
            await asyncio.wait_for(
                asyncio.gather(
                    viewer_socket.started.wait(), agent_socket.started.wait()
                ),
                timeout=2,
            )
            assert hub.get_snapshot().viewer_count == 1
            assert hub.agent_online
            # First cancellation enters cleanup; child senders deliberately block.
            for task in tasks:
                task.cancel()
            await asyncio.wait_for(
                asyncio.gather(
                    viewer_socket.cancelling.wait(), agent_socket.cancelling.wait()
                ),
                timeout=2,
            )
            # A second cancellation while cleanup is pending must not leak slots.
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            assert hub.get_snapshot().viewer_count == 0
            assert not hub.agent_online
        finally:
            viewer_socket.release.set()
            agent_socket.release.set()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    asyncio.run(scenario())
