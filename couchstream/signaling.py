"""FastAPI HTTPS signaling server & WebRTC host session manager."""

from __future__ import annotations

import json
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, Optional, Set

import aioice.ice
import aiortc.rtp
from aiortc import RTCPeerConnection, RTCSessionDescription
from aiortc.contrib.media import MediaRelay
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __app_name__, __version__
from .abr import AdaptiveBitrateController, NetworkTelemetry
from .capture import ScreenVideoTrack, SystemAudioTrack
from .config import DEFAULT_HTTPS_PORT, MAX_PLAYERS, QUALITY_PROFILES
from .input_driver import TwoPlayerInputRouter
from .network import start_lan_discovery_responder
from .security import PairingManager

logger = logging.getLogger("couchstream.signaling")

# A pairing that never establishes a WebRTC connection for this long is treated as
# stale (e.g. the player closed the tab right after entering the PIN) and its
# player slot is freed automatically instead of locking the host at 2/2 forever.
STALE_PAIRING_SECONDS = 30.0


def _apply_aiortc_compat_patches() -> None:
    """
    1. Allow WebRTC ICE on loopback-only machines (e.g. offline single-PC testing).
    2. Guard aiortc 1.4.x HeaderExtensionsMap.get against extmap ID collisions
       across audio/video transceivers that otherwise raise struct.error.
    """
    if not getattr(aioice.ice, "_couchstream_patched", False):
        orig_get_addrs = aioice.ice.get_host_addresses

        def _patched_get_host_addresses(use_ipv4: bool, use_ipv6: bool):
            addrs = orig_get_addrs(use_ipv4, use_ipv6)
            if not addrs and use_ipv4:
                return ["127.0.0.1"]
            return addrs

        aioice.ice.get_host_addresses = _patched_get_host_addresses  # type: ignore[assignment]
        aioice.ice._couchstream_patched = True  # type: ignore[attr-defined]

    if not getattr(aiortc.rtp.HeaderExtensionsMap, "_couchstream_patched", False):
        orig_get = aiortc.rtp.HeaderExtensionsMap.get

        def _safe_get(self, extension_profile: int, extension_value: bytes):
            try:
                return orig_get(self, extension_profile, extension_value)
            except Exception:
                return aiortc.rtp.HeaderExtensions()

        aiortc.rtp.HeaderExtensionsMap.get = _safe_get  # type: ignore[assignment]
        aiortc.rtp.HeaderExtensionsMap._couchstream_patched = True  # type: ignore[attr-defined]


_apply_aiortc_compat_patches()


class PairRequest(BaseModel):
    pin: str
    player_name: str = "Player"
    preferred_slot: Optional[int] = None


class OfferRequest(BaseModel):
    sdp: str
    type: str


class QualityRequest(BaseModel):
    profile: str  # "auto" or profile name


class HostServerState:
    """Holds live WebRTC peers, media relay, ABR controller, pairing manager, and 2-player router."""

    def __init__(
        self,
        host_name: str,
        pairing: PairingManager,
        abr: AdaptiveBitrateController,
        input_router: TwoPlayerInputRouter,
        test_source: bool = False,
        https_port: int = DEFAULT_HTTPS_PORT,
        lan_ip: Optional[str] = None,
        start_discovery: bool = True,
        stale_pairing_seconds: float = STALE_PAIRING_SECONDS,
    ):
        self.host_name = host_name
        self.pairing = pairing
        self.abr = abr
        self.input_router = input_router
        self.test_source = test_source
        self.https_port = https_port
        self.lan_ip = lan_ip
        self.start_discovery = start_discovery
        self.stale_pairing_seconds = stale_pairing_seconds

        self.relay = MediaRelay()
        self.video_source = ScreenVideoTrack(abr=abr, test_source=test_source)
        self.audio_source = SystemAudioTrack(test_source=test_source)
        self.pcs: Set[RTCPeerConnection] = set()
        self.token_to_pc: Dict[str, RTCPeerConnection] = {}
        self.token_to_slot: Dict[str, int] = {}
        self.token_paired_at: Dict[str, float] = {}
        self.telemetry_channels: Set[Any] = set()

        # Broadcast ABR changes to all connected clients for live HUD display
        self.abr.on_profile_change = self._on_abr_change

    def _on_abr_change(self, profile, reason: str) -> None:
        logger.info("ABR switched to %s (%s)", profile.name, reason)
        msg = json.dumps({"t": "abr", **self.abr.snapshot()})
        for ch in list(self.telemetry_channels):
            try:
                if ch.readyState == "open":
                    ch.send(msg)
            except Exception:
                self.telemetry_channels.discard(ch)
        # Dynamically nudge WebRTC video encoder bitrate if available
        target_bps = profile.bitrate_kbps * 1000
        for pc in list(self.pcs):
            for sender in pc.getSenders():
                enc = getattr(sender, "_RTCRtpSender__encoder", None)
                if enc is not None and hasattr(enc, "target_bitrate"):
                    try:
                        enc.target_bitrate = target_bps
                    except Exception:
                        pass

    def release_player(self, token: str) -> None:
        """Free the player slot, stale-pairing record, and virtual gamepad for a token."""
        self.token_paired_at.pop(token, None)
        self.token_to_slot.pop(token, None)
        self.input_router.release_token(token)

    def prune_stale_slots(self) -> None:
        """Evict pairings that never established (or lost) their WebRTC connection."""
        now = time.time()
        for token in list(self.token_paired_at.keys()):
            if token not in self.token_to_slot:
                self.token_paired_at.pop(token, None)
                continue
            pc = self.token_to_pc.get(token)
            if pc is None:
                # Paired but never offered a WebRTC connection: the normal flow pairs
                # and connects within a couple of seconds, so once the grace period
                # lapses this pairing is stale (e.g. the tab was closed right after
                # entering the PIN) and its slot is freed.
                if now - self.token_paired_at[token] > self.stale_pairing_seconds:
                    logger.info("Pruning stale pairing (never connected) — freeing its player slot.")
                    self.release_player(token)
            elif pc.connectionState in ("failed", "closed"):
                self.release_player(token)

    async def shutdown(self) -> None:
        for pc in list(self.pcs):
            await pc.close()
        self.pcs.clear()
        self.video_source.stop()
        self.audio_source.stop()
        self.input_router.backend.close()


def _extract_bearer(authorization: Optional[str]) -> Optional[str]:
    if not authorization:
        return None
    parts = authorization.strip().split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return None


def create_host_app(state: HostServerState) -> FastAPI:
    """Build the FastAPI application serving the encrypted signaling API & Web Client."""
    web_dir = Path(__file__).parent / "web_client"

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # LAN discovery responder (non-fatal if the UDP port is busy)
        transport = None
        if state.start_discovery:
            transport = await start_lan_discovery_responder(
                host_name=state.host_name,
                https_port=state.https_port,
                lan_ip=state.lan_ip,
            )
        try:
            yield
        finally:
            if transport is not None:
                transport.close()
            await state.shutdown()

    app = FastAPI(title=f"{__app_name__} Host", version=__version__, lifespan=lifespan)

    @app.get("/")
    async def index():
        return FileResponse(web_dir / "index.html")

    if web_dir.exists():
        app.mount("/static", StaticFiles(directory=str(web_dir)), name="static")

    @app.get("/api/info")
    async def api_info():
        return {
            "app": __app_name__,
            "version": __version__,
            "host_name": state.host_name,
            "max_players": MAX_PLAYERS,
            "players": state.input_router.status_list(),
            "profiles": [
                {"name": p.name, "label": p.label, "bitrate_kbps": p.bitrate_kbps}
                for p in QUALITY_PROFILES
            ],
            "video_backend": state.video_source.backend_name,
            "audio_backend": state.audio_source.backend_name,
            "input_backend": state.input_router.backend.name,
        }

    @app.post("/api/pair")
    async def api_pair(req: PairRequest, request: Request):
        client_ip = request.client.host if request.client else "unknown"
        ok, token, message = state.pairing.verify_pin_and_issue_token(
            req.pin, client_ip, req.player_name
        )
        if not ok or token is None:
            raise HTTPException(status_code=401, detail=message)

        # Drop pairings that paired but never connected so a closed tab can't
        # lock the host at "full" until restart.
        state.prune_stale_slots()

        slot = state.input_router.assign_slot(
            token, req.player_name, preferred_slot=req.preferred_slot
        )
        if slot is None:
            state.pairing.revoke_token(token)
            raise HTTPException(
                status_code=409,
                detail=f"Host is full ({MAX_PLAYERS}/{MAX_PLAYERS} players connected).",
            )
        state.token_to_slot[token] = slot
        state.token_paired_at[token] = time.time()
        return {
            "token": token,
            "player_slot": slot,
            "abr": state.abr.snapshot(),
            "message": message,
        }

    @app.get("/api/status")
    async def api_status(authorization: Optional[str] = Header(default=None)):
        token = _extract_bearer(authorization)
        if not state.pairing.validate_token(token):
            raise HTTPException(status_code=401, detail="Unauthorized")
        return {
            "abr": state.abr.snapshot(),
            "players": state.input_router.status_list(),
            "active_peers": len(state.pcs),
        }

    @app.post("/api/quality")
    async def api_quality(req: QualityRequest, authorization: Optional[str] = Header(default=None)):
        token = _extract_bearer(authorization)
        if not state.pairing.validate_token(token):
            raise HTTPException(status_code=401, detail="Unauthorized")
        try:
            state.abr.set_manual_profile(req.profile)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"abr": state.abr.snapshot()}

    @app.post("/api/offer")
    async def api_offer(req: OfferRequest, authorization: Optional[str] = Header(default=None)):
        token = _extract_bearer(authorization)
        session = state.pairing.validate_token(token)
        if not session or token is None:
            raise HTTPException(status_code=401, detail="Unauthorized — pair with PIN first.")

        slot = state.token_to_slot.get(token)
        if slot is None:
            slot = state.input_router.assign_slot(token, session["player_name"])
            if slot is None:
                raise HTTPException(status_code=409, detail="No player slots available.")
            state.token_to_slot[token] = slot
        state.token_paired_at[token] = time.time()

        # Close any previous stale connection for this same token
        old_pc = state.token_to_pc.pop(token, None)
        if old_pc is not None:
            state.pcs.discard(old_pc)
            await old_pc.close()

        pc = RTCPeerConnection()
        state.pcs.add(pc)
        state.token_to_pc[token] = pc

        @pc.on("connectionstatechange")
        async def on_connectionstatechange():
            logger.info("Player %d WebRTC state: %s", slot, pc.connectionState)
            if pc.connectionState in ("failed", "closed", "disconnected"):
                state.pcs.discard(pc)
                if state.token_to_pc.get(token) is pc:
                    state.token_to_pc.pop(token, None)
                    state.release_player(token)
                await pc.close()

        @pc.on("datachannel")
        def on_datachannel(channel):
            logger.info("Player %d DataChannel opened: %s", slot, channel.label)
            state.telemetry_channels.add(channel)

            # Send initial ABR state immediately when DataChannel opens
            try:
                channel.send(json.dumps({"t": "abr", **state.abr.snapshot()}))
            except Exception:
                pass

            @channel.on("close")
            def on_close():
                state.telemetry_channels.discard(channel)

            @channel.on("message")
            def on_message(raw_msg):
                try:
                    data = json.loads(raw_msg) if isinstance(raw_msg, str) else json.loads(raw_msg.decode("utf-8"))
                except Exception:
                    return
                msg_type = data.get("t")
                if msg_type == "stats":
                    tel = NetworkTelemetry(
                        rtt_ms=float(data.get("rtt", 0.0)),
                        packet_loss_pct=float(data.get("loss", 0.0)),
                        jitter_ms=float(data.get("jitter", 0.0)),
                        fps_decoded=float(data.get("fps", 0.0)),
                    )
                    state.abr.update(tel)
                elif msg_type == "ping":
                    try:
                        channel.send(json.dumps({"t": "pong", "ts": data.get("ts", 0)}))
                    except Exception:
                        pass
                else:
                    state.input_router.handle_packet(slot, data)

        offer = RTCSessionDescription(sdp=req.sdp, type=req.type)
        await pc.setRemoteDescription(offer)

        # Bind relayed video & audio tracks directly onto the offer's recvonly transceivers
        bound_video = False
        bound_audio = False
        for transceiver in pc.getTransceivers():
            if transceiver.kind == "video" and not bound_video:
                transceiver.sender.replaceTrack(state.relay.subscribe(state.video_source, buffered=False))
                transceiver.direction = "sendonly"
                bound_video = True
            elif transceiver.kind == "audio" and not bound_audio:
                transceiver.sender.replaceTrack(state.relay.subscribe(state.audio_source, buffered=False))
                transceiver.direction = "sendonly"
                bound_audio = True

        if not bound_video:
            pc.addTrack(state.relay.subscribe(state.video_source, buffered=False))
        if not bound_audio:
            pc.addTrack(state.relay.subscribe(state.audio_source, buffered=False))

        answer = await pc.createAnswer()
        await pc.setLocalDescription(answer)

        return JSONResponse(
            {
                "sdp": pc.localDescription.sdp,
                "type": pc.localDescription.type,
                "player_slot": slot,
                "abr": state.abr.snapshot(),
            }
        )

    return app
