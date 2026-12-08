// @ts-check
/** Constants and URL helpers for the offline-LAN WHEP player. */

export const DEFAULT_WEBRTC_HTTP_PORT = 8889;
export const DEFAULT_STREAM_PATH = "cam";
export const ICE_GATHER_TIMEOUT_MS = 2000;
export const HTTP_STATUS_NOT_FOUND = 404;
export const HTTP_STATUS_UNAUTHORIZED = 401;
export const HTTP_STATUS_FORBIDDEN = 403;

/** @enum {string} */
export const PlayerState = Object.freeze({
  IDLE: "idle", CONNECTING: "connecting", LIVE: "live", ERROR: "error",
});

/** @type {Readonly<Record<string, string>>} */
export const STATE_LABELS_FA = Object.freeze({
  [PlayerState.IDLE]: "در انتظار اتصال",
  [PlayerState.CONNECTING]: "در حال اتصال",
  [PlayerState.LIVE]: "پخش زنده",
  [PlayerState.ERROR]: "خطای اتصال",
});

/** @param {string} host */
function urlHost(host) {
  return host.includes(":") && !host.startsWith("[") ? `[${host}]` : host;
}

/**
 * @param {{ hostname: string, protocol: string, search: string }} pageLocation
 * @returns {string}
 */
export function buildDefaultWhepUrl(pageLocation) {
  const override = new URLSearchParams(pageLocation.search).get("whep");
  if (override && override.trim()) return override.trim();
  const host = urlHost(pageLocation.hostname || "localhost");
  const scheme = pageLocation.protocol === "https:" ? "https:" : "http:";
  return `${scheme}//${host}:${DEFAULT_WEBRTC_HTTP_PORT}/${DEFAULT_STREAM_PATH}/whep`;
}

/**
 * @param {{ hostname: string, protocol: string, search: string }} pageLocation
 * @param {import("./api-client.js").MediaMtxPlaybackInfo | null} info
 * @returns {string}
 */
export function resolveWhepUrl(pageLocation, info) {
  const override = new URLSearchParams(pageLocation.search).get("whep");
  if (override && override.trim()) return override.trim();
  if (!info) return buildDefaultWhepUrl(pageLocation);
  const host = urlHost(info.public_host || pageLocation.hostname || "localhost");
  const scheme = pageLocation.protocol === "https:" ? "https:" : "http:";
  return `${scheme}//${host}:${info.webrtc_http_port}${info.whep_path}`;
}
