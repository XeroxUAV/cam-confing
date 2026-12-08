# دوربین مستقل XeroxUAV

[English](README.md)

این مخزن بخش دوربینِ شاخهٔ `feat/step-03-whep-web-player` پروژهٔ configurator را به‌صورت مستقل ارائه می‌کند؛ به MAVLink یا کنترلر پرواز وابسته نیست. صفحه فقط یک تصویر زنده، آدرس RTSP و تنظیمات کیفیت را نشان می‌دهد. جریان H.264 را هم‌زمان می‌توان از RTSP در VLC، FFmpeg یا کد پردازش تصویر دریافت کرد.

> **ایمنی تست:** اگر Pi روی پرنده نصب است، پیش از تست روی میز ملخ‌ها را از موتورها جدا کنید.

> **امنیت:** تنظیمات پیش‌فرض برای یک شبکهٔ محلی مورد اعتماد است. API، وب‌سوکت ایجنت و MediaMTX احراز هویت ندارند و ترافیک RTSP/HTTP رمزگذاری نشده است. آن‌ها را مستقیماً روی اینترنت یا شبکهٔ عمومی قرار ندهید؛ پورت‌های فایروال را به شبکهٔ مورد اعتماد محدود کنید.

## معماری و رفتار خودکار

```text
رزبری‌پای و دوربین USB                        سرور / لپ‌تاپ
┌──────────────────────────────┐          ┌────────────────────────────────┐
│ xerox-cam-agent              │◄── WS ──►│ xerox-cam-backend  :8080       │◄── مرورگر
│ تشخیص خودکار دوربین           │          │ وضعیت، آدرس و تنظیم کیفیت        │
│ GStreamer فقط هنگام تقاضا     │── RTSP ─►│ MediaMTX           :8554       │◄── VLC / FFmpeg / کد تیم
└──────────────────────────────┘          │                     :8889 WHEP │◄── تصویر مرورگر
                                         └────────────────────────────────┘
```

- ایجنت را یک بار روی Pi نصب کنید؛ با سرویس systemd بعد از روشن‌شدن Pi خودکار اجرا می‌شود. **در زمان آماده‌باش خود ایجنت فعال است، اما فرایند انکودر GStreamer اجرا نمی‌شود.**
- بازکردن صفحه یا بازکردن RTSP توسط یک دریافت‌کننده، استریم را به‌صورت تقاضامحور شروع می‌کند. ایجنت و مرورگر پس از تغییر کیفیت یا قطعی شبکه تلاش اتصال مجدد انجام می‌دهند؛ مشتریان RTSP مستقل نیز باید در صورت قطع، دوباره وصل شوند.
- هوک‌های `runOnDemand` و `runOnRead` در `configs/mediamtx.yml` باعث می‌شوند حتی وقتی صفحه بسته است، دریافت‌کنندهٔ RTSP دوربین را بیدار و تا زمان استفاده روشن نگه دارد. بعد از قطع آخرین دریافت‌کننده، معمولاً پس از حدود ۳ تا ۶ ثانیه مهلت، انکودر متوقف می‌شود.
- MediaMTX و بک‌اند همچنان باید روی سرور اجرا شوند؛ «خودکار» به معنی حذف این دو برنامه نیست. برای این هوک‌ها MediaMTX را از **ریشهٔ همین پروژه**، بعد از `uv sync` و با `uv` موجود در `PATH` اجرا کنید.

## ۱. آماده‌سازی سرور / لپ‌تاپ

پیش‌نیازها: Git، `uv`، Python 3.11 یا جدیدتر، و [MediaMTX](https://github.com/bluenviron/mediamtx/releases). دریافت و نصب اولیه به اینترنت نیاز دارد؛ اجرای عادی روی LAN می‌تواند آفلاین باشد. پیکربندی همراه پروژه با MediaMTX نسخهٔ `v1.21.3` تست شده است.

```bash
git clone https://github.com/XeroxUAV/cam-confing.git
cd cam-confing
uv sync --locked --no-dev
```

فایل اجرایی MediaMTX متناسب با سیستم‌عامل را دانلود و مثلاً در `bin/` قرار دهید. نمونهٔ ویندوز، داخل PowerShell و از ریشهٔ پروژه:

```powershell
New-Item -ItemType Directory -Force -Path .\bin | Out-Null
Invoke-WebRequest -Uri "https://github.com/bluenviron/mediamtx/releases/download/v1.21.3/mediamtx_v1.21.3_windows_amd64.zip" -OutFile .\bin\mediamtx.zip
Expand-Archive -Force .\bin\mediamtx.zip .\bin
```

دو ترمینال در ریشهٔ پروژه باز کنید:

```powershell
# ترمینال ۱: بک‌اند، صفحه و پاسخ‌گوی کشف شبکه
uv run --no-sync xerox-cam-backend
```

```powershell
# ترمینال ۲: MediaMTX، حتماً از ریشهٔ پروژه
.\bin\mediamtx.exe .\configs\mediamtx.yml
```

در Linux فرمان دوم مثلاً `./bin/mediamtx ./configs/mediamtx.yml` است. برای بررسی آدرس شبکهٔ سرور در ویندوز از `ipconfig` و در لینوکس از `ip -4 addr` استفاده کنید. روی سرور، مرورگر را با `http://localhost:8080` یا `http://<SERVER_IP>:8080` باز کنید. اگر روی چند کارت شبکه هستید، IP صحیح شبکهٔ مشترک Pi و تیم را انتخاب کنید.

### فایروال شبکهٔ محلی

برای حالت پیش‌فرض، TCPهای `8080`, `8554`, `8889` و در صورت نیاز `8888`؛ و UDPهای `14551`, `8000`, `8001`, `8189` باید در مسیرهای مربوط باز باشند. `8554` برای سیگنال RTSP، `8000/8001` برای رسانهٔ RTSP با UDP، `8889/8189` برای WHEP/WebRTC و `14551` برای کشف خودکار است. با TCP به‌عنوان انتقال RTSP نیز سیگنال همچنان از پورت TCP `8554` عبور می‌کند.

نمونهٔ ویندوز در PowerShell مدیر، فقط برای پروفایل Private و شبکهٔ محلی:

```powershell
New-NetFirewallRule -DisplayName "XeroxUAV Camera TCP" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8080,8554,8888,8889 -Profile Private -RemoteAddress LocalSubnet
New-NetFirewallRule -DisplayName "XeroxUAV Camera UDP" -Direction Inbound -Action Allow -Protocol UDP -LocalPort 14551,8000,8001,8189 -Profile Private -RemoteAddress LocalSubnet
```

در صورت متفاوت بودن توپولوژی یا پروفایل شبکه، قواعد را متناسب و محدود به شبکهٔ مورد اعتماد تنظیم کنید؛ ایزوله‌سازی شبکه جایگزین احراز هویت نیست.

## ۲. نصب یک‌باره روی Raspberry Pi

در مثال زیر نام کاربر `xerox` و مسیر `/home/xerox/projects/real_time_cam` است. اگر متفاوت‌اند، فایل سرویس را قبل از نصب اصلاح کنید.

```bash
sudo apt update
sudo apt install -y git v4l-utils gstreamer1.0-tools \
  gstreamer1.0-plugins-base gstreamer1.0-plugins-good \
  gstreamer1.0-plugins-bad gstreamer1.0-plugins-ugly gstreamer1.0-rtsp
# uv را نیز طبق راهنمای رسمی آن نصب کنید.
mkdir -p ~/projects
git clone https://github.com/XeroxUAV/cam-confing.git ~/projects/real_time_cam
cd ~/projects/real_time_cam
uv sync --locked --no-dev
v4l2-ctl --list-devices
gst-inspect-1.0 x264enc
gst-inspect-1.0 rtspclientsink
sudo usermod -aG video "$USER"
```

دوربین UVC/Arducam را به USB 3.0 وصل کنید. بعد از تغییر گروه، یک بار مجدداً وارد حساب شوید. برای تست اولیه، ایجنت را در همان ریشهٔ پروژه اجرا کنید:

```bash
uv run --no-sync xerox-cam-agent --gcs-host auto --device auto
```

ایجنت ابتدا با UDP broadcast سرور را پیدا می‌کند و در صورت عدم موفقیت، آدرس موجود در `/etc/mavlink-router/main.conf` را به‌عنوان fallback بررسی می‌کند. اگر broadcast در شبکه بسته است یا چند سرور پاسخ می‌دهند، به‌جای `auto` آدرس صریح بدهید:

```bash
uv run --no-sync xerox-cam-agent --gcs-host <SERVER_IP> --gcs-port 8080 --device auto
```

پس از تست، برای اجرای خودکار در بوت، مقدارهای `User`، `WorkingDirectory` و مسیر `ExecStart` را در فایل `configs/xerox-cam-agent.service` متناسب با Pi خودتان اصلاح کنید؛ اگر کشف خودکار کار نمی‌کند، همان‌جا `--gcs-host` را نیز صریح بگذارید. سپس:

```bash
sudo cp configs/xerox-cam-agent.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now xerox-cam-agent.service
sudo systemctl status xerox-cam-agent.service
journalctl -u xerox-cam-agent.service -f
```

از این پس برای هر بار اجرا به دستور دستی یا SSH نیاز نیست، به شرط آنکه ایجنت، سرور بک‌اند و MediaMTX در دسترس باشند.

## ۳. استفاده از تصویر توسط تیم

صفحه، آدرس کامل را نشان می‌دهد؛ شکل پیش‌فرض آن `rtsp://<SERVER_IP>:8554/cam` است. IP را از صفحه کپی کنید و با IP شبکهٔ مشترک چک کنید. اگر صفحه با `localhost` باز شود، برنامه تلاش می‌کند IP کارت شبکهٔ پیش‌فرض را حدس بزند؛ ممکن است روی سیستم چندشبکه‌ای اشتباه باشد. اگر IP مناسب یافت نشود، آدرس loopback نمایش داده و هشدار داده می‌شود. برای ثابت‌کردن آدرس، `[mediamtx].public_host` را در `configs/backend.toml` تنظیم کنید و بک‌اند را مجدداً اجرا کنید.

برای مثال، بدون باز نگه داشتن صفحه (به‌جای `<SERVER_IP>`، IP واقعی سرور را بگذارید):

```bash
ffplay -rtsp_transport tcp rtsp://<SERVER_IP>:8554/cam
```

برای اولین اتصال ممکن است روشن‌شدن دوربین چند ثانیه طول بکشد. با فعال بودن هوک‌های فایل MediaMTX، اتصال RTSP به‌تنهایی تقاضای استریم ایجاد می‌کند. MediaMTX را باید در ریشهٔ پروژه اجرا کرده باشید تا `uv run --no-sync xerox-cam-reader` را پیدا کند. هنگام تغییر پورت بک‌اند، قبل از شروع MediaMTX متغیر محیطی زیر را تنظیم کنید (مثال Linux):

```bash
XEROX_CAM_BACKEND_WS=ws://127.0.0.1:8081/ws/camera ./bin/mediamtx ./configs/mediamtx.yml
```

در PowerShell معادل آن `$env:XEROX_CAM_BACKEND_WS = "ws://127.0.0.1:8081/ws/camera"` است. این آدرس برای **هوک روی سرور** است، نه آدرسی که به تیم می‌دهید.

اگر نمی‌خواهید هوک‌های MediaMTX را استفاده کنید، یک مشتری می‌تواند با باز نگه داشتن WebSocket مسیر `/ws/camera` تقاضا را نگه دارد، یا به‌صورت صریح استریم را روشن کند:

```bash
# روشن نگه داشتن بدون صفحه یا هوک (تا زمان توقف صریح یا راه‌اندازی مجدد بک‌اند)
curl -X POST http://<SERVER_IP>:8080/api/camera/demand \
  -H 'Content-Type: application/json' -d '{"want_stream":true,"force":true}'
# توقف برای همهٔ بیننده‌ها
curl -X POST http://<SERVER_IP>:8080/api/camera/demand \
  -H 'Content-Type: application/json' -d '{"want_stream":false}'
```

دکمهٔ توقف صفحه و `want_stream:false` **برای همهٔ دریافت‌کنندگان** استریم را متوقف می‌کنند، نه فقط برای همان مرورگر. تا زمانی که دکمهٔ «شروع تصویر» را نزنید یا `want_stream:true` نفرستید، اتصال RTSP به‌تنهایی این توقف را لغو نمی‌کند.

## ۴. کیفیت و API

پنل «تنظیم کیفیت تصویر» سه پریست Eco، Balanced و HD و نیز کنترل دستی دارد:

| تنظیم | مقادیر پشتیبانی‌شده در برنامه |
|---|---|
| رزولوشن | `960x600`، `1920x1200` |
| نرخ فریم هدف | ۵ تا ۶۰ fps |
| بیت‌ریت هدف | ۳۰۰ تا ۱۲۰۰۰ kbps |
| انکودر | `software_x264` یا `hardware_v4l2` |
| انتقال RTSP | `udp` یا `tcp` |

این محدوده‌ها به معنی پشتیبانی همهٔ ترکیب‌ها توسط هر دوربین نیست؛ FPS واقعی به سنسور، USB و توان Pi بستگی دارد. برای Raspberry Pi 4 ترکیب `hardware_v4l2` با ارتفاع ۱۲۰۰ مجاز نیست؛ در `1920x1200` از `software_x264` استفاده کنید. تغییرات روی دیسک ذخیره و برای ایجنت متصل ارسال می‌شوند؛ هنگام اعمال، ارسال کوتاه‌مدت قطع و دوباره وصل می‌شود. چرخش صفحه فقط نمای مرورگر را تغییر می‌دهد، نه دادهٔ RTSP.

```bash
# وضعیت، کیفیت درخواستی و کیفیت تأییدشده توسط ایجنت
curl http://<SERVER_IP>:8080/api/camera/status
# آدرس RTSP، WHEP و قابلیت‌ها
curl http://<SERVER_IP>:8080/api/v1/config
# اعمال و ذخیرهٔ کیفیت
curl -X PUT http://<SERVER_IP>:8080/api/camera/config \
  -H 'Content-Type: application/json' \
  -d '{"resolution":"960x600","fps_hz":25,"bitrate_kbps":2500,"encoder_kind":"software_x264","rtsp_transport":"tcp"}'
```

مسیرهای قدیمی `GET/PUT /api/v1/config/stream` و `POST /api/v1/config/stream/reset` نیز با همان تنظیمات ذخیره‌شده و ایجنت هماهنگ‌اند. وضعیت زنده از `/ws/camera` پخش می‌شود. `active_config` در پاسخ وضعیت نشان می‌دهد ایجنت چه کیفیتی را گزارش کرده است؛ ممکن است موقتاً با `config` درخواستی تفاوت داشته باشد.

## ۵. تنظیمات، محدودیت‌ها و عیب‌یابی

- `configs/backend.toml` در اولین اجرای بک‌اند ایجاد و در Git نادیده گرفته می‌شود؛ نمونه در `configs/backend.example.toml` است. اگر `stream_path` یا پورت MediaMTX را عوض می‌کنید، مقادیر متناظر و نام مسیر در `configs/mediamtx.yml` را هم تغییر دهید. تنظیمات آدرس سرور رسانه برای ایجنت جدید از طریق WebSocket ارسال می‌شود؛ آرگومان‌های صریح ایجنت بر آن‌ها اولویت دارند.
- اگر ایجنت آفلاین است: سرویس Pi، ارتباط LAN، UDP `14551` یا `--gcs-host` صریح را بررسی کنید.
- اگر دوربین پیدا نمی‌شود: `v4l2-ctl --list-devices`، کابل، گروه `video` و گزینهٔ `--device auto` را بررسی کنید. خطاهای GStreamer و هشدار USB در صفحه نمایش داده می‌شوند.
- اگر RTSP کار می‌کند اما صفحه تصویر ندارد: MediaMTX، پورت‌های `8889` و `8189` و دسترسی ICE شبکه را بررسی کنید. HTTPS برای صفحه نیازمند WHEP با TLS و تنظیم مناسب پروکسی/MediaMTX است؛ پیکربندی پیش‌فرض HTTP مخصوص LAN است.
- اگر هوک RTSP اجرا نمی‌شود: MediaMTX را از ریشهٔ پروژه با `uv` در PATH اجرا کنید و لاگ آن را ببینید؛ پورت سفارشی بک‌اند را با `XEROX_CAM_BACKEND_WS` اعلام کنید.
- حالت `uv run xerox-cam-backend --demo` فقط وضعیت ایجنت را شبیه‌سازی می‌کند و **ویدیوی ساختگی تولید نمی‌کند**.

## توسعه و آزمون

```bash
uv sync --locked --dev
uv run ruff format --check .
uv run ruff check .
uv run ty check
uv run pytest
```

تست‌های JavaScript با Node.js در صورت نصب به‌صورت خودکار اجرا می‌شوند. ماژول‌های عیب‌یابی، کشف، ایجنت و کنترل دوربین از پروژهٔ configurator استخراج و با تنظیمات پایدار و استفادهٔ مستقل RTSP یکپارچه شده‌اند؛ بقیهٔ بخش‌های پروازی در این مخزن حضور ندارند.
