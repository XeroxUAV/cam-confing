"""Pydantic V2 HTTP request and response DTOs for the FastAPI backend."""

from __future__ import annotations

import ipaddress
import socket
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from real_time_cam.domain.constants import (
    DEFAULT_BITRATE_KBPS,
    DEFAULT_FPS_HZ,
    DEFAULT_MEDIAMTX_HLS_HTTP_PORT,
    DEFAULT_MEDIAMTX_RTSP_PORT,
    MAX_BITRATE_KBPS,
    MAX_FPS_HZ,
    MIN_BITRATE_KBPS,
    MIN_FPS_HZ,
)
from real_time_cam.domain.entities import (
    DEFAULT_ENCODER_KIND,
    DEFAULT_RTSP_TRANSPORT,
    RESOLUTION_960X600,
    SUPPORTED_CAMERA_RESOLUTIONS,
    BackendRuntimeConfig,
    EncoderKind,
    MediaMtxSettings,
    RtspTransport,
    StreamConfig,
    parse_frame_resolution,
)
from real_time_cam.domain.errors import DomainError


class HealthResponseDto(BaseModel):
    """Health-check payload confirming the FastAPI backend is reachable."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: Literal["ok"] = "ok"
    service: str = "real-time-cam-backend"


class IntBoundsDto(BaseModel):
    """Inclusive integer range ``[min_value, max_value]`` advertised to UI."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    min_value: int
    max_value: int


class StreamCapabilitiesDto(BaseModel):
    """Allowed camera resolutions, encoders, and slider bounds for the web UI."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    supported_resolutions: tuple[str, ...]
    supported_encoders: tuple[EncoderKind, ...]
    supported_transports: tuple[RtspTransport, ...]
    fps_bounds_hz: IntBoundsDto
    bitrate_bounds_kbps: IntBoundsDto

    @classmethod
    def build_default(cls) -> StreamCapabilitiesDto:
        """Construct capabilities metadata from pure domain constants."""
        return cls(
            supported_resolutions=tuple(
                res.get_label() for res in SUPPORTED_CAMERA_RESOLUTIONS
            ),
            supported_encoders=tuple(EncoderKind),
            supported_transports=tuple(RtspTransport),
            fps_bounds_hz=IntBoundsDto(min_value=MIN_FPS_HZ, max_value=MAX_FPS_HZ),
            bitrate_bounds_kbps=IntBoundsDto(
                min_value=MIN_BITRATE_KBPS,
                max_value=MAX_BITRATE_KBPS,
            ),
        )


class MediaMtxPlaybackDto(BaseModel):
    """MediaMTX playback coordinates advertised to the browser WHEP client.

    Includes ready-to-copy URLs so the web page can show the laptop IP and
    the RTSP / WHEP / HLS addresses without any hardcoded IP in source.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    public_host: str
    rtsp_port: int = DEFAULT_MEDIAMTX_RTSP_PORT
    webrtc_http_port: int
    hls_http_port: int = DEFAULT_MEDIAMTX_HLS_HTTP_PORT
    stream_path: str
    whep_path: str
    hls_path: str = ""
    rtsp_url: str = ""
    rtsp_is_loopback: bool = False
    whep_url: str = ""
    hls_url: str = ""

    @classmethod
    def from_domain(
        cls,
        settings: MediaMtxSettings,
        request_host: str = "",
        scheme: str = "http",
    ) -> MediaMtxPlaybackDto:
        """Build DTO from domain ``MediaMtxSettings``.

        ``request_host`` is the Host header of the current HTTP request
        (e.g. ``192.168.1.37:8080``); its hostname part is used to build
        copy-ready RTSP/WHEP/HLS URLs with the real laptop IP.
        """
        request_hostname = _hostname_of(request_host)
        playback_host = settings.public_host.strip() or request_hostname
        # localhost works for playback on this computer, but is not shareable with
        # teammates. Prefer the default-route LAN IPv4 for the displayed RTSP URL.
        rtsp_host = playback_host
        if not settings.public_host.strip() and _is_loopback_host(playback_host):
            rtsp_host = _detect_lan_ip() or playback_host
        whep_path = settings.build_whep_path()
        hls_path = settings.build_hls_path()
        rtsp_url = settings.build_rtsp_url(rtsp_host) if rtsp_host else ""
        whep_url = (
            settings.build_whep_url(playback_host, scheme) if playback_host else ""
        )
        hls_url = settings.build_hls_url(playback_host, scheme) if playback_host else ""
        return cls(
            public_host=settings.public_host.strip(),
            rtsp_port=settings.rtsp_port,
            webrtc_http_port=settings.webrtc_http_port,
            hls_http_port=settings.hls_http_port,
            stream_path=settings.get_clean_stream_path(),
            whep_path=whep_path,
            hls_path=hls_path,
            rtsp_url=rtsp_url,
            rtsp_is_loopback=_is_loopback_host(rtsp_host),
            whep_url=whep_url,
            hls_url=hls_url,
        )


def _hostname_of(request_host: str) -> str:
    """Extract a hostname from a Host header, including bracketed IPv6."""
    try:
        return urlsplit(f"//{request_host.strip()}").hostname or ""
    except ValueError:
        return ""


def _is_loopback_host(host: str) -> bool:
    cleaned = host.strip("[]").lower()
    if cleaned == "localhost":
        return True
    try:
        return ipaddress.ip_address(cleaned).is_loopback
    except ValueError:
        return False


def _usable_lan_ipv4(host: str) -> bool:
    try:
        address = ipaddress.ip_address(host)
        return (
            isinstance(address, ipaddress.IPv4Address)
            and not address.is_loopback
            and not address.is_link_local
            and not address.is_unspecified
            and not address.is_multicast
        )
    except ValueError:
        return False


def _detect_lan_ip() -> str | None:
    """Inspect the route / hostname locally; UDP connect sends no packet."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            # TEST-NET is used only for local route selection, no packets sent.
            sock.connect(("192.0.2.1", 9))
            candidate = sock.getsockname()[0]
            if _usable_lan_ipv4(candidate):
                return candidate
    except OSError:
        pass
    try:
        for entry in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            candidate = str(entry[4][0])
            if _usable_lan_ipv4(candidate):
                return candidate
    except OSError:
        pass
    return None


class StreamConfigDto(BaseModel):
    """Validated HTTP JSON body / response representing ``StreamConfig``."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    resolution: str = Field(default=RESOLUTION_960X600.get_label())
    fps_hz: int = Field(default=DEFAULT_FPS_HZ, ge=MIN_FPS_HZ, le=MAX_FPS_HZ)
    bitrate_kbps: int = Field(
        default=DEFAULT_BITRATE_KBPS,
        ge=MIN_BITRATE_KBPS,
        le=MAX_BITRATE_KBPS,
    )
    encoder_kind: EncoderKind = Field(default=DEFAULT_ENCODER_KIND)
    rtsp_transport: RtspTransport = Field(default=DEFAULT_RTSP_TRANSPORT)

    @field_validator("resolution")
    @classmethod
    def _validate_resolution_label(cls, raw_label: str) -> str:
        """Reject resolutions not supported by the Arducam B0495 sensor."""
        try:
            return parse_frame_resolution(raw_label).get_label()
        except DomainError as exc:
            raise ValueError(str(exc)) from exc

    @model_validator(mode="after")
    def _validate_pi4_compatibility(self) -> StreamConfigDto:
        """Reject ``1920x1200`` paired with ``hardware_v4l2`` with HTTP 422."""
        try:
            self.to_domain().validate_pi4_live_compatibility()
        except DomainError as exc:
            raise ValueError(str(exc)) from exc
        return self

    def to_domain(self) -> StreamConfig:
        """Convert validated HTTP DTO into pure domain ``StreamConfig``."""
        return StreamConfig(
            resolution=parse_frame_resolution(self.resolution),
            fps_hz=self.fps_hz,
            bitrate_kbps=self.bitrate_kbps,
            encoder_kind=self.encoder_kind,
            rtsp_transport=self.rtsp_transport,
        )

    @classmethod
    def from_domain(cls, config: StreamConfig) -> StreamConfigDto:
        """Build HTTP DTO from pure domain ``StreamConfig``."""
        return cls(
            resolution=config.resolution.get_label(),
            fps_hz=config.fps_hz,
            bitrate_kbps=config.bitrate_kbps,
            encoder_kind=config.encoder_kind,
            rtsp_transport=config.rtsp_transport,
        )


class ClientBootstrapDto(BaseModel):
    """Combined initial state returned by ``GET /api/v1/config``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    mediamtx: MediaMtxPlaybackDto
    stream: StreamConfigDto
    capabilities: StreamCapabilitiesDto

    @classmethod
    def from_domain(
        cls,
        runtime_config: BackendRuntimeConfig,
        request_host: str = "",
        scheme: str = "http",
    ) -> ClientBootstrapDto:
        """Assemble bootstrap payload from ``BackendRuntimeConfig``."""
        return cls(
            mediamtx=MediaMtxPlaybackDto.from_domain(
                runtime_config.mediamtx,
                request_host=request_host,
                scheme=scheme,
            ),
            stream=StreamConfigDto.from_domain(runtime_config.stream),
            capabilities=StreamCapabilitiesDto.build_default(),
        )
