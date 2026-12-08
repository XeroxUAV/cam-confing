// @ts-check
/** Offline-LAN WHEP player with low-latency receiver hints and session cleanup. */

import {
  HTTP_STATUS_FORBIDDEN, HTTP_STATUS_NOT_FOUND, HTTP_STATUS_UNAUTHORIZED,
  ICE_GATHER_TIMEOUT_MS, PlayerState,
} from "./constants.js";

const STATS_POLL_INTERVAL_MS = 500;
const MS_PER_SECOND = 1000;

/**
 * @typedef {{rxProcessingMs:number, jitterBufferMs:number, decodeMs:number, webrtcRttMs:number, fps:number}} WebRtcLatencySample
 * @typedef {{onStateChange:(state:string, message:string)=>void, onMediaStream:(stream:MediaStream)=>void, onLatencyStats?:(sample:WebRtcLatencySample|null)=>void}} WhepClientCallbacks
 * @typedef {{peer:RTCPeerConnection, controller:AbortController, resource:string|null}} WhepSession
 */

export class WhepHandshakeError extends Error {
  /** @param {string} message @param {number | null} [httpStatus=null] */
  constructor(message, httpStatus = null) {
    super(message);
    this.name = "WhepHandshakeError";
    this.httpStatus = httpStatus;
  }
}

/** @param {RTCRtpReceiver | undefined} receiver @param {MediaStreamTrack | undefined} track */
export function applyZeroLatencyReceiverHints(receiver, track) {
  if (receiver) {
    try {
      const extended = /** @type {any} */ (receiver);
      if ("playoutDelayHint" in extended) extended.playoutDelayHint = 0;
      if ("jitterBufferTarget" in extended) extended.jitterBufferTarget = 0;
    } catch { /* Hints are optional and unavailable in some browsers. */ }
  }
  if (track && "contentHint" in track) {
    try { track.contentHint = "motion"; } catch { /* Optional hint. */ }
  }
}

/** @param {RTCPeerConnection} peer @param {number} [timeoutMs=ICE_GATHER_TIMEOUT_MS] */
export function waitForIceGatheringComplete(peer, timeoutMs = ICE_GATHER_TIMEOUT_MS) {
  if (peer.iceGatheringState === "complete") return Promise.resolve();
  return new Promise((resolve) => {
    const timer = globalThis.setTimeout(() => {
      peer.removeEventListener("icegatheringstatechange", check);
      resolve();
    }, timeoutMs);
    function check() {
      if (peer.iceGatheringState !== "complete") return;
      globalThis.clearTimeout(timer);
      peer.removeEventListener("icegatheringstatechange", check);
      resolve();
    }
    peer.addEventListener("icegatheringstatechange", check);
  });
}

/** @param {number} status */
export function describeHttpFailureFa(status) {
  if (status === HTTP_STATUS_NOT_FOUND) return "سرور رسانه در دسترس است، اما هنوز تصویری روی این مسیر منتشر نشده است.";
  if (status === HTTP_STATUS_UNAUTHORIZED || status === HTTP_STATUS_FORBIDDEN) return "دسترسی به جریان ویدیو مجاز نیست.";
  return `پاسخ نامعتبر از سرور رسانه (HTTP ${status}).`;
}

/** @param {string} endpoint @param {string | null} location */
function sessionUrl(endpoint, location) {
  if (!location) return null;
  try { return new URL(location, endpoint).toString(); } catch { return null; }
}

/** @param {string | null} url */
function deleteSession(url) {
  if (url) void globalThis.fetch(url, { method: "DELETE", keepalive: true }).catch(() => {});
}

export class WhepPlayerClient {
  /** @param {WhepClientCallbacks} callbacks */
  constructor(callbacks) {
    this._callbacks = callbacks;
    /** @type {WhepSession | null} */
    this._session = null;
    /** @type {number | null} */
    this._statsTimer = null;
    /** @type {{frames:number, emitted:number, jitter:number, decode:number, processing:number} | null} */
    this._previousStats = null;
  }

  /** Negotiate one session; stale in-flight responses cannot overwrite a newer one.
   * @param {string} endpoint
   * @returns {Promise<boolean>}
   */
  async connect(endpoint) {
    this._stopCurrent();
    let session = null;
    try {
      const peer = new RTCPeerConnection({ iceServers: [] });
      session = { peer, controller: new AbortController(), resource: null };
      this._session = session;
      this._bindPeerEvents(session);
      const transceiver = peer.addTransceiver("video", { direction: "recvonly" });
      applyZeroLatencyReceiverHints(transceiver.receiver, undefined);
      this._callbacks.onStateChange(PlayerState.CONNECTING, "در حال اتصال به سرور تصویر...");
      const offer = await peer.createOffer();
      await peer.setLocalDescription(offer);
      await waitForIceGatheringComplete(peer);
      if (this._session !== session) return false;
      if (!peer.localDescription?.sdp) throw new WhepHandshakeError("ساخت SDP در مرورگر ناموفق بود.");
      const response = await globalThis.fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/sdp" },
        body: peer.localDescription.sdp,
        signal: session.controller.signal,
      });
      if (!response.ok) throw new WhepHandshakeError(describeHttpFailureFa(response.status), response.status);
      const resource = sessionUrl(endpoint, response.headers.get("Location"));
      if (this._session !== session) { deleteSession(resource); return false; }
      session.resource = resource;
      const answer = await response.text();
      if (this._session !== session) return false;
      await peer.setRemoteDescription({ type: "answer", sdp: answer });
      return this._session === session;
    } catch (err) {
      if (session === null || this._session === session) {
        this._stopCurrent();
        const message = err instanceof WhepHandshakeError ? err.message :
          "اتصال به MediaMTX برقرار نشد؛ سرور رسانه و شبکه را بررسی کنید.";
        this._callbacks.onStateChange(PlayerState.ERROR, message);
      }
      return false;
    }
  }

  _stopCurrent() {
    const session = this._session;
    this._session = null;
    this._stopStats();
    if (session) {
      session.controller.abort();
      session.peer.close();
      deleteSession(session.resource);
    }
  }

  /** Close without altering visible state (also safe during a handshake). */
  async closeSessionSilently() { this._stopCurrent(); }

  /** Close and announce an idle state. */
  async disconnect() {
    this._stopCurrent();
    this._callbacks.onStateChange(PlayerState.IDLE, "پخش متوقف شد.");
  }

  /** @param {WhepSession} session */
  _bindPeerEvents(session) {
    const peer = session.peer;
    peer.addEventListener("track", (event) => {
      if (this._session !== session) return;
      applyZeroLatencyReceiverHints(event.receiver, event.track);
      const stream = event.streams?.[0] || new MediaStream([event.track]);
      this._callbacks.onMediaStream(stream);
    });
    peer.addEventListener("connectionstatechange", () => {
      if (this._session !== session) return;
      if (peer.connectionState === "connected") {
        this._callbacks.onStateChange(PlayerState.LIVE, "تصویر زنده متصل است.");
        this._startStats(session);
      } else if (peer.connectionState === "failed" || peer.connectionState === "disconnected") {
        this._stopStats();
        this._callbacks.onStateChange(PlayerState.ERROR, "اتصال تصویر قطع شد؛ در حال تلاش مجدد...");
      }
    });
  }

  /** @param {WhepSession} session */
  _startStats(session) {
    this._stopStats();
    this._statsTimer = globalThis.setInterval(() => {
      if (this._session !== session) return;
      for (const receiver of session.peer.getReceivers()) {
        if (receiver.track?.kind === "video") applyZeroLatencyReceiverHints(receiver, receiver.track);
      }
      void this._sampleStats(session);
    }, STATS_POLL_INTERVAL_MS);
  }

  _stopStats() {
    if (this._statsTimer !== null) globalThis.clearInterval(this._statsTimer);
    this._statsTimer = null;
    this._previousStats = null;
    this._callbacks.onLatencyStats?.(null);
  }

  /** @param {WhepSession} session */
  async _sampleStats(session) {
    if (!this._callbacks.onLatencyStats) return;
    let stats;
    try { stats = await session.peer.getStats(); } catch { return; }
    if (this._session !== session) return;
    /** @type {any} */
    let video = null;
    let rtt = 0;
    stats.forEach((report) => {
      if (report.type === "inbound-rtp" && report.kind === "video") video = report;
      if (report.type === "candidate-pair" && report.state === "succeeded" &&
          (report.nominated || report.selected) && typeof report.currentRoundTripTime === "number") {
        rtt = report.currentRoundTripTime * MS_PER_SECOND;
      }
    });
    if (!video) return;
    const current = {
      frames: Number(video.framesDecoded ?? 0),
      emitted: Number(video.jitterBufferEmittedCount ?? 0),
      jitter: Number(video.jitterBufferDelay ?? 0),
      decode: Number(video.totalDecodeTime ?? 0),
      processing: Number(video.totalProcessingDelay ?? -1),
    };
    const previous = this._previousStats;
    this._previousStats = current;
    if (!previous || current.frames <= previous.frames) return;
    const frames = current.frames - previous.frames;
    const emitted = Math.max(1, current.emitted - previous.emitted);
    const jitterBufferMs = Math.max(0, (current.jitter - previous.jitter) / emitted * MS_PER_SECOND);
    const decodeMs = Math.max(0, (current.decode - previous.decode) / frames * MS_PER_SECOND);
    const rxProcessingMs = current.processing >= 0 && previous.processing >= 0
      ? Math.max(0, (current.processing - previous.processing) / frames * MS_PER_SECOND)
      : jitterBufferMs + decodeMs;
    this._callbacks.onLatencyStats({ rxProcessingMs, jitterBufferMs, decodeMs, webrtcRttMs: rtt, fps: Number(video.framesPerSecond ?? 0) });
  }
}
