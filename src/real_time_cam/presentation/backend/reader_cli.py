"""Hold camera demand while a MediaMTX RTSP/WebRTC reader is connected.

MediaMTX runs this small process through runOnDemand / runOnRead. Each process
holds a /ws/camera subscription; when MediaMTX closes it, normal viewer cleanup
allows the Pi encoder to stop. No global permanent "force" flag is necessary.
"""

import argparse
import asyncio
import os
import sys
from collections.abc import Sequence
from typing import Final

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

DEFAULT_BACKEND_WS: Final[str] = "ws://127.0.0.1:8080/ws/camera"
RECONNECT_S: Final[float] = 1.0


def build_argument_parser() -> argparse.ArgumentParser:
    """Build the MediaMTX reader-hook CLI."""
    parser = argparse.ArgumentParser(
        description="Hold camera demand while a MediaMTX reader is active."
    )
    parser.add_argument(
        "--backend-ws",
        default=os.environ.get("XEROX_CAM_BACKEND_WS", DEFAULT_BACKEND_WS),
        help="Backend viewer WebSocket URL (or XEROX_CAM_BACKEND_WS).",
    )
    return parser


async def hold_camera_demand(backend_ws: str) -> None:
    """Keep one viewer registered, reconnecting if the backend restarts."""
    while True:
        try:
            async with connect(backend_ws) as websocket:
                async for _message in websocket:
                    pass
        except (OSError, TimeoutError, WebSocketException) as exc:
            print(
                f"[camera-reader] Backend unavailable: {exc}",
                file=sys.stderr,
                flush=True,
            )
        await asyncio.sleep(RECONNECT_S)


def main(argv: Sequence[str] | None = None) -> int:
    """Run until MediaMTX stops the hook or the operator interrupts it."""
    args = build_argument_parser().parse_args(argv)
    try:
        asyncio.run(hold_camera_demand(args.backend_ws))
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
