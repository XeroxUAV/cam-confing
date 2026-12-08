"""Address reporting and robust discovery configuration."""

import asyncio
from dataclasses import replace
from http import HTTPStatus
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from real_time_cam.application.config_service import ConfigService
from real_time_cam.domain.entities import MediaMtxSettings, RtspPublishEndpoint
from real_time_cam.infrastructure.network.lan_discovery import _parse_discovery_reply
from real_time_cam.infrastructure.persistence.toml_config_repository import (
    TomlConfigRepository,
)
from real_time_cam.presentation.backend import app_factory, schemas

DISCOVERY_HTTP_PORT = 8090
DISCOVERY_RTSP_PORT = 9554


def test_rtsp_address_uses_request_host_and_brackets_ipv6() -> None:
    media = MediaMtxSettings(rtsp_port=9554, stream_path="drone")
    dto = schemas.MediaMtxPlaybackDto.from_domain(media, "192.168.8.40:8080")
    assert dto.rtsp_url == "rtsp://192.168.8.40:9554/drone"
    assert dto.whep_url == "http://192.168.8.40:8889/drone/whep"
    ipv6 = schemas.MediaMtxPlaybackDto.from_domain(media, "[2001:db8::5]:8080", "https")
    assert ipv6.rtsp_url == "rtsp://[2001:db8::5]:9554/drone"
    assert ipv6.whep_url == "https://[2001:db8::5]:8889/drone/whep"
    assert (
        RtspPublishEndpoint(host="2001:db8::1").build_rtsp_url()
        == "rtsp://[2001:db8::1]:8554/cam"
    )


def test_loopback_page_shares_detected_lan_ip_or_warns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(schemas, "_detect_lan_ip", lambda: "192.168.8.40")
    dto = schemas.MediaMtxPlaybackDto.from_domain(MediaMtxSettings(), "localhost:8080")
    assert dto.rtsp_url == "rtsp://192.168.8.40:8554/cam"
    assert dto.whep_url == "http://localhost:8889/cam/whep"
    assert not dto.rtsp_is_loopback
    monkeypatch.setattr(schemas, "_detect_lan_ip", lambda: None)
    dto = schemas.MediaMtxPlaybackDto.from_domain(MediaMtxSettings(), "[::1]:8080")
    assert dto.rtsp_is_loopback
    assert dto.rtsp_url == "rtsp://[::1]:8554/cam"
    assert schemas._usable_lan_ipv4("192.168.8.1")
    assert not schemas._usable_lan_ipv4("169.254.1.1")
    assert not schemas._usable_lan_ipv4("not-an-ip")


def test_public_host_and_hls_port_survive_toml_roundtrip(tmp_path: Path) -> None:
    repo = TomlConfigRepository(tmp_path / "backend.toml")
    base = repo.load_or_create_default()
    media = MediaMtxSettings(
        public_host="media.local",
        rtsp_port=9554,
        hls_http_port=9990,
        stream_path="drone",
    )
    repo.save(replace(base, mediamtx=media))
    assert repo.load_or_create_default().mediamtx == media
    dto = schemas.MediaMtxPlaybackDto.from_domain(media, "localhost:8080")
    assert dto.rtsp_url == "rtsp://media.local:9554/drone"
    assert dto.hls_url == "http://media.local:9990/drone/index.m3u8"


def test_discovery_ignores_invalid_and_accepts_both_service_names() -> None:
    for bad in (
        b"not-json",
        b"[]",
        b'{"service":"other"}',
        b'{"service":"xerox-cam","http_port":"bad"}',
        b'{"service":"xerox-gcs","http_port":0}',
        b"\xff",
    ):
        assert _parse_discovery_reply(bad, "192.168.8.40") is None
    for service in ("xerox-cam", "xerox-gcs"):
        reply = (
            '{"service":"' + service + '","http_port":8090,"rtsp_port":9554}'
        ).encode()
        result = _parse_discovery_reply(reply, "192.168.8.40")
        assert (
            result
            and result.http_port == DISCOVERY_HTTP_PORT
            and result.rtsp_port == DISCOVERY_RTSP_PORT
        )


def test_discovery_advertises_actual_cli_port_and_closes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, int]] = []

    class Transport:
        closed = False

        def close(self) -> None:
            self.closed = True

    transport = Transport()

    async def start(**kwargs: int) -> asyncio.BaseTransport:
        calls.append(kwargs)
        return transport  # ty: ignore[invalid-return-type]

    monkeypatch.setattr(app_factory, "start_gcs_discovery_responder", start)
    service = ConfigService(TomlConfigRepository(tmp_path / "backend.toml"))
    app = app_factory.create_backend_app(service, advertised_http_port=18080)
    with TestClient(app) as client:
        assert client.get("/api/v1/health").status_code == HTTPStatus.OK
    assert calls == [{"http_port": 18080, "rtsp_port": 8554}]
    assert transport.closed
