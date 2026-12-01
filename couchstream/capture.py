"""Low-latency Video (Screen) and Audio (Loopback) MediaStreamTracks for WebRTC."""

from __future__ import annotations

import asyncio
import concurrent.futures
import fractions
import logging
import math
import platform
import shutil
import subprocess
import time
from typing import Optional

import av
import numpy as np
from aiortc import MediaStreamTrack

from .abr import AdaptiveBitrateController

logger = logging.getLogger("couchstream.capture")

VIDEO_CLOCK_RATE = 90000
VIDEO_TIME_BASE = fractions.Fraction(1, VIDEO_CLOCK_RATE)
AUDIO_SAMPLE_RATE = 48000
AUDIO_PTIME = 0.020  # 20ms Opus frames for minimal audio latency
AUDIO_SAMPLES_PER_FRAME = int(AUDIO_SAMPLE_RATE * AUDIO_PTIME)  # 960 samples


class ScreenVideoTrack(MediaStreamTrack):
    """
    Adaptive-resolution, adaptive-FPS screen capture track.

    Blocking capture work (screen grabs, OpenCV resize) runs in a dedicated
    single-thread executor so the asyncio event loop — which drives WebRTC for
    BOTH players — never stalls. Capture backends are also created inside that
    worker thread because mss/dxcam instances are thread-affine.

    Supports:
      - test_source=True: animated synthetic test pattern (for E2E testing & headless verification)
      - Windows: dxcam (DXGI Desktop Duplication) -> mss fallback
      - Bazzite Linux: mss (X11/XWayland) -> synthetic fallback
    """

    kind = "video"

    def __init__(
        self,
        abr: AdaptiveBitrateController,
        test_source: bool = False,
        monitor_index: int = 1,
    ):
        super().__init__()
        self.abr = abr
        self.test_source = test_source
        self.monitor_index = monitor_index
        self._start_ts: Optional[float] = None
        self._next_due: Optional[float] = None
        self._last_interval: Optional[float] = None
        self._frame_count: int = 0
        self._backend: str = "synthetic" if test_source else "pending"
        self._backend_ready: bool = test_source  # synthetic needs no probing
        self._dxcam_cam = None
        self._mss_sct = None
        self._mss_monitor = None

        # Dedicated single worker thread: serialized blocking grabs + thread-affine backends.
        self._executor: Optional[concurrent.futures.ThreadPoolExecutor] = (
            None
            if test_source
            else concurrent.futures.ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="couchstream-video"
            )
        )

        if not self.test_source:
            # Probe the backend once inside the worker thread (fast, and keeps the
            # startup banner accurate). Failures fall back to the synthetic source.
            try:
                assert self._executor is not None
                self._executor.submit(self._init_capture_backend).result(timeout=15.0)
            except Exception as exc:
                logger.info("Screen capture backend probe failed (%s).", exc)
                self._backend = "synthetic (no display detected)"

    @property
    def backend_name(self) -> str:
        return self._backend

    def _init_capture_backend(self) -> None:
        if self._backend_ready:
            return
        self._backend_ready = True
        system = platform.system().lower()

        # 1. Windows high-FPS DXGI Desktop Duplication via dxcam
        if system == "windows":
            try:
                import dxcam  # type: ignore

                cam = dxcam.create(output_color="BGR")
                if cam is not None:
                    self._dxcam_cam = cam
                    self._backend = "dxcam (DXGI)"
                    return
            except Exception as exc:
                logger.info("dxcam unavailable (%s), trying mss...", exc)

        # 2. Cross-platform fast screen capture via mss (Windows & Linux X11/XWayland)
        try:
            import mss  # type: ignore

            sct = mss.mss()
            monitors = sct.monitors
            idx = self.monitor_index if self.monitor_index < len(monitors) else 0
            # Test grabbing one frame to confirm display access (e.g. X11/XWayland)
            _ = sct.grab(monitors[idx])
            self._mss_sct = sct
            self._mss_monitor = monitors[idx]
            self._backend = "mss"
            return
        except Exception as exc:
            logger.info("mss unavailable (%s), falling back to synthetic test source.", exc)

        self._backend = "synthetic (no display detected)"

    def _grab_raw_bgr(self, width: int, height: int) -> np.ndarray:
        """Capture a single BGR frame and resize cleanly to the active ABR resolution."""
        frame = None

        if self._dxcam_cam is not None:
            try:
                frame = self._dxcam_cam.grab()
            except Exception:
                frame = None

        if frame is None and self._mss_sct is not None and self._mss_monitor is not None:
            try:
                raw = self._mss_sct.grab(self._mss_monitor)
                # mss returns BGRA
                frame = np.asarray(raw)[:, :, :3]
            except Exception:
                frame = None

        if frame is None:
            return self._render_synthetic_bgr(width, height)

        if frame.shape[1] != width or frame.shape[0] != height:
            try:
                import cv2  # type: ignore

                frame = cv2.resize(frame, (width, height), interpolation=cv2.INTER_LINEAR)
            except ImportError:
                # OpenCV unavailable (e.g. headless server without libGL): stream at
                # the native capture size (clipped to even dimensions for H.264)
                # instead of crashing the whole track.
                h = frame.shape[0] - (frame.shape[0] % 2)
                w = frame.shape[1] - (frame.shape[1] % 2)
                frame = frame[:h, :w]
                logger.warning("OpenCV unavailable — streaming at native %dx%d.", w, h)
        return frame

    def _render_synthetic_bgr(self, width: int, height: int) -> np.ndarray:
        """Fast animated test pattern with moving bar & frame info (runs easily at 60fps in Python)."""
        img = np.zeros((height, width, 3), dtype=np.uint8)
        # Subtle dark slate background
        img[:, :] = (28, 22, 18)

        # Moving vertical bar to visually verify smooth 30/60fps motion and low latency
        bar_w = max(24, width // 20)
        x = (self._frame_count * 12) % max(1, (width - bar_w))
        img[:, x : x + bar_w] = (230, 165, 45)

        # Horizontal accent strip
        strip_y = (self._frame_count * 4) % max(1, (height - 8))
        img[strip_y : strip_y + 8, :] = (70, 210, 120)

        try:
            import cv2  # type: ignore

            p = self.abr.current_profile
            text1 = f"COUCHSTREAM LIVE | {p.width}x{p.height} @ {p.fps}fps | {p.bitrate_kbps} kbps"
            text2 = f"FRAME #{self._frame_count:06d} | PROFILE: {p.name.upper()}"
            cv2.putText(
                img,
                text1,
                (28, 56),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.75,
                (245, 245, 245),
                2,
                cv2.LINE_AA,
            )
            cv2.putText(
                img,
                text2,
                (28, 96),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.65,
                (140, 240, 180),
                2,
                cv2.LINE_AA,
            )
        except Exception:
            pass
        return img

    async def recv(self) -> av.VideoFrame:
        profile = self.abr.current_profile
        target_interval = 1.0 / max(1, profile.fps)

        now = time.monotonic()
        if self._start_ts is None:
            self._start_ts = now
        if self._next_due is None:
            self._next_due = now
            self._last_interval = target_interval
        else:
            # FPS changed since the last frame (ABR step up/down): rebase the
            # pacing schedule so we never emit a burst of catch-up frames that
            # floods the encoder and starves the asyncio event loop.
            if self._last_interval != target_interval:
                self._next_due = max(self._next_due, now)
                self._last_interval = target_interval
            delay = self._next_due - now
            if delay > 0.001:
                await asyncio.sleep(min(delay, 0.1))
            else:
                # Behind schedule (catching up after an ABR step or slow frame):
                # ALWAYS yield to the event loop, otherwise the media relay loop
                # would never yield and would starve HTTP + DTLS/ICE timers.
                await asyncio.sleep(0)
            # If we still fell far behind (slow encoder / stalled consumer),
            # clamp the schedule forward instead of flooding catch-up frames.
            if self._next_due < now - 0.25:
                self._next_due = now
            self._next_due += target_interval

        if self._executor is not None:
            # Blocking screen capture/resize must never stall the WebRTC event loop.
            loop = asyncio.get_running_loop()
            bgr = await loop.run_in_executor(
                self._executor, self._grab_raw_bgr, profile.width, profile.height
            )
        else:
            bgr = self._grab_raw_bgr(profile.width, profile.height)

        video_frame = av.VideoFrame.from_ndarray(bgr, format="bgr24")
        elapsed = time.monotonic() - self._start_ts
        video_frame.pts = int(elapsed * VIDEO_CLOCK_RATE)
        video_frame.time_base = VIDEO_TIME_BASE
        self._frame_count += 1
        return video_frame

    def stop(self) -> None:
        super().stop()
        if self._mss_sct is not None:
            try:
                self._mss_sct.close()
            except Exception:
                pass
            self._mss_sct = None
        if self._dxcam_cam is not None:
            try:
                self._dxcam_cam.release()
            except Exception:
                pass
            self._dxcam_cam = None
        if self._executor is not None:
            self._executor.shutdown(wait=False, cancel_futures=True)
            self._executor = None


class SystemAudioTrack(MediaStreamTrack):
    """
    20ms stereo 48kHz Opus-ready audio capture track.

    Blocking audio reads (ffmpeg pipe / WASAPI loopback) run in a dedicated
    single-thread executor so the shared WebRTC event loop never stalls, and the
    loopback devices are opened inside that worker thread.

    Supports:
      - test_source=True: clean 440Hz/880Hz soft stereo test tone (for E2E testing)
      - Linux (Bazzite / PipeWire / PulseAudio): captures default sink monitor via ffmpeg -f pulse
      - Windows: captures WASAPI loopback via soundcard (if installed)
      - Fallback: low-overhead digital silence so WebRTC audio negotiation never fails
    """

    kind = "audio"

    def __init__(self, test_source: bool = False):
        super().__init__()
        self.test_source = test_source
        self._start_ts: Optional[float] = None
        self._sample_offset: int = 0
        self._backend: str = "synthetic" if test_source else "pending"
        self._backend_ready: bool = test_source
        self._ffmpeg_proc: Optional[subprocess.Popen] = None
        self._soundcard_rec = None

        self._executor: Optional[concurrent.futures.ThreadPoolExecutor] = (
            None
            if test_source
            else concurrent.futures.ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="couchstream-audio"
            )
        )

        if not self.test_source:
            try:
                assert self._executor is not None
                self._executor.submit(self._init_audio_backend).result(timeout=10.0)
            except Exception as exc:
                logger.info("Audio loopback backend probe failed (%s), using silence.", exc)
                self._backend = "silence (no audio loopback device)"

    @property
    def backend_name(self) -> str:
        return self._backend

    def _init_audio_backend(self) -> None:
        if self._backend_ready:
            return
        self._backend_ready = True
        system = platform.system().lower()

        # Linux / Bazzite: PipeWire exposes PulseAudio-compatible monitor sinks
        if system == "linux" and shutil.which("ffmpeg") and shutil.which("pactl"):
            try:
                sink = subprocess.check_output(
                    ["pactl", "get-default-sink"],
                    stderr=subprocess.DEVNULL,
                    timeout=1.5,
                    text=True,
                ).strip()
                if sink:
                    monitor = f"{sink}.monitor"
                    proc = subprocess.Popen(
                        [
                            "ffmpeg",
                            "-hide_banner",
                            "-loglevel",
                            "error",
                            "-f",
                            "pulse",
                            "-i",
                            monitor,
                            "-ac",
                            "2",
                            "-ar",
                            str(AUDIO_SAMPLE_RATE),
                            "-f",
                            "s16le",
                            "-",
                        ],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                    )
                    self._ffmpeg_proc = proc
                    self._backend = f"pipewire/pulse ({monitor})"
                    return
            except Exception as exc:
                logger.info("Linux audio loopback unavailable (%s), using silence.", exc)

        # Windows: WASAPI loopback via `soundcard` package
        if system == "windows":
            try:
                import soundcard as sc  # type: ignore

                default_speaker = sc.default_speaker()
                mic = sc.get_microphone(id=str(default_speaker.name), include_loopback=True)
                self._soundcard_rec = mic.recorder(
                    samplerate=AUDIO_SAMPLE_RATE, channels=2, blocksize=AUDIO_SAMPLES_PER_FRAME
                )
                self._soundcard_rec.__enter__()
                self._backend = f"wasapi ({default_speaker.name})"
                return
            except Exception as exc:
                logger.info("Windows WASAPI loopback unavailable (%s), using silence.", exc)

        self._backend = "silence (no audio loopback device)"

    def _read_pcm_int16(self) -> np.ndarray:
        """Return stereo int16 array of shape (1, AUDIO_SAMPLES_PER_FRAME * 2) for packed s16."""
        if self.test_source:
            t = (np.arange(AUDIO_SAMPLES_PER_FRAME) + self._sample_offset) / AUDIO_SAMPLE_RATE
            left = (np.sin(2.0 * math.pi * 440.0 * t) * 4000.0).astype(np.int16)
            right = (np.sin(2.0 * math.pi * 660.0 * t) * 4000.0).astype(np.int16)
            interleaved = np.empty(AUDIO_SAMPLES_PER_FRAME * 2, dtype=np.int16)
            interleaved[0::2] = left
            interleaved[1::2] = right
            return interleaved.reshape(1, -1)

        if self._ffmpeg_proc is not None and self._ffmpeg_proc.stdout is not None:
            needed = AUDIO_SAMPLES_PER_FRAME * 2 * 2  # 2 channels * 2 bytes
            raw = self._ffmpeg_proc.stdout.read(needed)
            if len(raw) == needed:
                return np.frombuffer(raw, dtype=np.int16).reshape(1, -1)

        if self._soundcard_rec is not None:
            try:
                data = self._soundcard_rec.record(numframes=AUDIO_SAMPLES_PER_FRAME)
                pcm = np.clip(data * 32767.0, -32768, 32767).astype(np.int16)
                return pcm.reshape(1, -1)
            except Exception:
                pass

        return np.zeros((1, AUDIO_SAMPLES_PER_FRAME * 2), dtype=np.int16)

    async def recv(self) -> av.AudioFrame:
        now = time.monotonic()
        if self._start_ts is None:
            self._start_ts = now
        else:
            next_due = self._start_ts + (self._sample_offset / AUDIO_SAMPLE_RATE)
            delay = next_due - now
            if delay > 0.001:
                await asyncio.sleep(min(delay, 0.05))
            else:
                # Behind schedule: yield to the event loop while catching up.
                await asyncio.sleep(0)
            # If we fell far behind (stalled consumer), clamp forward instead
            # of flooding a burst of catch-up frames.
            if next_due < now - 0.25:
                self._start_ts = now - (self._sample_offset / AUDIO_SAMPLE_RATE)

        if self._executor is not None:
            # Blocking loopback reads (ffmpeg pipe / WASAPI) must never stall the event loop.
            loop = asyncio.get_running_loop()
            pcm = await loop.run_in_executor(self._executor, self._read_pcm_int16)
        else:
            pcm = self._read_pcm_int16()

        frame = av.AudioFrame.from_ndarray(pcm, format="s16", layout="stereo")
        frame.sample_rate = AUDIO_SAMPLE_RATE
        frame.pts = self._sample_offset
        frame.time_base = fractions.Fraction(1, AUDIO_SAMPLE_RATE)
        self._sample_offset += AUDIO_SAMPLES_PER_FRAME
        return frame

    def stop(self) -> None:
        super().stop()
        if self._ffmpeg_proc is not None:
            try:
                self._ffmpeg_proc.terminate()
            except Exception:
                pass
            self._ffmpeg_proc = None
        if self._soundcard_rec is not None:
            try:
                self._soundcard_rec.__exit__(None, None, None)
            except Exception:
                pass
            self._soundcard_rec = None
        if self._executor is not None:
            self._executor.shutdown(wait=False, cancel_futures=True)
            self._executor = None
