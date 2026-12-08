// @ts-check
/** Small, text-only DOM adapter for the single camera viewport. */

export class PlayerUiView {
  /** @param {Record<string, HTMLElement>} elements */
  constructor(elements) { this.el = elements; }

  /** @param {string} state @param {string} label */
  setBadge(state, label) {
    this.el.badge.dataset.state = state;
    const text = this.el.badge.querySelector("span");
    if (text) text.textContent = label;
  }

  /** @param {string} title @param {string} detail */
  showPlaceholder(title, detail) {
    this.el.placeholder.hidden = false;
    this.el.placeholderTitle.textContent = title;
    this.el.placeholderDetail.textContent = detail;
  }

  showVideo() { this.el.placeholder.hidden = true; }

  /** @param {MediaStream} stream */
  attachStream(stream) {
    const video = /** @type {HTMLVideoElement} */ (this.el.video);
    video.srcObject = stream;
    video.muted = true;
    video.playsInline = true;
    void video.play().catch(() => {
      this.showPlaceholder("پخش خودکار مسدود شد", "برای شروع پخش، روی تصویر کلیک کنید.");
    });
  }

  clearVideo() {
    const video = /** @type {HTMLVideoElement} */ (this.el.video);
    video.srcObject = null;
    this.el.resolution.textContent = "—";
  }

  refreshResolution() {
    const video = /** @type {HTMLVideoElement} */ (this.el.video);
    if (video.videoWidth && video.videoHeight) {
      this.el.resolution.textContent = `${video.videoWidth}×${video.videoHeight}`;
    }
  }

  /** @param {any} diagnostic @param {string | null | undefined} usbWarning */
  renderDiagnostic(diagnostic, usbWarning) {
    this.el.diagnostic.hidden = !diagnostic && !usbWarning;
    this.el.diagnosticTitle.textContent = diagnostic?.title_fa || usbWarning || "";
    this.el.diagnosticFix.textContent = diagnostic?.fix_fa ||
      (usbWarning ? "برای اتصال پایدارتر از پورت آبی USB 3.0 استفاده کنید." : "");
    this.el.diagnosticDetail.textContent = diagnostic?.raw_detail || "";
  }
}
