"""Configuration, quality presets, and constants for CouchStream."""

from dataclasses import dataclass
from typing import List


@dataclass(frozen=True)
class QualityProfile:
    """Video streaming quality profile tuned for low-latency gaming."""

    name: str
    label: str
    width: int
    height: int
    fps: int
    bitrate_kbps: int
    audio_bitrate_kbps: int = 96


# Ordered from lowest to highest bandwidth.
# Designed specifically for Indian home broadband (5-10 Mbps upload) and local Wi-Fi LAN.
QUALITY_PROFILES: List[QualityProfile] = [
    QualityProfile(
        name="ultra_low",
        label="480p 30fps (1.2 Mbps — Weak Connection)",
        width=854,
        height=480,
        fps=30,
        bitrate_kbps=1200,
        audio_bitrate_kbps=64,
    ),
    QualityProfile(
        name="low",
        label="720p 30fps (2.5 Mbps — 5 Mbps Upload)",
        width=1280,
        height=720,
        fps=30,
        bitrate_kbps=2500,
        audio_bitrate_kbps=96,
    ),
    QualityProfile(
        name="balanced",
        label="720p 60fps (4.5 Mbps — 6-8 Mbps Upload)",
        width=1280,
        height=720,
        fps=60,
        bitrate_kbps=4500,
        audio_bitrate_kbps=96,
    ),
    QualityProfile(
        name="high",
        label="1080p 60fps (7.5 Mbps — 10 Mbps Upload)",
        width=1920,
        height=1080,
        fps=60,
        bitrate_kbps=7500,
        audio_bitrate_kbps=128,
    ),
    QualityProfile(
        name="lan_max",
        label="1080p 60fps (12 Mbps — Same Wi-Fi / LAN)",
        width=1920,
        height=1080,
        fps=60,
        bitrate_kbps=12000,
        audio_bitrate_kbps=128,
    ),
]

PROFILE_BY_NAME = {p.name: p for p in QUALITY_PROFILES}

# Default starting profile: 720p30 (2.5 Mbps) — safe on 5 Mbps upload, quickly steps up on LAN/faster links
DEFAULT_PROFILE_INDEX = 1

# Network defaults
DEFAULT_HTTPS_PORT = 8443
DISCOVERY_UDP_PORT = 8444
DISCOVERY_MAGIC = b"COUCHSTREAM_DISCOVER_V1"

# Max simultaneous player slots
MAX_PLAYERS = 2

# Security defaults
PIN_LENGTH = 6
MAX_PIN_ATTEMPTS = 5
PIN_LOCKOUT_SECONDS = 300
SESSION_TTL_SECONDS = 12 * 3600  # 12 hours
