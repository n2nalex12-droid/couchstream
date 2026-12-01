# 🎮 CouchStream — Self-Hosted 2-Player Cloud Gaming

Private, encrypted, low-latency game streaming you fully control. Host on your own **Windows** or **Bazzite Linux** PC, play from any laptop or **Android phone** — over same Wi-Fi (LAN) or the internet via **Tailscale** (works behind CGNAT, no port forwarding, tuned for 5–10 Mbps Indian home upload).

- 🔒 **End-to-end encrypted** — HTTPS signaling + WebRTC DTLS-SRTP media + 6-digit PIN pairing
- 🎮 **2 players simultaneously** — two virtual Xbox 360 controllers + keyboard/mouse injection on the host
- 📱 **Android support (two ways)** — zero-install browser client in Chrome, **or the native Kotlin app** in `android/` (libwebrtc, on-screen gamepad, Android TV support)
- 🚀 **Zero-install client** — it's just a web page (Chrome / Edge / Brave), no app download needed
- 📶 **Adaptive bitrate (ABR)** — auto-switches 480p→1080p60 based on live RTT/loss/jitter
- 🪟 **Chromeless app mode** — launcher scripts open a clean fullscreen window (desktop)

---

## 📖 Table of Contents

1. [How It Works](#-how-it-works)
2. [Requirements](#-requirements)
3. [First-Time Install (5 minutes)](#-first-time-install-5-minutes)
4. [Host a Game](#-host-a-game)
5. [Join & Play](#-join--play)
   - [From a Desktop Browser](#-from-a-desktop-browser)
   - [📱 From an Android Phone](#-from-an-android-phone)
   - [🤖 Native Android App](#-native-android-app)
   - [From the Launcher Script](#-from-the-launcher-script)
6. [Internet Play with Tailscale (CGNAT / No Port Forwarding)](#-internet-play-with-tailscale-cgnat--no-port-forwarding)
7. [2-Player Scenarios](#-2-player-scenarios)
8. [Adaptive Quality Profiles](#-adaptive-quality-profiles)
9. [Headless Diagnostic Client](#-headless-diagnostic-client)
10. [Running Tests](#-running-tests)
11. [Project Structure](#-project-structure)
12. [Troubleshooting](#-troubleshooting)
13. [Security Model](#-security-model)
14. [License](#-license)

---

## 🔧 How It Works

```
┌────────────────────────────┐                ┌──────────────────────────────┐
│  HOST (your gaming PC)    │                │  PLAYER (any device)          │
│  Windows 10/11 | Bazzite   │   WebRTC       │  Laptop: Chrome/Edge/Brave    │
│                            │ ◄────────────► │  Android: Chrome (touch pad) │
│  • Captures screen + audio │  DTLS-SRTP     │  or app window via launcher   │
│  • Injects 2x virtual      │  (encrypted,   │                              │
│    Xbox 360 controllers    │   low latency) │                              │
│    + keyboard + mouse      │                │  • Gamepad API (BT/USB pads) │
│  • HTTPS signaling + PIN   │ ◄────────────► │  • On-screen touch gamepad    │
│  • Adaptive bitrate engine │  DataChannel   │  • Keyboard/mouse + Pointer   │
└────────────────────────────┘  (inputs)     │    Lock (desktop)             │
                                             └──────────────────────────────┘
```

1. **Signaling**: the host runs an HTTPS server (auto-generated self-signed TLS cert) with a 6-digit PIN. Players pair, receive an HMAC-signed session token, then negotiate a direct WebRTC connection.
2. **Media**: screen + system audio stream over DTLS-SRTP encrypted RTP. The ABR engine tunes resolution/FPS/bitrate live from player telemetry (RTT, packet loss, jitter).
3. **Input**: controllers/keyboard/mouse events flow over an unordered low-latency DataChannel and are injected on the host as **2 virtual Xbox 360 gamepads** (ViGEmBus on Windows / `/dev/uinput` on Linux) plus virtual keyboard & mouse.

## ✅ Requirements

| | Details |
| :--- | :--- |
| **Host OS** | Windows 10/11 or Bazzite Linux (any X11/Wayland distro works) |
| **Python** | 3.9+ (3.10–3.13 recommended) |
| **Player devices** | Any laptop with Chrome/Edge/Brave, Android 8+ with Chrome, or the native Android app (Android 8+ / Android TV) |
| **For virtual gamepads on Windows** | [ViGEmBus driver](https://github.com/nefarius/ViGEmBus/releases) (install once) |
| **For internet play** | [Tailscale](https://tailscale.com) on both PCs (free) |
| **Network** | Same Wi-Fi/LAN, or any internet link ≥ ~2 Mbps (profiles adapt) |

## 🚀 First-Time Install (5 minutes)

### Windows
1. Install **Python 3.10+** from [python.org](https://www.python.org/downloads/) — check **"Add Python to PATH"** during install.
2. Double-click `scripts\setup_windows.bat`.
3. *(Optional, for 2-player virtual Xbox controllers)* Install the **ViGEmBus** driver once, then reboot.

### Bazzite Linux / other distros
Open a Terminal in the extracted folder and run:
```bash
chmod +x scripts/*.sh host.py client.py
./scripts/setup_bazzite.sh
```
The script creates an isolated `.venv` (no `rpm-ostree` layering needed on immutable Bazzite), installs dependencies, sets up `/dev/uinput` permissions for the 2 virtual gamepads, and opens firewalld ports 8443/tcp + 8444/udp.

> **Log out and back in once** if this was your first time joining the `input` group.

## 🎥 Host a Game

- **Windows:** double-click `scripts\start_host_windows.bat`
- **Bazzite/Linux:** run `./scripts/start_host_bazzite.sh`

The terminal shows a banner with:
- the **6-digit pairing PIN** (auto-generated each run, or fixed with `--pin 123456`)
- the **Same Wi-Fi / LAN URL** — `https://192.168.x.x:8443`
- the **Tailscale URL** — `https://100.x.y.z:8443` (if Tailscale is running)
- active video/audio/input backends

Useful host options:
```bash
python3 host.py --port 8443          # HTTPS port
python3 host.py --pin 123456         # fixed 6-digit PIN
python3 host.py --profile balanced   # start quality profile
python3 host.py --test-source        # synthetic test video/tone (no capture)
python3 host.py --mock-input         # log inputs without injecting them
python3 host.py --log-level info     # debug logging
```

Start your game (full-screen works best), share the URL + PIN with your friend.

## 🕹️ Join & Play

### From a Desktop Browser
1. Open Chrome, Edge, or Brave → go to the **host URL** (`https://<lan-or-tailscale-ip>:8443`).
2. Accept the one-time **self-signed certificate warning** (Advanced → Proceed). It's your own host's cert — see [Security Model](#-security-model).
3. Enter the **6-digit PIN**, pick a **Controller Slot** (Auto is fine; choose *Player 2* if the host plays Player 1 locally), click **Pair & Play**.
4. Click the video once to **capture keyboard & mouse** (ESC releases). Plug in USB/Bluetooth controllers anytime — up to 2.

### 📱 From an Android Phone
1. Connect to the **same Wi-Fi** as the host (or open the Tailscale URL while the Tailscale app is on).
2. Open **Chrome** → go to the host URL → accept the certificate warning (`Advanced → Proceed anyway`).
3. Enter your name + the 6-digit PIN → **Pair & Play**.
4. The **on-screen virtual gamepad** appears automatically:
   - **Left thumb** → left stick / D-pad
   - **Right thumb** → ABXY face buttons + right stick
   - Top row → LT/LB, Back/Start, RB/RT
5. Tap **Fullscreen** — the view locks to **landscape** for the best experience.
6. **Bluetooth controllers work too**: pair your Xbox/PS/generic pad with the phone in Android Bluetooth settings, press any button, and it replaces the on-screen pad automatically.
7. Tip: use Chrome's ⋮ menu → **Add to Home screen** for one-tap launch next time.

> On-screen controls can be toggled any time with the **🎮 Controls** button in the top bar.

### 🤖 Native Android App

For a real app experience (faster input path, TV support, no browser needed), build the bundled Kotlin client:

1. Open the `android/` folder in **Android Studio** → **Run ▶** (or `./gradlew assembleDebug` with SDK 34 installed). The WebRTC engine comes prebuilt via `io.getstream:stream-webrtc-android`.
2. Install the APK on your phone / Android TV (`adb install app/build/outputs/apk/debug/app-debug.apk`).
3. In the app: **Discover hosts** (UDP broadcast, same as the PC client) or type the host IP (works over **Tailscale** — just install the Tailscale app and enter the `100.x.y.z` address).
4. Enter the **6-digit PIN** shown on the host terminal → **Connect**.
5. Controls:
   - Physical Bluetooth/OTG gamepads are picked up automatically (full 16-button bitmask + analog sticks/triggers).
   - On phones, tap **Gamepad** for the on-screen stick + A/B/X/Y + LT/RT overlay.
   - On Android TV, the remote/D-pad works on the setup screen; gamepads drive the game.

See [`android/README.md`](android/README.md) for details and the wire-protocol reference.

### From the Launcher Script
- **Windows:** `scripts\start_client_windows.bat`
- **Bazzite/Linux:** `./scripts/start_client_bazzite.sh`

The launcher auto-discovers LAN hosts (UDP broadcast), lets you pick one, and opens a chromeless **app window** (`--app` mode) that skips the certificate warning.

## 🌍 Internet Play with Tailscale (CGNAT / No Port Forwarding)

Indian home broadband typically sits behind **CGNAT** — you can't port-forward. Tailscale solves this with a free private WireGuard mesh:

1. Install Tailscale on the **host** and sign in.
2. Install Tailscale on the player device and sign in:
   - same account (your own devices), or
   - share the host PC with your friend's Tailscale account, or
   - friend joins your tailnet via invite link.
3. On Android, install the **Tailscale app**, sign in, then open `https://100.x.y.z:8443` in Chrome — same flow as LAN.

No router settings, no port forwarding, no public IP. Traffic is end-to-end encrypted (WireGuard + DTLS-SRTP on top).

## 👥 2-Player Scenarios

| Scenario | How it works |
| :--- | :--- |
| Host plays locally, one remote friend | Friend picks **Player 2** slot; host uses their own controller as Player 1 |
| Two remote players | Both pick **Auto** — they get Player 1 & Player 2 slots in join order |
| One remote player with 2 controllers | Player 1 & Player 2 slots are driven by their two connected pads |

Pairings that never connect (closed tab, typo) free their slot automatically after ~30 seconds — the host never gets stuck at "2/2 players".

## 📶 Adaptive Quality Profiles

Tuned for weak links. ABR starts at `low` and steps up after sustained clean stats, or drops fast on congestion (≥2% loss / ≥95ms RTT / ≥30ms jitter).

| Profile | Resolution & FPS | Target Bitrate | Best For |
| :--- | :--- | :--- | :--- |
| `ultra_low` | 854×480 @ 30fps | 1.2 Mbps | Congested 4G / weak Wi-Fi |
| `low` (default start) | 1280×720 @ 30fps | 2.5 Mbps | 5 Mbps Indian home upload |
| `balanced` | 1280×720 @ 60fps | 4.5 Mbps | 6–8 Mbps upload |
| `high` | 1920×1080 @ 60fps | 7.5 Mbps | 10 Mbps upload |
| `lan_max` | 1920×1080 @ 60fps | 12.0 Mbps | Same Wi-Fi / Ethernet LAN |

Players can lock any profile (or `auto`) from the quality dropdown in the top bar.

## 🩺 Headless Diagnostic Client

Verify a host end-to-end from the command line (pairs, connects WebRTC, receives frames, sends inputs, prints stats):

```bash
python3 client.py --headless --host 192.168.1.20 --pin 123456 --duration 5
```

## 🧪 Running Tests

```bash
python3 -m unittest discover -s tests -v
```

The suite covers: TLS cert generation/reuse, PIN lockout + HMAC tokens, ABR step-down/up with hysteresis, 2-player slot isolation, browser-key→Linux evdev mapping, stale-slot pruning, and a full end-to-end test (HTTPS host + **two concurrent encrypted WebRTC players** + live video/audio + input injection + ABR congestion reaction).

## 📁 Project Structure

```
couchstream/
├── host.py                    # Host entrypoint (start here)
├── client.py                  # Player launcher + headless WebRTC diagnostics
├── couchstream/
│   ├── config.py              # Quality profiles & constants
│   ├── capture.py             # Screen & audio capture tracks (threaded, non-blocking)
│   ├── abr.py                 # Adaptive bitrate engine
│   ├── security.py            # TLS cert gen, PIN pairing, HMAC session tokens
│   ├── signaling.py           # FastAPI HTTPS server + WebRTC session manager
│   ├── input_driver.py        # Virtual gamepads/KB/mouse (Windows + Linux + mock)
│   ├── network.py             # LAN IP / Tailscale detection, UDP discovery
│   └── web_client/            # Zero-install browser client (works on Android)
│       ├── index.html
│       ├── app.js             # WebRTC, Gamepad API, on-screen touch gamepad
│       └── style.css
├── scripts/                   # One-click setup/launch/push for Windows & Bazzite
├── android/                   # Native Android/TV client (Kotlin + libwebrtc)
│   └── app/src/main/java/com/couchstream/client/   # discovery, signaling, WebRTC, gamepad, touch overlay
├── tests/                     # Unit + full E2E test suite
├── requirements.txt           # Core dependencies (Linux uses requirements-linux.txt)
└── README.md
```

## 🛠️ Troubleshooting

| Problem | Fix |
| :--- | :--- |
| **Certificate warning in browser** | Expected once per host cert — click *Advanced → Proceed*. The banner shows the cert's SHA-256 fingerprint to verify you're on your own host. |
| **Black screen after pairing** | Tap/click the video once (autoplay of audible video sometimes needs one gesture). Still nothing → see next row. |
| **"Connection failed" / no video** | Ensure the host terminal is still running and the URL is LAN/Tailscale (not `127.0.0.1` from another device). On weak links, ABR will drop to 480p — give it a few seconds. |
| **"Host is full (2/2)"** | Stale pairings auto-clear after ~30s; or restart the host. |
| **Wrong PIN attempts** | 5 wrong attempts lock that IP for 5 minutes (anti-brute-force). |
| **Controller not detected** | Connect/pair it, then **press any button** (browsers only expose pads after input). On the host, check the banner's Input backend; on Windows install ViGEmBus; on Linux run `./scripts/setup_bazzite.sh`. |
| **On-screen controls missing (Android)** | Tap the **🎮 Controls** button in the top bar (browser client), or the **Gamepad** button in the app. |
| **Android app: "No hosts found"** | Some Wi-Fi APs block UDP broadcast (AP isolation) — type the host IP manually instead. Over Tailscale, enter the host's `100.x.y.z` address. |
| **No game audio on Linux host** | Requires `ffmpeg` + PulseAudio/PipeWire (`pactl`); check the banner's Audio backend. Bazzite includes both by default. |
| **Keyboard not working on host** | Desktop client: click the video once to capture keyboard/mouse. Linux host needs the `input` group udev rule from setup (re-login after). |
| **Tailscale URL not shown** | Start Tailscale on the host, or check `tailscale ip -4` works in a terminal. |
| **Port 8443 already in use** | Run with `--port 8444` (or any free port) and share the matching URL. |

## 🔐 Security Model

- **Transport**: HTTPS (TLS 1.2+, auto-generated 2048-bit RSA self-signed cert, regenerated if expired) for signaling; **DTLS-SRTP** for all media; inputs ride the encrypted SCTP DataChannel.
- **Pairing**: 6-digit PIN (constant-time comparison), max 5 attempts per IP then 5-minute lockout.
- **Sessions**: HMAC-SHA256 signed tokens, 12-hour expiry, revoked on disconnect.
- **Exposure**: the host binds `0.0.0.0:8443` — keep it on your LAN/Tailscale. Don't port-forward it to the public internet.

## 📄 License

MIT — see [LICENSE](LICENSE).
