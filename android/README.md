# CouchStream Android Client

Kotlin client for [CouchStream](../README.md) — stream your PC to an Android
phone, tablet, or Android TV with WebRTC (video + audio) and inject gamepad /
keyboard input back to the host over a WebRTC DataChannel.

## Features

- **LAN discovery** — finds running CouchStream hosts via UDP broadcast (same
  protocol as the Python CLI client), with manual-IP fallback (Tailscale etc.)
- **PIN pairing** — `POST /api/pair` with the 6-digit PIN shown on the host
- **Low-latency video** — libwebrtc H.264/VP8 on a `SurfaceViewRenderer`
- **UDP-like input** — unordered, zero-retransmit DataChannel carrying:
  - physical gamepads (Bluetooth / OTG / TV pads) mapped to the host's
    16-bit button bitmask + dual sticks + analog triggers
  - an optional **on-screen virtual gamepad** for phones (left stick,
    A/B/X/Y, LT/RT, Start/Back)
- **ABR feedback** — 1 Hz `{t:"stats"}` (rtt/loss/fps via ping-pong + getStats)
  drives the host's adaptive bitrate controller
- **Android TV** — leanback launcher, D-pad navigation on the setup screen,
  gamepad input while streaming

## Build

Requires Android Studio (Hedgehog+) or Gradle 8.2 with the Android SDK 34:

```bash
cd android
# From Android Studio: Open -> this folder -> Run 'app'
# From the CLI (if you have the Android SDK installed):
gradle wrapper        # first time only (or use the included wrapper jar from Studio)
./gradlew assembleDebug
adb install app/build/outputs/apk/debug/app-debug.apk
```

The WebRTC engine is the prebuilt `io.getstream:stream-webrtc-android` artifact
(Google libwebrtc, no native build needed).

## Use

1. Start the host on your gaming PC (`python host.py` — see the main README).
   The host prints a 6-digit **PIN**.
2. Open CouchStream on the Android device (same LAN or Tailscale network).
3. Tap **Discover hosts** and pick your PC (or type its IP manually).
4. Enter the **PIN**, choose player slot (or Auto), tap **Connect**.
5. Grab a controller — or tap **Gamepad** for the on-screen controls — and play.

## Security note

The host uses a self-signed TLS certificate; this client trusts it explicitly
(`TrustSelfSigned.kt`) because CouchStream is designed for trusted home
networks (LAN / Tailscale). Do not use it over public Wi-Fi. The PIN pairing
token still authenticates the session itself.

## Wire protocol (must match couchstream/signaling.py + input_driver.py)

| Message | JSON |
|---|---|
| gamepad | `{"t":"gp","slot":1,"b":<bitmask>,"lx":0..1,"ly":..,"rx":..,"ry":..,"lt":0..1,"rt":0..1}` |
| keyboard | `{"t":"key","c":"KeyW","d":true}` |
| stats | `{"t":"stats","rtt":ms,"loss":pct,"jitter":ms,"fps":n}` |
| ping/pong | `{"t":"ping","ts":ms}` -> `{"t":"pong","ts":ms}` |
| ABR push (host->client) | `{"t":"abr","auto":true,"height":1080,"fps":60,"bitrate_kbps":12000}` |

Button bitmask: `0=A 1=B 2=X 3=Y 4=LB 5=RB 6=LT 7=RT 8=Back 9=Start 10=L3 11=R3 12=Up 13=Down 14=Left 15=Right`
