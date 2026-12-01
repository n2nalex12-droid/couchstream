"""Full End-to-End Integration Test: HTTPS Host + 2 Concurrent Encrypted WebRTC Clients + ABR + 2-Player Input."""

import asyncio
import json
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path

import httpx
import uvicorn
from aiortc import RTCPeerConnection, RTCSessionDescription

from couchstream.abr import AdaptiveBitrateController
from couchstream.input_driver import BTN_A, BTN_X, BaseInputBackend, TwoPlayerInputRouter
from couchstream.security import PairingManager, ensure_tls_certificate
from couchstream.signaling import HostServerState, create_host_app


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class TestEndToEndWebRTC(unittest.TestCase):
    def test_two_players_encrypted_stream_input_and_abr(self):
        port = _find_free_port()
        pin = "654321"

        with tempfile.TemporaryDirectory() as tmp:
            cert_path, key_path, _ = ensure_tls_certificate(Path(tmp), extra_ips=["127.0.0.1"])
            abr = AdaptiveBitrateController(initial_index=2, cooldown_seconds=0.5)  # balanced: 720p60
            pairing = PairingManager(pin=pin)
            backend = BaseInputBackend()
            router = TwoPlayerInputRouter(backend)
            state = HostServerState(
                host_name="TestGamingPC",
                pairing=pairing,
                abr=abr,
                input_router=router,
                test_source=True,
            )
            app = create_host_app(state)

            config = uvicorn.Config(
                app,
                host="127.0.0.1",
                port=port,
                ssl_certfile=str(cert_path),
                ssl_keyfile=str(key_path),
                log_level="error",
            )
            server = uvicorn.Server(config)
            thread = threading.Thread(target=server.run, daemon=True)
            thread.start()

            base_url = f"https://127.0.0.1:{port}"
            # Wait for HTTPS server readiness
            deadline = time.time() + 10.0
            while time.time() < deadline:
                try:
                    r = httpx.get(f"{base_url}/api/info", verify=False, timeout=1.0)
                    if r.status_code == 200:
                        break
                except Exception:
                    time.sleep(0.1)
            else:
                self.fail("Host HTTPS server did not start in time")

            async def run_two_clients():
                async with httpx.AsyncClient(verify=False, timeout=10.0) as http:
                    # 1. Wrong PIN must be rejected
                    bad = await http.post(f"{base_url}/api/pair", json={"pin": "000000", "player_name": "Intruder"})
                    self.assertEqual(bad.status_code, 401)

                    # 2. Pair Player 1 and Player 2
                    p1_pair = (await http.post(f"{base_url}/api/pair", json={"pin": pin, "player_name": "PlayerOne"})).json()
                    p2_pair = (await http.post(f"{base_url}/api/pair", json={"pin": pin, "player_name": "PlayerTwo"})).json()
                    self.assertEqual(p1_pair["player_slot"], 1)
                    self.assertEqual(p2_pair["player_slot"], 2)

                    async def connect_client(token: str, slot: int, btn_mask: int, trigger_congestion: bool):
                        pc = RTCPeerConnection()
                        ch = pc.createDataChannel("input", ordered=False, maxRetransmits=0)
                        stats = {"video": 0, "audio": 0, "abr": []}
                        tasks = []

                        @ch.on("open")
                        def on_open():
                            ch.send(json.dumps({"t": "gp", "slot": slot, "b": btn_mask, "lx": 0.5 * slot, "ly": 0.0}))
                            if slot == 1:
                                ch.send(json.dumps({"t": "key", "c": "Space", "d": True}))
                            if trigger_congestion:
                                # Simulate weak Indian broadband congestion spike -> ABR must step down
                                ch.send(json.dumps({"t": "stats", "rtt": 195.0, "loss": 7.2, "jitter": 55.0, "fps": 22.0}))

                        @ch.on("message")
                        def on_message(msg):
                            data = json.loads(msg)
                            if data.get("t") == "abr":
                                stats["abr"].append(data)

                        @pc.on("track")
                        def on_track(track):
                            async def consume():
                                try:
                                    while True:
                                        await track.recv()
                                        if track.kind == "video":
                                            stats["video"] += 1
                                        elif track.kind == "audio":
                                            stats["audio"] += 1
                                except Exception:
                                    pass

                            tasks.append(asyncio.create_task(consume()))

                        pc.addTransceiver("video", direction="recvonly")
                        pc.addTransceiver("audio", direction="recvonly")
                        offer = await pc.createOffer()
                        await pc.setLocalDescription(offer)

                        resp = await http.post(
                            f"{base_url}/api/offer",
                            headers={"Authorization": f"Bearer {token}"},
                            json={"sdp": pc.localDescription.sdp, "type": pc.localDescription.type},
                        )
                        self.assertEqual(resp.status_code, 200)
                        ans = resp.json()
                        await pc.setRemoteDescription(RTCSessionDescription(sdp=ans["sdp"], type=ans["type"]))
                        return pc, tasks, stats

                    pc1, t1, s1 = await connect_client(p1_pair["token"], 1, BTN_A, trigger_congestion=True)
                    pc2, t2, s2 = await connect_client(p2_pair["token"], 2, BTN_X, trigger_congestion=False)

                    # Let live encrypted video, audio, and DataChannel input flow for 2.5 seconds
                    await asyncio.sleep(2.5)

                    for t in t1 + t2:
                        t.cancel()
                    await pc1.close()
                    await pc2.close()
                    return s1, s2

            try:
                s1, s2 = asyncio.run(run_two_clients())
                # Verify BOTH players received live encrypted WebRTC video & Opus audio frames
                self.assertGreater(s1["video"], 5, f"Player 1 received too few video frames: {s1}")
                self.assertGreater(s1["audio"], 10, f"Player 1 received too few audio frames: {s1}")
                self.assertGreater(s2["video"], 5, f"Player 2 received too few video frames: {s2}")
                self.assertGreater(s2["audio"], 10, f"Player 2 received too few audio frames: {s2}")

                # Verify 2-player input packets reached host backend with correct slot isolation
                self.assertTrue(
                    any(e["t"] == "gp" and e["slot"] == 1 and e["buttons"] == BTN_A for e in backend.event_log),
                    f"Missing Player 1 gamepad event in {backend.event_log}",
                )
                self.assertTrue(
                    any(e["t"] == "gp" and e["slot"] == 2 and e["buttons"] == BTN_X for e in backend.event_log),
                    f"Missing Player 2 gamepad event in {backend.event_log}",
                )
                self.assertTrue(
                    any(e["t"] == "key" and e["code"] == "Space" for e in backend.event_log),
                    "Missing keyboard Space event",
                )

                # Verify ABR stepped down from 'balanced' to 'ultra_low' after congestion telemetry
                self.assertEqual(abr.current_profile.name, "ultra_low")
                print(
                    f"\n[E2E PASS] P1(video={s1['video']}, audio={s1['audio']}) | "
                    f"P2(video={s2['video']}, audio={s2['audio']}) | ABR={abr.current_profile.name}"
                )
            finally:
                server.should_exit = True
                thread.join(timeout=5.0)


if __name__ == "__main__":
    unittest.main()
