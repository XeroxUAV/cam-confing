// @ts-check
/** Single-camera page: automatic on-demand playback, RTSP sharing and live quality. */
import { fetchBackendBootstrap, setCameraDemand, updateCameraConfig } from "./api-client.js";
import { PlayerState, resolveWhepUrl } from "./constants.js";
import { VideoRotationController } from "./rotation.js";
import { PlayerUiView } from "./ui-view.js";
import { WhepPlayerClient } from "./whep-client.js";

const RECONNECT_MS = 2500;
const STREAM_SETTLE_MS = 350;
const HANDSHAKE_TIMEOUT_MS = 12000;
const PRESETS = Object.freeze({
  eco: { resolution: "960x600", fps_hz: 15, bitrate_kbps: 900, encoder_kind: "software_x264", rtsp_transport: "udp" },
  balanced: { resolution: "960x600", fps_hz: 30, bitrate_kbps: 2000, encoder_kind: "software_x264", rtsp_transport: "udp" },
  hd: { resolution: "1920x1200", fps_hz: 30, bitrate_kbps: 4000, encoder_kind: "software_x264", rtsp_transport: "udp" },
});

/** @param {string} id @returns {any} */
function element(id) {
  const node = document.getElementById(id);
  if (!node) throw new Error(`Missing UI element: ${id}`);
  return node;
}

/** @param {import("./api-client.js").StreamConfigInfo | null | undefined} c */
function configKey(c) {
  return c ? [c.resolution, c.fps_hz, c.bitrate_kbps, c.encoder_kind, c.rtsp_transport || "udp"].join("|") : "";
}

/** @param {any} status */
function playbackEligible(status) {
  if (!status || !status.operator_wants_stream) return false;
  // Preserve playback of an independently published RTSP feed even without a Pi agent.
  if (!status.agent_online) return true;
  return status.should_stream && status.stream_state === "streaming" &&
    (!status.active_config || configKey(status.active_config) === configKey(status.config));
}

async function bootstrapPlayerApp() {
  const el = {
    video: element("live-video"), stage: element("video-stage"), badge: element("connection-badge"),
    placeholder: element("video-placeholder"), placeholderTitle: element("placeholder-title"),
    placeholderDetail: element("placeholder-detail"), resolution: element("resolution-pill"),
    status: element("status-banner"), metrics: element("metrics"), demand: element("demand-btn"),
    diagnostic: element("diagnostic"), diagnosticTitle: element("diagnostic-title"),
    diagnosticFix: element("diagnostic-fix"), diagnosticDetail: element("diagnostic-detail"),
    rtsp: element("rtsp-address"), addressHint: element("address-hint"), copy: element("copy-btn"),
    fullscreen: element("fullscreen-btn"), rotate: element("rotate-btn"), rotateValue: element("rotate-value"), summary: element("quality-summary"),
    form: element("quality-form"), resInput: element("quality-resolution"), fpsInput: element("quality-fps"),
    bitrateInput: element("quality-bitrate"), encoderInput: element("quality-encoder"),
    transportInput: element("quality-transport"), apply: element("apply-btn"), qualityMsg: element("quality-message"),
  };
  const view = new PlayerUiView(el);
  const rotation = new VideoRotationController({ videoEl: el.video, stageEl: el.stage, buttonEl: el.rotate, valueEl: el.rotateValue, label: "چرخش تصویر" });
  /** @type {any} */ let camera = null;
  /** @type {string} */ let playerState = PlayerState.IDLE;
  let playerMessage = "";
  /** @type {import("./whep-client.js").WebRtcLatencySample | null} */ let latency = null;
  let socket = /** @type {WebSocket | null} */ (null);
  let socketTimer = /** @type {number | null} */ (null);
  let playTimer = /** @type {number | null} */ (null);
  let watchdog = /** @type {number | null} */ (null);
  let currentPlayKey = "";
  let formDirty = false;
  let applying = false;
  let stopped = false;
  let whepUrl = resolveWhepUrl(window.location, null);
  let attemptId = 0;

  function clearWatchdog() {
    if (watchdog !== null) globalThis.clearTimeout(watchdog);
    watchdog = null;
  }
  function cancelPlayTimer() {
    if (playTimer !== null) globalThis.clearTimeout(playTimer);
    playTimer = null;
  }
  function stopPlayer() {
    attemptId += 1;
    cancelPlayTimer();
    clearWatchdog();
    void player.closeSessionSilently();
    playerState = PlayerState.IDLE;
    view.clearVideo();
  }
  /** @param {number} delay */
  function schedulePlayback(delay) {
    if (stopped || !playbackEligible(camera) || playTimer !== null ||
        playerState === PlayerState.CONNECTING || playerState === PlayerState.LIVE) return;
    playTimer = globalThis.setTimeout(() => {
      playTimer = null;
      if (!playbackEligible(camera)) return;
      const thisAttempt = ++attemptId;
      void player.connect(whepUrl);
      clearWatchdog();
      watchdog = globalThis.setTimeout(() => {
        if (thisAttempt !== attemptId || playerState !== PlayerState.CONNECTING) return;
        stopPlayer();
        playerState = PlayerState.ERROR;
        playerMessage = "زمان اتصال تصویر تمام شد؛ شبکه و MediaMTX را بررسی کنید.";
        render();
        schedulePlayback(RECONNECT_MS);
      }, HANDSHAKE_TIMEOUT_MS);
    }, delay);
  }

  const player = new WhepPlayerClient({
    onStateChange: (state, message) => {
      playerState = state;
      playerMessage = message;
      if (state === PlayerState.LIVE) clearWatchdog();
      if (state === PlayerState.ERROR) { clearWatchdog(); schedulePlayback(RECONNECT_MS); }
      render();
    },
    onMediaStream: (stream) => view.attachStream(stream),
    onLatencyStats: (sample) => { latency = sample; renderMetrics(); },
  });

  function renderMetrics() {
    if (!camera?.agent_online && !latency) { el.metrics.textContent = ""; return; }
    const parts = [];
    if (typeof camera?.cpu_percent === "number") parts.push(`Pi CPU ${camera.cpu_percent.toFixed(0)}%`);
    if (typeof camera?.cpu_temp_celsius === "number") parts.push(`${camera.cpu_temp_celsius.toFixed(0)}°C`);
    if (typeof camera?.pi_rtt_ms === "number") parts.push(`Pi RTT ${camera.pi_rtt_ms.toFixed(0)} ms`);
    if (latency) parts.push(`RX ${latency.rxProcessingMs.toFixed(0)} ms`);
    el.metrics.textContent = parts.join("  ·  ");
  }

  function render() {
    el.demand.disabled = !camera;
    el.demand.textContent = camera?.operator_wants_stream === false ? "شروع تصویر" : "توقف تصویر";
    view.renderDiagnostic(camera?.diagnostic, camera?.usb_warning);
    renderMetrics();
    if (playerState === PlayerState.LIVE) {
      view.setBadge("live", "پخش زنده");
      view.showVideo();
      el.status.textContent = camera?.agent_online ? "تصویر زنده از دوربین دریافت می‌شود." : "تصویر از سرور رسانه دریافت می‌شود؛ ایجنت متصل نیست.";
      return;
    }
    if (!camera) {
      view.setBadge("connecting", "در حال اتصال");
      view.showPlaceholder("در انتظار تصویر دوربین", "در حال برقراری ارتباط با سرور دوربین...");
      el.status.textContent = "در حال دریافت وضعیت سرور دوربین...";
    } else if (!camera.operator_wants_stream) {
      view.setBadge("idle", "متوقف شده");
      view.showPlaceholder("پخش تصویر متوقف است", "برای شروع دوباره، دکمهٔ شروع تصویر را بزنید.");
      el.status.textContent = "ارسال تصویر به درخواست کاربر متوقف است.";
    } else if (!camera.agent_online) {
      view.setBadge("idle", "ایجنت آفلاین");
      view.showPlaceholder("در انتظار اتصال دوربین", "ایجنت را روی رزبری‌پای و MediaMTX را روی سرور اجرا کنید.");
      el.status.textContent = "ایجنت دوربین متصل نیست؛ اتصال به تصویر موجود نیز بررسی می‌شود.";
    } else if (camera.stream_state === "error") {
      view.setBadge("error", "خطای دوربین");
      view.showPlaceholder("دوربین آماده نیست", camera.diagnostic?.title_fa || "اتصال دوربین و سرور رسانه را بررسی کنید.");
      el.status.textContent = "ارسال تصویر با خطا مواجه شد.";
    } else if (playerState === PlayerState.ERROR) {
      view.setBadge("error", "در تلاش مجدد");
      view.showPlaceholder("اتصال تصویر برقرار نشد", playerMessage);
      el.status.textContent = playerMessage;
    } else {
      view.setBadge("connecting", "در حال اتصال");
      view.showPlaceholder("در حال آماده‌سازی تصویر", "دوربین به‌صورت خودکار راه‌اندازی می‌شود.");
      el.status.textContent = camera.stream_state === "streaming" ? "در حال دریافت تصویر از سرور رسانه..." : "در حال راه‌اندازی دوربین...";
    }
  }

  /** @param {import("./api-client.js").StreamConfigInfo} config */
  function fillForm(config) {
    el.resInput.value = config.resolution;
    el.fpsInput.value = String(config.fps_hz);
    el.bitrateInput.value = String(config.bitrate_kbps);
    el.encoderInput.value = config.encoder_kind;
    el.transportInput.value = config.rtsp_transport || "udp";
  }

  /** @param {any} status */
  function acceptCameraStatus(status) {
    camera = status;
    const config = status.config;
    if (config) {
      el.summary.textContent = `${config.resolution.replace("x", "×")} · ${config.fps_hz} fps · ${(config.rtsp_transport || "udp").toUpperCase()}`;
      if (!formDirty && !applying) fillForm(config);
    }
    const nextKey = playbackEligible(status) ?
      (status.agent_online ? `agent:${configKey(config)}` : "manual") : "";
    if (nextKey !== currentPlayKey) {
      stopPlayer();
      currentPlayKey = nextKey;
    }
    render();
    if (nextKey) schedulePlayback(STREAM_SETTLE_MS);
  }

  function openSocket() {
    if (stopped) return;
    const scheme = window.location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${scheme}//${window.location.host}/ws/camera`);
    socket = ws;
    ws.addEventListener("message", (event) => {
      try { acceptCameraStatus(JSON.parse(String(event.data))); } catch { /* Ignore malformed frames. */ }
    });
    ws.addEventListener("close", () => {
      if (socket !== ws) return;
      socket = null;
      camera = null;
      currentPlayKey = "";
      stopPlayer();
      render();
      if (!stopped) socketTimer = globalThis.setTimeout(openSocket, RECONNECT_MS);
    });
    ws.addEventListener("error", () => ws.close());
  }

  async function submitQuality() {
    if (applying || !el.form.reportValidity()) return;
    if (el.resInput.value === "1920x1200" && el.encoderInput.value === "hardware_v4l2") {
      el.qualityMsg.dataset.error = "true";
      el.qualityMsg.textContent = "برای 1920×1200 روی Raspberry Pi 4 از انکودر نرم‌افزاری استفاده کنید.";
      return;
    }
    applying = true;
    el.apply.disabled = true;
    const cfg = {
      resolution: el.resInput.value, fps_hz: Number(el.fpsInput.value),
      bitrate_kbps: Number(el.bitrateInput.value), encoder_kind: el.encoderInput.value,
      rtsp_transport: el.transportInput.value,
    };
    try {
      const result = await updateCameraConfig(cfg);
      formDirty = false;
      el.qualityMsg.dataset.error = "false";
      el.qualityMsg.textContent = "تنظیمات ذخیره شد و روی دوربین اعمال می‌شود.";
      acceptCameraStatus(result);
    } catch (error) {
      el.qualityMsg.dataset.error = "true";
      el.qualityMsg.textContent = error instanceof Error ? error.message : "ذخیره تنظیمات انجام نشد.";
    } finally {
      applying = false;
      el.apply.disabled = false;
    }
  }

  el.form.addEventListener("input", () => { formDirty = true; });
  el.form.addEventListener("change", () => { formDirty = true; });
  el.form.addEventListener("submit", (event) => { event.preventDefault(); void submitQuality(); });
  document.querySelectorAll("[data-preset]").forEach((button) => {
    button.addEventListener("click", () => {
      const preset = PRESETS[/** @type {keyof typeof PRESETS} */ (button.getAttribute("data-preset"))];
      if (!preset || applying) return;
      fillForm(preset);
      formDirty = true;
      void submitQuality();
    });
  });
  el.demand.addEventListener("click", async () => {
    if (!camera) return;
    el.demand.disabled = true;
    try { acceptCameraStatus(await setCameraDemand(!camera.operator_wants_stream)); }
    catch { el.status.textContent = "تغییر وضعیت دوربین ممکن نشد؛ اتصال به سرور را بررسی کنید."; }
    finally { el.demand.disabled = false; }
  });
  el.fullscreen.addEventListener("click", () => {
    const action = document.fullscreenElement ? document.exitFullscreen() : el.stage.requestFullscreen();
    void action.catch(() => { el.status.textContent = "تمام‌صفحه در این مرورگر در دسترس نیست."; });
  });
  el.rotate.addEventListener("click", () => rotation.cycleRotation());
  el.video.addEventListener("loadedmetadata", () => { view.refreshResolution(); rotation.refresh(); });
  el.video.addEventListener("resize", () => { view.refreshResolution(); rotation.refresh(); });
  window.addEventListener("resize", () => rotation.refresh());
  document.addEventListener("fullscreenchange", () => rotation.refresh());
  el.stage.addEventListener("click", () => {
    if (el.video.srcObject) void el.video.play().then(() => { if (playerState === PlayerState.LIVE) view.showVideo(); }).catch(() => {});
  });
  el.copy.addEventListener("click", async () => {
    const address = el.rtsp.textContent || "";
    try {
      if (navigator.clipboard && window.isSecureContext) await navigator.clipboard.writeText(address);
      else {
        const input = document.createElement("textarea");
        input.value = address; input.style.position = "fixed"; input.style.opacity = "0";
        document.body.appendChild(input); input.select();
        const copied = document.execCommand("copy"); input.remove();
        if (!copied) throw new Error("copy failed");
      }
      el.copy.textContent = "کپی شد";
      globalThis.setTimeout(() => { el.copy.textContent = "کپی آدرس"; }, 1800);
    } catch { el.addressHint.hidden = false; el.addressHint.textContent = "کپی خودکار ممکن نشد؛ آدرس را دستی انتخاب و کپی کنید."; }
  });
  window.addEventListener("beforeunload", () => {
    stopped = true;
    if (socketTimer !== null) globalThis.clearTimeout(socketTimer);
    if (socket) socket.close();
    stopPlayer();
  });

  const bootstrap = await fetchBackendBootstrap();
  if (bootstrap) {
    fillForm(bootstrap.stream);
    whepUrl = resolveWhepUrl(window.location, bootstrap.mediamtx);
    const address = bootstrap.mediamtx.rtsp_url;
    if (address) { el.rtsp.textContent = address; el.copy.disabled = false; }
    if (bootstrap.mediamtx.rtsp_is_loopback) {
      el.addressHint.hidden = false;
      el.addressHint.textContent = "این آدرس فقط روی همین دستگاه کار می‌کند. برای اشتراک، public_host را روی IP شبکه تنظیم کنید.";
    }
  } else {
    el.rtsp.textContent = "آدرس در دسترس نیست";
    el.addressHint.hidden = false;
    el.addressHint.textContent = "اتصال به بک‌اند برقرار نشد؛ سرویس دوربین را اجرا کنید.";
  }
  render();
  openSocket();
}

void bootstrapPlayerApp();
