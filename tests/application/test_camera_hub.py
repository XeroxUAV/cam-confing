"""Demand, grace periods, agent lifecycle and latest camera state."""

import asyncio

import pytest

from real_time_cam.application.camera_hub import CameraControlHub
from real_time_cam.domain.camera_control import (
    CameraAgentReport,
    CameraStreamState,
    DiscoveredCameraDevice,
)
from real_time_cam.domain.entities import RESOLUTION_1920X1200, StreamConfig


def test_hub_grace_reopen_agent_and_forced_headless_demand() -> None:
    async def scenario() -> None:
        hub = CameraControlHub(idle_grace_s=0.05)
        agent = hub.attach_agent()
        assert (await agent.get()).should_stream is False
        with pytest.raises(RuntimeError):
            hub.attach_agent()
        viewer = hub.subscribe_viewer()
        assert (await viewer.get()).viewer_count == 1
        assert (await agent.get()).should_stream is True
        hub.unsubscribe_viewer(viewer)
        assert hub.should_stream_now()  # short refresh grace
        viewer2 = hub.subscribe_viewer()
        await asyncio.sleep(0.08)
        assert hub.should_stream_now()
        hub.unsubscribe_viewer(viewer2)
        await asyncio.sleep(0.08)
        assert not hub.should_stream_now()
        assert hub.set_operator_demand(want_stream=True, force=True).should_stream
        assert hub.get_snapshot().forced_stream
        assert not hub.set_operator_demand(want_stream=False).should_stream
        hub.detach_agent(agent)
        assert hub.get_snapshot().stream_state == CameraStreamState.AGENT_OFFLINE

    asyncio.run(scenario())


def test_hub_report_tracks_active_vs_desired_config_and_usb_warning() -> None:
    hub = CameraControlHub(idle_grace_s=0)
    queue = hub.attach_agent()
    old = StreamConfig()
    hub.ingest_agent_report(
        CameraAgentReport(
            stream_state=CameraStreamState.STREAMING,
            active_config=old,
            camera=DiscoveredCameraDevice("/dev/video1", "USB camera", 480),
            cpu_percent=12.0,
            cpu_temp_celsius=40.0,
        )
    )
    desired = StreamConfig(resolution=RESOLUTION_1920X1200, bitrate_kbps=4000)
    snap = hub.update_config(desired)
    assert snap.desired_config == desired
    assert snap.active_config == old
    assert snap.usb_warning and "1920x1200" in snap.usb_warning
    hub.detach_agent(queue)
    assert hub.get_snapshot().camera is None


def test_demo_hub_simulates_status_but_does_not_create_video() -> None:
    hub = CameraControlHub(demo_mode=True, idle_grace_s=0)
    assert hub.get_snapshot().stream_state == CameraStreamState.STANDBY
    viewer = hub.subscribe_viewer()
    assert hub.get_snapshot().stream_state == CameraStreamState.STREAMING
    hub.unsubscribe_viewer(viewer)
    assert hub.get_snapshot().stream_state == CameraStreamState.STANDBY


def test_agent_commands_coalesce_to_latest_quality() -> None:
    hub = CameraControlHub()
    queue = hub.attach_agent()
    queue.get_nowait()
    hub.update_config(StreamConfig(fps_hz=10))
    hub.update_config(StreamConfig(fps_hz=20))
    hub.update_config(StreamConfig(fps_hz=30, bitrate_kbps=4000))
    assert queue.qsize() == 1
    assert queue.get_nowait().config == StreamConfig(fps_hz=30, bitrate_kbps=4000)
