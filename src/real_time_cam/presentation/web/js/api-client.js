// @ts-check
/** HTTP client for the standalone camera backend. All control URLs are relative. */

export const BOOTSTRAP_CONFIG_URL = "./api/v1/config";

/**
 * @typedef {Object} MediaMtxPlaybackInfo
 * @property {string} public_host
 * @property {number} webrtc_http_port
 * @property {number} rtsp_port
 * @property {string} stream_path
 * @property {string} whep_path
 * @property {string} whep_url
 * @property {string} rtsp_url
 * @property {boolean} rtsp_is_loopback
 *
 * @typedef {Object} StreamConfigInfo
 * @property {string} resolution
 * @property {number} fps_hz
 * @property {number} bitrate_kbps
 * @property {string} encoder_kind
 * @property {string} rtsp_transport
 *
 * @typedef {Object} BackendBootstrapPayload
 * @property {MediaMtxPlaybackInfo} mediamtx
 * @property {StreamConfigInfo} stream
 */

/** @returns {Promise<BackendBootstrapPayload | null>} */
export async function fetchBackendBootstrap() {
  try {
    const response = await globalThis.fetch(BOOTSTRAP_CONFIG_URL, {
      headers: { Accept: "application/json" },
    });
    if (!response.ok) return null;
    return await response.json();
  } catch {
    return null;
  }
}

/**
 * @param {string} url
 * @param {string} method
 * @param {object} body
 * @returns {Promise<any>}
 */
async function sendJson(url, method, body) {
  const response = await globalThis.fetch(url, {
    method,
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = typeof data.detail === "string" ? data.detail : "مقادیر تنظیمات را بررسی کنید.";
    throw new Error(detail);
  }
  return data;
}

/** @param {StreamConfigInfo} config */
export function updateCameraConfig(config) {
  return sendJson("./api/camera/config", "PUT", config);
}

/** @param {boolean} wantStream */
export function setCameraDemand(wantStream) {
  return sendJson("./api/camera/demand", "POST", { want_stream: wantStream });
}
