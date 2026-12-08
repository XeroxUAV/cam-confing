"""Tests for on-demand CameraControlHub, PiCameraSupervisor, and Camera API/WS."""

import asyncio
from collections.abc import Sequence

from real_time_cam.application.pi_camera_supervisor import (
    PiCameraSupervisor,
    SupervisorDeps,
)
from real_time_cam.domain.camera_control import (
    CameraErrorCode,
    CameraStreamState,
    DiscoveredCameraDevice,
)
from real_time_cam.domain.entities import RtspPublishEndpoint, StreamConfig
from real_time_cam.domain.ports import CpuTickSnapshot
from real_time_cam.infrastructure.encoders.registry import (
    create_default_encoder_registry,
)
from real_time_cam.infrastructure.gstreamer.pipeline_builder import GstPipelineBuilder

EXPECTED_RECONFIG_SPAWNS = 2


class _FakeProcessHandle:
    def __init__(
        self, output_lines: tuple[str, ...] = (), exit_immediately: bool = False
    ) -> None:
        self._lines = list(output_lines)
        self._returncode: int | None = 1 if exit_immediately else None
        self._exit_event = asyncio.Event()
        if exit_immediately:
            self._exit_event.set()
        self.sigint_sent = False

    @property
    def returncode(self) -> int | None:
        return self._returncode

    async def read_line(self) -> str | None:
        if self._lines:
            return self._lines.pop(0)
        await self._exit_event.wait()
        return None

    async def wait_exit(self) -> int:
        await self._exit_event.wait()
        return self._returncode if self._returncode is not None else 0

    def send_sigint(self) -> None:
        self.sigint_sent = True
        self._returncode = 0
        self._exit_event.set()

    def kill_process(self) -> None:
        self._returncode = -9
        self._exit_event.set()


class _FakeMetrics:
    def read_cpu_snapshot(self) -> CpuTickSnapshot:
        return CpuTickSnapshot(total_ticks=1000, idle_ticks=800)

    def read_cpu_temp_celsius(self) -> float:
        return 46.5


def test_pi_camera_supervisor_starts_on_demand_and_stops_cleanly() -> None:
    """Verify supervisor runs 0 processes when idle and restarts on config change."""
    spawned: list[_FakeProcessHandle] = []
    builder = GstPipelineBuilder(create_default_encoder_registry())

    async def fake_spawner(_argv: Sequence[str]) -> _FakeProcessHandle:
        handle = _FakeProcessHandle()
        spawned.append(handle)
        return handle

    deps = SupervisorDeps(
        pipeline_builder=builder,
        spawner=fake_spawner,
        metrics=_FakeMetrics(),
        resolve_camera=lambda _pref: (
            DiscoveredCameraDevice("/dev/video1", "Arducam USB3", 5000),
            None,
        ),
        probe_rtsp=lambda _ep: None,
    )
    supervisor = PiCameraSupervisor(deps=deps, retry_delay_s=0.05)
    endpoint = RtspPublishEndpoint(host="laptop.local", port=8554)

    async def _scenario() -> None:
        assert supervisor.sample_report().stream_state == CameraStreamState.STANDBY
        assert len(spawned) == 0

        await supervisor.apply_desired_state(
            should_stream=True, config=StreamConfig(fps_hz=30), endpoint=endpoint
        )
        await asyncio.sleep(0.75)
        assert supervisor.sample_report().stream_state == CameraStreamState.STREAMING
        assert len(spawned) == 1

        await supervisor.apply_desired_state(
            should_stream=True, config=StreamConfig(fps_hz=15), endpoint=endpoint
        )
        await asyncio.sleep(0.1)
        assert spawned[0].sigint_sent is True
        assert len(spawned) == EXPECTED_RECONFIG_SPAWNS

        await supervisor.stop()
        assert spawned[1].sigint_sent is True
        assert supervisor.sample_report().stream_state == CameraStreamState.STANDBY

    asyncio.run(_scenario())


def test_pi_camera_supervisor_classifies_gstreamer_crash() -> None:
    """Verify crashed gst-launch-1.0 emits structured Persian diagnostic."""
    builder = GstPipelineBuilder(create_default_encoder_registry())

    async def crashing_spawner(_argv: Sequence[str]) -> _FakeProcessHandle:
        return _FakeProcessHandle(
            output_lines=(
                "ERROR: Device '/dev/video1' failed: Device or resource busy",
            ),
            exit_immediately=True,
        )

    deps = SupervisorDeps(
        pipeline_builder=builder,
        spawner=crashing_spawner,
        metrics=_FakeMetrics(),
        resolve_camera=lambda _pref: (
            DiscoveredCameraDevice("/dev/video1", "Arducam", 5000),
            None,
        ),
        probe_rtsp=lambda _ep: None,
    )
    supervisor = PiCameraSupervisor(deps=deps, retry_delay_s=5.0)
    endpoint = RtspPublishEndpoint(host="laptop.local", port=8554)

    async def _scenario() -> None:
        await supervisor.apply_desired_state(
            should_stream=True, config=StreamConfig(), endpoint=endpoint
        )
        await asyncio.sleep(0.1)
        report = supervisor.sample_report()
        assert report.stream_state == CameraStreamState.ERROR
        assert report.diagnostic is not None
        assert report.diagnostic.code == CameraErrorCode.CAMERA_BUSY
        await supervisor.stop()

    asyncio.run(_scenario())


def test_supervisor_restarts_if_endpoint_changes() -> None:
    spawned: list[_FakeProcessHandle] = []

    async def spawner(_argv: Sequence[str]) -> _FakeProcessHandle:
        handle = _FakeProcessHandle()
        spawned.append(handle)
        return handle

    supervisor = PiCameraSupervisor(
        SupervisorDeps(
            pipeline_builder=GstPipelineBuilder(create_default_encoder_registry()),
            spawner=spawner,
            metrics=_FakeMetrics(),
            resolve_camera=lambda _: (
                DiscoveredCameraDevice("/dev/video1", "test"),
                None,
            ),
            probe_rtsp=lambda _: None,
        )
    )

    async def scenario() -> None:
        first = RtspPublishEndpoint(host="relay.local", stream_path="cam")
        second = RtspPublishEndpoint(host="relay.local", stream_path="cam2")
        await supervisor.apply_desired_state(
            should_stream=True, config=StreamConfig(), endpoint=first
        )
        await asyncio.sleep(0.02)
        await supervisor.apply_desired_state(
            should_stream=True, config=StreamConfig(), endpoint=first
        )
        assert len(spawned) == 1
        await supervisor.apply_desired_state(
            should_stream=True, config=StreamConfig(), endpoint=second
        )
        await asyncio.sleep(0.02)
        assert len(spawned) == EXPECTED_RECONFIG_SPAWNS
        assert spawned[0].sigint_sent
        await supervisor.apply_desired_state(
            should_stream=False, config=StreamConfig(), endpoint=second
        )
        assert spawned[1].sigint_sent
        assert supervisor.sample_report().stream_state == CameraStreamState.STANDBY

    asyncio.run(scenario())


def test_supervisor_shows_preflight_and_spawn_errors() -> None:
    from real_time_cam.domain.camera_control import CameraDiagnostic

    diagnostic = CameraDiagnostic(
        CameraErrorCode.CAMERA_NOT_FOUND, "no camera", "plug in"
    )
    current = {"camera_error": True, "network_error": False}

    async def failing_spawner(_argv: Sequence[str]) -> _FakeProcessHandle:
        raise OSError("no element x264enc")

    def resolve(
        _pref: str,
    ) -> tuple[DiscoveredCameraDevice | None, CameraDiagnostic | None]:
        if current["camera_error"]:
            return None, diagnostic
        return DiscoveredCameraDevice("/dev/video1", "test"), None

    deps = SupervisorDeps(
        pipeline_builder=GstPipelineBuilder(create_default_encoder_registry()),
        spawner=failing_spawner,
        metrics=_FakeMetrics(),
        resolve_camera=resolve,
        probe_rtsp=lambda _: diagnostic if current["network_error"] else None,
    )
    supervisor = PiCameraSupervisor(deps, retry_delay_s=0.03)

    async def scenario() -> None:
        await supervisor.apply_desired_state(
            should_stream=True,
            config=StreamConfig(),
            endpoint=RtspPublishEndpoint(host="relay.local"),
        )
        await asyncio.sleep(0.02)
        assert supervisor.sample_report().diagnostic == diagnostic
        current["camera_error"] = False
        current["network_error"] = True
        await asyncio.sleep(0.05)
        assert supervisor.sample_report().diagnostic == diagnostic
        current["network_error"] = False
        await asyncio.sleep(0.05)
        report = supervisor.sample_report()
        assert report.stream_state == CameraStreamState.ERROR
        assert (
            report.diagnostic
            and report.diagnostic.code == CameraErrorCode.MISSING_GST_ELEMENT
        )
        await supervisor.stop()

    asyncio.run(scenario())
