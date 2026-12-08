"""Pi-agent and MediaMTX reader-hook behavior without Raspberry Pi hardware."""

import asyncio
from typing import cast
from unittest.mock import MagicMock

import pytest
from websockets.asyncio.client import ClientConnection

from real_time_cam.application.camera_hub import AgentDesiredState
from real_time_cam.application.pi_camera_supervisor import PiCameraSupervisor
from real_time_cam.domain.camera_control import CameraAgentReport, CameraStreamState
from real_time_cam.domain.entities import (
    MediaMtxSettings,
    RtspPublishEndpoint,
    StreamConfig,
)
from real_time_cam.infrastructure.network.lan_discovery import DiscoveredGcsEndpoint
from real_time_cam.presentation.backend import reader_cli
from real_time_cam.presentation.backend.camera_dto import build_agent_command_wire_dto
from real_time_cam.presentation.pi_agent import agent_cli

EXPECTED_FPS = 25
MIN_REPORTS = 2


class FakeSupervisor:
    def __init__(self) -> None:
        self.applied: list[tuple[bool, StreamConfig, RtspPublishEndpoint]] = []
        self.stops = 0

    def sample_report(self) -> CameraAgentReport:
        return CameraAgentReport(
            stream_state=CameraStreamState.STANDBY, active_config=StreamConfig()
        )

    async def apply_desired_state(
        self,
        *,
        should_stream: bool,
        config: StreamConfig,
        endpoint: RtspPublishEndpoint,
    ) -> None:
        self.applied.append((should_stream, config, endpoint))

    async def stop(self) -> None:
        self.stops += 1


class FakeSocket:
    def __init__(self, messages: list[str] | None = None) -> None:
        self.messages = messages or []
        self.sent: list[str] = []

    async def __aenter__(self) -> "FakeSocket":
        return self

    async def __aexit__(self, *_args: object) -> None:
        return None

    def __aiter__(self) -> "FakeSocket":
        return self

    async def __anext__(self) -> str:
        if not self.messages:
            raise StopAsyncIteration
        return self.messages.pop(0)

    async def send(self, message: str) -> None:
        self.sent.append(message)


def test_agent_discovery_explicit_auto_and_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parser = agent_cli.build_agent_arg_parser()
    explicit = parser.parse_args(
        ["--gcs-host", "relay.local", "--gcs-port", "8088", "--rtsp-port", "9554"]
    )
    assert agent_cli.resolve_gcs_target(explicit) == DiscoveredGcsEndpoint(
        "relay.local", 8088, 9554
    )
    auto = parser.parse_args([])
    found = DiscoveredGcsEndpoint("found.local", 8081, 8555)
    monkeypatch.setattr(agent_cli, "probe_gcs_via_udp_broadcast", lambda **_kw: found)
    assert agent_cli.resolve_gcs_target(auto) == found
    monkeypatch.setattr(agent_cli, "probe_gcs_via_udp_broadcast", lambda **_kw: None)
    monkeypatch.setattr(
        agent_cli, "read_host_from_mavlink_router_conf", lambda: "fallback.local"
    )
    assert agent_cli.resolve_gcs_target(auto) == DiscoveredGcsEndpoint(
        "fallback.local", 8080, 8554
    )
    monkeypatch.setattr(agent_cli, "read_host_from_mavlink_router_conf", lambda: None)
    assert agent_cli.resolve_gcs_target(auto) is None
    assert agent_cli.create_default_supervisor("auto").sample_report() is not None


def test_agent_follows_server_media_coordinates_unless_cli_overridden() -> None:
    settings = MediaMtxSettings(
        public_host="media.local", rtsp_port=9554, stream_path="drone"
    )
    command = build_agent_command_wire_dto(
        AgentDesiredState(True, StreamConfig(fps_hz=25)), 123.0, settings
    ).model_dump_json()
    args = agent_cli.build_agent_arg_parser().parse_args([])
    socket = FakeSocket([command])
    supervisor = FakeSupervisor()

    async def scenario() -> None:
        await agent_cli._command_listener(
            cast(ClientConnection, socket),
            cast(PiCameraSupervisor, supervisor),
            RtspPublishEndpoint("fallback.local"),
            args,
        )

    asyncio.run(scenario())
    assert supervisor.applied[0][0] is True
    assert supervisor.applied[0][1].fps_hz == EXPECTED_FPS
    assert supervisor.applied[0][2].build_rtsp_url() == "rtsp://media.local:9554/drone"
    assert "echo_gcs_mono_ms" in socket.sent[0]

    override = agent_cli.build_agent_arg_parser().parse_args(
        [
            "--mediamtx-host",
            "other.local",
            "--rtsp-port",
            "9999",
            "--stream-path",
            "other",
        ]
    )
    socket2 = FakeSocket([command])
    supervisor2 = FakeSupervisor()

    async def scenario2() -> None:
        await agent_cli._command_listener(
            cast(ClientConnection, socket2),
            cast(PiCameraSupervisor, supervisor2),
            RtspPublishEndpoint("fallback.local"),
            override,
        )

    asyncio.run(scenario2())
    assert supervisor2.applied[0][2].build_rtsp_url() == "rtsp://other.local:9999/other"


def test_agent_session_sends_report_stops_and_logs_reconnect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    args = agent_cli.build_agent_arg_parser().parse_args(["--gcs-host", "relay.local"])
    target = DiscoveredGcsEndpoint("relay.local")
    fake = FakeSocket(
        [
            build_agent_command_wire_dto(
                AgentDesiredState(False, StreamConfig())
            ).model_dump_json()
        ]
    )
    supervisor = FakeSupervisor()
    monkeypatch.setattr(agent_cli, "connect", lambda _url: fake)

    async def scenario() -> None:
        await agent_cli._run_single_ws_session(
            target, args, cast(PiCameraSupervisor, supervisor), asyncio.Queue()
        )

    asyncio.run(scenario())
    assert fake.sent and "standby" in fake.sent[0]
    assert supervisor.stops == 1

    monkeypatch.setattr(agent_cli, "resolve_gcs_target", lambda _args: target)
    monkeypatch.setattr(
        agent_cli, "create_default_supervisor", lambda *_args, **_kw: supervisor
    )
    monkeypatch.setattr(agent_cli, "RECONNECT_INTERVAL_S", 0.01)

    async def fail_session(*_args: object) -> None:
        raise OSError("disconnected")

    monkeypatch.setattr(agent_cli, "_run_single_ws_session", fail_session)

    async def retry_scenario() -> None:
        task = asyncio.create_task(agent_cli.run_agent_forever(args))
        await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(retry_scenario())
    assert supervisor.stops >= MIN_REPORTS
    monkeypatch.setattr(
        agent_cli, "run_agent_forever", MagicMock(side_effect=KeyboardInterrupt)
    )
    assert agent_cli.main(["--gcs-host", "relay.local"]) == 0


def test_periodic_reporter_and_reader_hook(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeSocket()
    supervisor = FakeSupervisor()
    monkeypatch.setattr(agent_cli, "HEARTBEAT_REPORT_INTERVAL_S", 0.01)

    async def reporter_scenario() -> None:
        queue: asyncio.Queue[CameraAgentReport] = asyncio.Queue()
        queue.put_nowait(supervisor.sample_report())
        task = asyncio.create_task(
            agent_cli._periodic_reporter(
                cast(ClientConnection, fake),
                cast(PiCameraSupervisor, supervisor),
                queue,
            )
        )
        await asyncio.sleep(0.04)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(reporter_scenario())
    assert len(fake.sent) >= MIN_REPORTS

    calls = []

    def fake_connect(url: str) -> FakeSocket:
        calls.append(url)
        return FakeSocket(["status"])

    monkeypatch.setattr(reader_cli, "connect", fake_connect)
    monkeypatch.setattr(reader_cli, "RECONNECT_S", 0.01)

    async def reader_scenario() -> None:
        task = asyncio.create_task(
            reader_cli.hold_camera_demand("ws://relay.local/ws/camera")
        )
        await asyncio.sleep(0.03)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(reader_scenario())
    assert calls
    monkeypatch.setattr(
        reader_cli, "hold_camera_demand", MagicMock(side_effect=KeyboardInterrupt)
    )
    assert reader_cli.main([]) == 0
