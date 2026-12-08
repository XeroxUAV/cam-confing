# XeroxUAV Standalone Camera

[راهنمای کامل فارسی](README.fa.md)

A camera-only extraction of the `feat/step-03-whep-web-player` branch of XeroxUAV/configurator. It needs no flight controller or MAVLink. The offline-capable page shows one live video, a shareable RTSP address, and live quality controls. Other applications can consume the same H.264 stream over RTSP.

> **Bench safety:** If the Pi is mounted on an aircraft, physically remove the propellers before powering it for bench tests.

> **Security:** The default backend, Pi-agent WebSocket, and MediaMTX have no authentication; RTSP/HTTP are unencrypted. Use an isolated, trusted LAN and limit firewall rules. Do not expose the default setup to the public Internet.

## How it works

```text
Raspberry Pi                                    Server / laptop
USB camera -> on-demand GStreamer --RTSP :8554-> MediaMTX -> RTSP readers
               ^                                MediaMTX --WHEP :8889--> browser
               | WebSocket                      camera backend :8080 --> browser
               +---- xerox-cam-agent <---------- camera backend
```

- The agent runs on the Pi and discovers the camera and backend. In standby, the agent is running but the GStreamer encoder is not.
- Opening the browser **or an RTSP reader** starts the camera. The MediaMTX `runOnDemand` and `runOnRead` hooks hold demand for direct readers even with no browser open. Once the last reader leaves, the encoder stops after the grace periods (typically 3–6 seconds).
- A backend and MediaMTX are still required on the server. Start MediaMTX from the project root after `uv sync`, with `uv` on `PATH`, so the reader hooks can run.
- A browser pause or `want_stream: false` is a global stop affecting all readers. New RTSP connections do not override the pause; resume in the page or send `want_stream: true` first.

## Server setup

Install Git, `uv`, Python 3.11+, and a [MediaMTX release](https://github.com/bluenviron/mediamtx/releases). The supplied config has been tested with MediaMTX `v1.21.3`. The initial installation requires Internet access; normal operation can be offline on the LAN.

```bash
git clone https://github.com/XeroxUAV/cam-confing.git
cd cam-confing
uv sync --locked --no-dev
```

Put the MediaMTX executable in `bin/`. From **the repository root**, start the following in two terminals:

```bash
uv run --no-sync xerox-cam-backend
```

```bash
./bin/mediamtx ./configs/mediamtx.yml
# Windows: .\bin\mediamtx.exe .\configs\mediamtx.yml
```

Open `http://localhost:8080` or `http://<SERVER_IP>:8080`. Make the following available within the trusted LAN: TCP `8080`, `8554`, `8889` (and `8888` for HLS), UDP `14551` for discovery, `8000/8001` for RTSP/UDP, and `8189` for WebRTC ICE. RTSP control always uses TCP `8554` even if the media transport is UDP.

## Raspberry Pi setup

Install the camera, `uv`, Python, and GStreamer plugins once:

```bash
sudo apt update
sudo apt install -y git v4l-utils gstreamer1.0-tools \
  gstreamer1.0-plugins-base gstreamer1.0-plugins-good \
  gstreamer1.0-plugins-bad gstreamer1.0-plugins-ugly gstreamer1.0-rtsp
mkdir -p ~/projects
git clone https://github.com/XeroxUAV/cam-confing.git ~/projects/real_time_cam
cd ~/projects/real_time_cam
uv sync --locked --no-dev
v4l2-ctl --list-devices
gst-inspect-1.0 x264enc
gst-inspect-1.0 rtspclientsink
sudo usermod -aG video "$USER"
```

Reconnect the login session after changing groups. Connect the UVC/Arducam camera to USB 3.0. Test the agent:

```bash
uv run --no-sync xerox-cam-agent --gcs-host auto --device auto
# If broadcast discovery is blocked or ambiguous:
uv run --no-sync xerox-cam-agent --gcs-host <SERVER_IP> --gcs-port 8080 --device auto
```

To start automatically at boot, edit `configs/xerox-cam-agent.service`: set `User`, `WorkingDirectory`, the absolute `.venv/bin/xerox-cam-agent` path, and optionally an explicit `--gcs-host` for your machine. Then:

```bash
sudo cp configs/xerox-cam-agent.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now xerox-cam-agent.service
journalctl -u xerox-cam-agent.service -f
```

## RTSP for teammates

Copy the address shown on the page, normally `rtsp://<SERVER_IP>:8554/cam`, and replace `<SERVER_IP>` with the actual LAN IP:

```bash
ffplay -rtsp_transport tcp rtsp://<SERVER_IP>:8554/cam
```

The first connection can take a few seconds while the camera starts. If the page is opened on `localhost`, the backend attempts to discover the default-route LAN IP for sharing; on multi-interface hosts verify the result. If it cannot find one, it warns that the address is loopback-only. Set `[mediamtx].public_host` in `configs/backend.toml` to choose the correct host explicitly; this host must be reachable by the Pi and browsers too.

The bundled MediaMTX hooks default to `ws://127.0.0.1:8080/ws/camera` **on the server**. If the backend uses a different port or host, set `XEROX_CAM_BACKEND_WS` in MediaMTX's environment before starting it. For example:

```bash
XEROX_CAM_BACKEND_WS=ws://127.0.0.1:8081/ws/camera ./bin/mediamtx ./configs/mediamtx.yml
```

Without MediaMTX hooks, an API consumer may hold a `/ws/camera` WebSocket open or explicitly force streaming until stopped:

```bash
curl -X POST http://<SERVER_IP>:8080/api/camera/demand \
  -H 'Content-Type: application/json' -d '{"want_stream":true,"force":true}'
curl -X POST http://<SERVER_IP>:8080/api/camera/demand \
  -H 'Content-Type: application/json' -d '{"want_stream":false}'
```

## Live quality and API

The page provides Eco, Balanced and HD presets, and manual resolution (`960x600`, `1920x1200`), FPS (5–60), bitrate (300–12000 kbps), encoder (`software_x264`, `hardware_v4l2`), and RTSP transport (`udp`, `tcp`). Actual FPS depends on the camera, USB connection, and Pi load. Raspberry Pi 4 hardware encoding is rejected at 1920×1200; use software encoding for that mode. Changes persist to TOML and restart the active pipeline; the browser reconnects automatically. Independent RTSP consumers should retry after a disconnect. Browser rotation does not modify the RTSP feed.

```bash
curl http://<SERVER_IP>:8080/api/v1/config      # playback URLs and capabilities
curl http://<SERVER_IP>:8080/api/camera/status  # desired / agent-reported active config
curl -X PUT http://<SERVER_IP>:8080/api/camera/config \
  -H 'Content-Type: application/json' \
  -d '{"resolution":"960x600","fps_hz":25,"bitrate_kbps":2500,"encoder_kind":"software_x264","rtsp_transport":"tcp"}'
```

`GET/PUT /api/v1/config/stream`, `POST /api/v1/config/stream/reset`, and `/ws/camera` remain available. `configs/backend.toml` is created automatically and ignored by Git; see `configs/backend.example.toml`. When changing the MediaMTX port or path, update both the backend TOML and `configs/mediamtx.yml`. New Pi agents receive the server's media coordinates automatically; explicit agent CLI overrides take precedence.

## Troubleshooting and development

- Agent offline: check its systemd logs, LAN, UDP discovery, or set `--gcs-host` explicitly.
- No camera: check `v4l2-ctl`, the `video` group, USB 3.0, and `--device auto`. The page reports camera and GStreamer diagnostics.
- RTSP works but browser video does not: check MediaMTX, WHEP `8889`, ICE/UDP `8189`, and network routing. HTTPS pages require an appropriately configured HTTPS WHEP endpoint; the default config is HTTP for trusted LANs.
- RTSP hooks fail: run MediaMTX from the project root after syncing dependencies and ensure `uv` is in its `PATH`.
- `xerox-cam-backend --demo` simulates **status only**, not video.

```bash
uv sync --locked --dev
uv run ruff format --check .
uv run ruff check .
uv run ty check
uv run pytest
```

Node.js runs the dependency-free browser protocol tests when available. Actual Pi/camera compatibility, sensor modes, network and latency must still be verified on the target hardware.
