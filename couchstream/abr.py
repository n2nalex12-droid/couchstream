"""Adaptive Bitrate (ABR) controller tuned for weak Indian broadband (5-10 Mbps upload) and LAN."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable, List, Optional

from .config import DEFAULT_PROFILE_INDEX, PROFILE_BY_NAME, QUALITY_PROFILES, QualityProfile


@dataclass
class NetworkTelemetry:
    """Periodic stats reported by the client over the WebRTC telemetry channel."""

    rtt_ms: float
    packet_loss_pct: float
    jitter_ms: float
    fps_decoded: float = 0.0
    timestamp: float = 0.0


class AdaptiveBitrateController:
    """
    Hysteresis-based ABR controller:
    - Steps DOWN quickly on packet loss (>=2%), high RTT (>=90ms), or high jitter (>=30ms).
    - Steps UP gradually only after `stable_intervals_for_upgrade` consecutive clean reports.
    - Supports manual profile lock (e.g., force 720p30) or Auto mode.
    """

    def __init__(
        self,
        initial_index: int = DEFAULT_PROFILE_INDEX,
        max_index: Optional[int] = None,
        stable_intervals_for_upgrade: int = 5,
        cooldown_seconds: float = 3.0,
        on_profile_change: Optional[Callable[[QualityProfile, str], None]] = None,
    ):
        self.profiles: List[QualityProfile] = QUALITY_PROFILES
        self.max_index = (
            max_index if max_index is not None else len(self.profiles) - 1
        )
        self.current_index = max(0, min(initial_index, self.max_index))
        self.stable_intervals_for_upgrade = stable_intervals_for_upgrade
        self.cooldown_seconds = cooldown_seconds
        self.on_profile_change = on_profile_change

        self.auto_mode: bool = True
        self._stable_streak: int = 0
        self._last_change_ts: float = 0.0
        self.last_telemetry: Optional[NetworkTelemetry] = None
        self.last_reason: str = "Initial profile"

    @property
    def current_profile(self) -> QualityProfile:
        return self.profiles[self.current_index]

    def set_manual_profile(self, profile_name: str) -> QualityProfile:
        """Lock quality to a specific profile or return to 'auto'."""
        if profile_name == "auto":
            self.auto_mode = True
            self._stable_streak = 0
            self.last_reason = "Auto ABR enabled"
            return self.current_profile

        if profile_name not in PROFILE_BY_NAME:
            raise ValueError(f"Unknown profile: {profile_name}")

        idx = next(i for i, p in enumerate(self.profiles) if p.name == profile_name)
        self.auto_mode = False
        old_idx = self.current_index
        self.current_index = idx
        self.last_reason = f"Manual lock: {profile_name}"
        if old_idx != idx and self.on_profile_change:
            self.on_profile_change(self.current_profile, self.last_reason)
        return self.current_profile

    def update(self, telemetry: NetworkTelemetry, now: Optional[float] = None) -> QualityProfile:
        """Process a client telemetry report and adjust quality if needed."""
        ts = now if now is not None else time.time()
        telemetry.timestamp = ts
        self.last_telemetry = telemetry

        if not self.auto_mode:
            return self.current_profile

        severe_congestion = (
            telemetry.packet_loss_pct >= 5.0
            or telemetry.rtt_ms >= 160.0
            or telemetry.jitter_ms >= 50.0
        )
        mild_congestion = (
            telemetry.packet_loss_pct >= 2.0
            or telemetry.rtt_ms >= 95.0
            or telemetry.jitter_ms >= 30.0
        )
        very_clean = (
            telemetry.packet_loss_pct < 0.5
            and telemetry.rtt_ms < 55.0
            and telemetry.jitter_ms < 15.0
        )

        # Severe congestion: step down immediately (even during cooldown, up to 2 steps)
        if severe_congestion:
            self._stable_streak = 0
            if self.current_index > 0:
                step = 2 if self.current_index >= 2 else 1
                self._apply_index(
                    self.current_index - step,
                    f"Severe congestion (loss={telemetry.packet_loss_pct:.1f}%, rtt={telemetry.rtt_ms:.0f}ms)",
                    ts,
                )
            return self.current_profile

        # Mild congestion: step down 1 level if cooldown elapsed
        if mild_congestion:
            self._stable_streak = 0
            if self.current_index > 0 and (ts - self._last_change_ts) >= self.cooldown_seconds:
                self._apply_index(
                    self.current_index - 1,
                    f"Network congestion (loss={telemetry.packet_loss_pct:.1f}%, rtt={telemetry.rtt_ms:.0f}ms)",
                    ts,
                )
            return self.current_profile

        # Clean connection: build stability streak before stepping up
        if very_clean:
            self._stable_streak += 1
            if (
                self._stable_streak >= self.stable_intervals_for_upgrade
                and self.current_index < self.max_index
                and (ts - self._last_change_ts) >= self.cooldown_seconds
            ):
                self._stable_streak = 0
                self._apply_index(
                    self.current_index + 1,
                    f"Sustained clean link (rtt={telemetry.rtt_ms:.0f}ms, loss={telemetry.packet_loss_pct:.1f}%)",
                    ts,
                )
        else:
            # Borderline link: hold steady, reset upgrade streak
            self._stable_streak = 0

        return self.current_profile

    def _apply_index(self, new_index: int, reason: str, ts: float) -> None:
        new_index = max(0, min(new_index, self.max_index))
        if new_index == self.current_index:
            return
        self.current_index = new_index
        self._last_change_ts = ts
        self.last_reason = reason
        if self.on_profile_change:
            self.on_profile_change(self.current_profile, reason)

    def snapshot(self) -> dict:
        p = self.current_profile
        return {
            "auto": self.auto_mode,
            "profile": p.name,
            "label": p.label,
            "width": p.width,
            "height": p.height,
            "fps": p.fps,
            "bitrate_kbps": p.bitrate_kbps,
            "reason": self.last_reason,
        }
