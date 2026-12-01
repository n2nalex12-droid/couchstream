#!/usr/bin/env python3
"""CouchStream Client — App-Mode Browser Launcher (Windows & Bazzite) + Headless Native WebRTC Client."""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import subprocess
import sys
import webbrowser
from typing import Optional

from couchstream.config import DEFAULT_HTTPS_PORT
from couchstream.network import discover_lan_hosts


def _launch_app_window(url: str) -> bool:
    """Open the client in a clean chromeless browser app window (best UX for gaming)."""
    candidates = [
        "google-chrome",
        "chromium",
        "chromium-browser",
        "brave-browser",
        "microsoft-edge",
        "msedge",
        "chrome",
    ]
    for exe in candidates:
        path = shutil.which(exe)
        if path:
            subprocess.Popen(
                [path, f"--app={url}", "--ignore-certificate-errors"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
    return webbrowser.open(url)


async def run_headless_client(
    host_url: str,
    pin: str,
    player_name: str = "HeadlessPlayer",
    preferred_slot: Optional[int] = None,
    duration_sec: float = 4.0,
) -> dict:
    """
    Native Python aiortc client: pairs via HTTPS PIN, establishes encrypted DTLS-SRTP WebRTC,
    receives live video & audio frames, sends test gamepad/KB input, and returns telemetry.
    """
    import httpx
    from aiortc import RTCPeerConnection, RTCSessionDescription

    base = host_url.rstrip("/")
    async with httpx.AsyncClient(verify=False, timeout=10.0) as http:
        pair_resp = await http.post(
            f"{base}/api/pair",
            json={
                "pin": pin,
                "player_name": player_name,
                "preferred_slot": preferred_slot,
            },
        )
        pair_resp.raise_for_status()
        pair_data = pair_resp.json()
        token = pair_data["token"]
        slot = pair_data["player_slot"]

        pc = RTCPeerConnection()
        channel = pc.createDataChannel("input", ordered=False, maxRetransmits=0)
        received = {"video_frames": 0, "audio_frames": 0, "abr_messages": [], "slot": slot}
        track_tasks = []

        @channel.on("open")
        def on_open():
            # Send a sample gamepad & key press over encrypted DataChannel
            channel.send(json.dumps({"t": "gp", "slot": slot, "b": 1, "lx": 0.75, "ly": -0.25, "rx": 0.0, "ry": 0.0, "lt": 0.0, "rt": 0.5}))
            channel.send(json.dumps({"t": "key", "c": "KeyW", "d": True}))

        @channel.on("message")
        def on_message(msg):
            try:
                data = json.loads(msg)
                if data.get("t") == "abr":
                    received["abr_messages"].append(data)
            except Exception:
                pass

        @pc.on("track")
        def on_track(track):
            async def consume():
                try:
                    while True:
                        await track.recv()
                        if track.kind == "video":
                            received["video_frames"] += 1
                        elif track.kind == "audio":
                            received["audio_frames"] += 1
                except Exception:
                    pass

            track_tasks.append(asyncio.create_task(consume()))

        pc.addTransceiver("video", direction="recvonly")
        pc.addTransceiver("audio", direction="recvonly")
        offer = await pc.createOffer()
        await pc.setLocalDescription(offer)

        offer_resp = await http.post(
            f"{base}/api/offer",
            headers={"Authorization": f"Bearer {token}"},
            json={"sdp": pc.localDescription.sdp, "type": pc.localDescription.type},
        )
        offer_resp.raise_for_status()
        ans = offer_resp.json()
        await pc.setRemoteDescription(RTCSessionDescription(sdp=ans["sdp"], type=ans["type"]))

        await asyncio.sleep(duration_sec)

        for t in track_tasks:
            t.cancel()
        await pc.close()
        return received


def main() -> None:
    parser = argparse.ArgumentParser(description="CouchStream Client")
    parser.add_argument("--host", type=str, default=None, help="Host LAN or Tailscale IP (e.g. 100.64.x.y)")
    parser.add_argument("--port", type=int, default=DEFAULT_HTTPS_PORT, help="Host HTTPS port (default: 8443)")
    parser.add_argument("--headless", action="store_true", help="Run native Python WebRTC diagnostic client")
    parser.add_argument("--pin", type=str, default=None, help="6-digit PIN (used with --headless)")
    parser.add_argument("--slot", type=int, default=None, choices=[1, 2], help="Preferred player slot (1 or 2)")
    parser.add_argument("--duration", type=float, default=3.0, help="Seconds to run in --headless mode")
    args = parser.parse_args()

    target_host = args.host
    target_port = args.port

    if not target_host:
        print("Searching your local Wi-Fi/LAN for CouchStream hosts...")
        hosts = discover_lan_hosts(timeout=1.5)
        if hosts:
            print("\nFound hosts on LAN:")
            for i, h in enumerate(hosts, 1):
                print(f"  [{i}] {h['host_name']}  ({h['ip']}:{h['port']})")
            choice = input("\nPress Enter for [1], or type another LAN/Tailscale IP: ").strip()
            if not choice or choice == "1":
                target_host = str(hosts[0]["ip"])
                target_port = int(hosts[0]["port"])
            elif choice.isdigit():
                idx = int(choice)
                if not (1 <= idx <= len(hosts)):
                    print(f"Invalid selection: {choice!r}. Enter a number between 1 and {len(hosts)}, or a host IP.")
                    sys.exit(1)
                sel = hosts[idx - 1]
                target_host = str(sel["ip"])
                target_port = int(sel["port"])
            else:
                target_host = choice
        else:
            target_host = input("No LAN host found. Enter Host LAN or Tailscale IP (e.g. 100.x.y.z): ").strip()
            if not target_host:
                print("No host IP entered. Exiting.")
                sys.exit(1)

    url = f"https://{target_host}:{target_port}"

    if args.headless:
        pin = args.pin or input("Enter 6-digit Host PIN: ").strip()
        result = asyncio.run(
            run_headless_client(
                host_url=url,
                pin=pin,
                preferred_slot=args.slot,
                duration_sec=args.duration,
            )
        )
        print(json.dumps(result, indent=2))
        return

    print(f"Opening CouchStream Client -> {url}")
    _launch_app_window(url)


if __name__ == "__main__":
    main()
