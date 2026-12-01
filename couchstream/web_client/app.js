(() => {
  const pairScreen = document.getElementById("pair-screen");
  const streamScreen = document.getElementById("stream-screen");
  const hostBadge = document.getElementById("host-badge");
  const pairForm = document.getElementById("pair-form");
  const pairError = document.getElementById("pair-error");
  const playerNameInput = document.getElementById("player-name");
  const playerSlotSelect = document.getElementById("player-slot");
  const pinInput = document.getElementById("pin-input");

  const videoEl = document.getElementById("remote-video");
  const videoStage = document.getElementById("video-stage");
  const clickHint = document.getElementById("click-hint");
  const slotPill = document.getElementById("slot-pill");
  const padPill = document.getElementById("pad-pill");
  const netPill = document.getElementById("net-pill");
  const abrPill = document.getElementById("abr-pill");
  const qualitySelect = document.getElementById("quality-select");
  const lockBtn = document.getElementById("lock-btn");
  const fsBtn = document.getElementById("fs-btn");
  const disconnectBtn = document.getElementById("disconnect-btn");

  // Touch controls (Android phones / tablets)
  const touchLayer = document.getElementById("touch-layer");
  const touchToggle = document.getElementById("touch-btn");
  const isTouchDevice =
    "ontouchstart" in window || (navigator.maxTouchPoints || 0) > 0;

  const DEFAULT_HINT = isTouchDevice
    ? "On-screen controls are active — rotate to landscape for the best view"
    : 'Click video to capture Keyboard &amp; Mouse (press <b>ESC</b> to release) • Plug in a controller anytime';

  let authToken = null;
  let assignedSlot = 1;
  let pc = null;
  let inputChannel = null;
  let statsTimer = null;
  let gamepadRaf = null;
  let prevPacketsLost = 0;
  let prevPacketsRecv = 0;
  let lastGamepadSnapshots = {};
  let fallbackStream = null;
  let touchControlsOn = false;

  // Virtual on-screen gamepad state (HTML5 Standard Gamepad layout)
  const virtualPad = {
    buttons: 0,
    lx: 0.0,
    ly: 0.0,
    rx: 0.0,
    ry: 0.0,
    lt: 0.0,
    rt: 0.0,
  };

  async function loadHostInfo() {
    try {
      const res = await fetch("/api/info");
      const info = await res.json();
      const active = info.players.filter((p) => p.connected).length;
      hostBadge.textContent = `Host: ${info.host_name} • Players: ${active}/${info.max_players} • Video: ${info.video_backend}`;
    } catch (e) {
      hostBadge.textContent = "Could not reach host API.";
    }
  }

  function showError(msg) {
    pairError.textContent = msg;
    pairError.classList.remove("hidden");
  }

  function sendPacket(obj) {
    if (inputChannel && inputChannel.readyState === "open") {
      inputChannel.send(JSON.stringify(obj));
    }
  }

  function ensurePlaying() {
    videoEl.play().catch(() => {
      // Autoplay of audible video was blocked (rare, usually after reconnect):
      // ask the player to tap the video once.
      clickHint.textContent = "⚠ Tap the video once to start playback";
      clickHint.classList.remove("hidden");
    });
  }

  async function goFullscreenLandscape() {
    // Best effort: phones/tablets get fullscreen + landscape automatically.
    try {
      if (!document.fullscreenElement && streamScreen.requestFullscreen) {
        await streamScreen.requestFullscreen();
      }
      if (screen.orientation && screen.orientation.lock) {
        await screen.orientation.lock("landscape").catch(() => {});
      }
    } catch (_) {}
  }

  async function startWebRTC() {
    pc = new RTCPeerConnection({ iceServers: [] });

    let boundStream = null;
    pc.ontrack = (event) => {
      // Prefer the stream signaled by the host (msid); fall back to grouping
      // tracks ourselves for aiortc versions that don't emit msid.
      let stream = event.streams && event.streams[0];
      if (!stream) {
        if (!fallbackStream) fallbackStream = new MediaStream();
        fallbackStream.addTrack(event.track);
        stream = fallbackStream;
      }
      if (boundStream !== stream) {
        boundStream = stream;
        videoEl.srcObject = stream;
        ensurePlaying();
      }
    };

    // Surface connection problems instead of an infinite black screen.
    pc.onconnectionstatechange = () => {
      if (!pc) return; // intentional teardown (disconnect())
      const st = pc.connectionState;
      if (st === "failed") {
        showError("Connection failed — host unreachable or busy. Please re-pair.");
        disconnect();
      } else if (st === "disconnected") {
        netPill.textContent = "Reconnecting…";
      }
    };

    // Unordered, zero-retransmit DataChannel = UDP-like lowest latency for inputs
    inputChannel = pc.createDataChannel("input", {
      ordered: false,
      maxRetransmits: 0,
    });

    inputChannel.onopen = () => {
      startGamepadLoop();
      startStatsLoop();
    };

    inputChannel.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        if (msg.t === "abr") {
          abrPill.textContent = `${msg.auto ? "Auto" : "Manual"}: ${msg.height}p${msg.fps} (${(msg.bitrate_kbps / 1000).toFixed(1)} Mbps)`;
        }
      } catch (_) {}
    };

    pc.addTransceiver("video", { direction: "recvonly" });
    pc.addTransceiver("audio", { direction: "recvonly" });

    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);

    // Wait briefly for ICE gathering (direct LAN / Tailscale host candidates)
    await new Promise((resolve) => {
      if (pc.iceGatheringState === "complete") return resolve();
      const timeout = setTimeout(resolve, 1200);
      pc.onicegatheringstatechange = () => {
        if (pc.iceGatheringState === "complete") {
          clearTimeout(timeout);
          resolve();
        }
      };
    });

    const res = await fetch("/api/offer", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${authToken}`,
      },
      body: JSON.stringify({
        sdp: pc.localDescription.sdp,
        type: pc.localDescription.type,
      }),
    });

    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: "WebRTC handshake failed" }));
      throw new Error(err.detail || "WebRTC handshake failed");
    }

    const answer = await res.json();
    await pc.setRemoteDescription(new RTCSessionDescription({ sdp: answer.sdp, type: answer.type }));
  }

  function startStatsLoop() {
    if (statsTimer) clearInterval(statsTimer);
    statsTimer = setInterval(async () => {
      if (!pc) return;
      try {
        const stats = await pc.getStats();
        let rttMs = 0;
        let jitterMs = 0;
        let fps = 0;
        let packetsLost = 0;
        let packetsRecv = 0;

        stats.forEach((report) => {
          if (report.type === "candidate-pair" && report.state === "succeeded" && report.currentRoundTripTime != null) {
            rttMs = report.currentRoundTripTime * 1000;
          }
          if (report.type === "inbound-rtp" && report.kind === "video") {
            jitterMs = (report.jitter || 0) * 1000;
            fps = report.framesPerSecond || 0;
            packetsLost = report.packetsLost || 0;
            packetsRecv = report.packetsReceived || 0;
          }
        });

        // Skip until the link actually carries packets: before that, rtt/loss read
        // as 0, which the host ABR would misinterpret as a perfectly clean link.
        if (packetsRecv === 0 && rttMs === 0) {
          netPill.textContent = "Connecting…";
          return;
        }

        const deltaLost = Math.max(0, packetsLost - prevPacketsLost);
        const deltaRecv = Math.max(0, packetsRecv - prevPacketsRecv);
        prevPacketsLost = packetsLost;
        prevPacketsRecv = packetsRecv;
        const total = deltaLost + deltaRecv;
        const lossPct = total > 0 ? (deltaLost / total) * 100 : 0;

        netPill.textContent = `Ping: ${rttMs.toFixed(0)} ms | Loss: ${lossPct.toFixed(1)}% | ${fps.toFixed(0)} fps`;
        sendPacket({
          t: "stats",
          rtt: Number(rttMs.toFixed(1)),
          loss: Number(lossPct.toFixed(2)),
          jitter: Number(jitterMs.toFixed(1)),
          fps: Number(fps.toFixed(1)),
        });
      } catch (_) {}
    }, 1500);
  }

  function startGamepadLoop() {
    if (gamepadRaf) cancelAnimationFrame(gamepadRaf);
    const deadzone = (v) => (Math.abs(v) < 0.06 ? 0 : Number(v.toFixed(3)));
    const poll = () => {
      const pads = (navigator.getGamepads ? navigator.getGamepads() : []).filter(Boolean);
      const totalPads = pads.length + (touchControlsOn ? 1 : 0);
      padPill.textContent = `🎮 ${totalPads} Pad${totalPads === 1 ? "" : "s"}`;

      // Physical controllers (Bluetooth/USB — works great on Android too)
      pads.slice(0, 2).forEach((pad, idx) => {
        const targetSlot = pads.length > 1 ? idx + 1 : assignedSlot;
        let buttons = 0;
        for (let i = 0; i < Math.min(16, pad.buttons.length); i++) {
          if (pad.buttons[i] && pad.buttons[i].pressed) {
            buttons |= 1 << i;
          }
        }
        const payload = {
          t: "gp",
          slot: targetSlot,
          b: buttons,
          lx: deadzone(pad.axes[0] || 0),
          ly: deadzone(pad.axes[1] || 0),
          rx: deadzone(pad.axes[2] || 0),
          ry: deadzone(pad.axes[3] || 0),
          lt: Number((pad.buttons[6]?.value || 0).toFixed(3)),
          rt: Number((pad.buttons[7]?.value || 0).toFixed(3)),
        };
        const sig = JSON.stringify(payload);
        if (lastGamepadSnapshots[targetSlot] !== sig) {
          lastGamepadSnapshots[targetSlot] = sig;
          sendPacket(payload);
        }
      });

      // Virtual on-screen gamepad (touch devices)
      if (touchControlsOn) {
        const payload = {
          t: "gp",
          slot: assignedSlot,
          b: virtualPad.buttons,
          lx: virtualPad.lx,
          ly: virtualPad.ly,
          rx: virtualPad.rx,
          ry: virtualPad.ry,
          lt: virtualPad.lt,
          rt: virtualPad.rt,
        };
        const sig = JSON.stringify(payload);
        if (lastGamepadSnapshots[assignedSlot] !== sig) {
          lastGamepadSnapshots[assignedSlot] = sig;
          sendPacket(payload);
        }
      }

      gamepadRaf = requestAnimationFrame(poll);
    };
    gamepadRaf = requestAnimationFrame(poll);
  }

  /* ---------------------------------------------------------- */
  /* Virtual touch gamepad (Android phones & tablets)            */
  /* ---------------------------------------------------------- */

  function resetVirtualPad() {
    virtualPad.buttons = 0;
    virtualPad.lx = virtualPad.ly = virtualPad.rx = virtualPad.ry = 0.0;
    virtualPad.lt = virtualPad.rt = 0.0;
    lastGamepadSnapshots[assignedSlot] = null;
    touchLayer.querySelectorAll(".active").forEach((el) => el.classList.remove("active"));
    touchLayer.querySelectorAll(".stick-nub").forEach((nub) => {
      nub.style.transform = "translate(-50%, -50%)";
    });
  }

  function setTouchControls(on) {
    touchControlsOn = on;
    touchLayer.classList.toggle("hidden", !on);
    touchToggle.textContent = on ? "🎮 Hide" : "🎮 Controls";
    if (!on) resetVirtualPad();
  }

  touchToggle.addEventListener("click", () => setTouchControls(!touchControlsOn));

  // Digital buttons (bit index into the HTML5 Standard Gamepad mapping)
  touchLayer.querySelectorAll("[data-bit]").forEach((el) => {
    const bit = parseInt(el.dataset.bit, 10);
    el.addEventListener("pointerdown", (ev) => {
      ev.preventDefault();
      if (el.setPointerCapture) {
        try { el.setPointerCapture(ev.pointerId); } catch (_) {}
      }
      el.classList.add("active");
      virtualPad.buttons |= 1 << bit;
    });
    const release = () => {
      el.classList.remove("active");
      virtualPad.buttons &= ~(1 << bit);
    };
    el.addEventListener("pointerup", release);
    el.addEventListener("pointercancel", release);
    el.addEventListener("contextmenu", (ev) => ev.preventDefault());
  });

  // Analog triggers (digital press = full pull)
  touchLayer.querySelectorAll("[data-trigger]").forEach((el) => {
    const axis = el.dataset.trigger; // "lt" | "rt"
    el.addEventListener("pointerdown", (ev) => {
      ev.preventDefault();
      if (el.setPointerCapture) {
        try { el.setPointerCapture(ev.pointerId); } catch (_) {}
      }
      el.classList.add("active");
      virtualPad[axis] = 1.0;
    });
    const release = () => {
      el.classList.remove("active");
      virtualPad[axis] = 0.0;
    };
    el.addEventListener("pointerup", release);
    el.addEventListener("pointercancel", release);
    el.addEventListener("contextmenu", (ev) => ev.preventDefault());
  });

  // Analog thumbsticks (drag the nub; multi-touch safe via pointer capture)
  touchLayer.querySelectorAll(".stick").forEach((el) => {
    const isLeft = el.id === "stick-left";
    const nub = el.querySelector(".stick-nub");
    let activeId = null;

    const apply = (nx, ny) => {
      const dz = (v) => (Math.abs(v) < 0.06 ? 0 : Number(v.toFixed(3)));
      if (isLeft) {
        virtualPad.lx = dz(nx);
        virtualPad.ly = dz(ny);
      } else {
        virtualPad.rx = dz(nx);
        virtualPad.ry = dz(ny);
      }
    };

    const onMove = (ev) => {
      if (activeId !== ev.pointerId) return;
      const r = el.getBoundingClientRect();
      const cx = r.left + r.width / 2;
      const cy = r.top + r.height / 2;
      const max = r.width / 2;
      let dx = ev.clientX - cx;
      let dy = ev.clientY - cy;
      const len = Math.hypot(dx, dy);
      if (len > max) {
        dx = (dx / len) * max;
        dy = (dy / len) * max;
      }
      nub.style.transform = `translate(calc(-50% + ${dx}px), calc(-50% + ${dy}px))`;
      apply(dx / max, dy / max);
    };

    el.addEventListener("pointerdown", (ev) => {
      ev.preventDefault();
      activeId = ev.pointerId;
      if (el.setPointerCapture) {
        try { el.setPointerCapture(ev.pointerId); } catch (_) {}
      }
      el.classList.add("active");
      onMove(ev);
    });
    el.addEventListener("pointermove", onMove);
    const release = (ev) => {
      if (activeId !== ev.pointerId) return;
      activeId = null;
      el.classList.remove("active");
      nub.style.transform = "translate(-50%, -50%)";
      apply(0, 0);
    };
    el.addEventListener("pointerup", release);
    el.addEventListener("pointercancel", release);
    el.addEventListener("contextmenu", (ev) => ev.preventDefault());
  });

  /* ---------------------------------------------------------- */
  /* Keyboard & Mouse capture (desktop, Pointer Lock)            */
  /* ---------------------------------------------------------- */

  function isInputActive() {
    return !streamScreen.classList.contains("hidden") && document.pointerLockElement === videoStage;
  }

  videoStage.addEventListener("click", () => {
    // Retry playback if autoplay was blocked
    if (videoEl.paused) {
      videoEl.play().catch(() => {});
      clickHint.innerHTML = DEFAULT_HINT;
    }
    // Tap on touch devices toggles the controls; desktop captures the mouse
    if (!touchControlsOn && !document.pointerLockElement && videoStage.requestPointerLock) {
      videoStage.requestPointerLock();
    }
  });

  document.addEventListener("pointerlockchange", () => {
    const locked = document.pointerLockElement === videoStage;
    clickHint.classList.toggle("hidden", locked);
    lockBtn.textContent = locked ? "Mouse Captured (ESC)" : "Capture Mouse";
  });

  window.addEventListener("keydown", (e) => {
    if (!isInputActive()) return;
    if (e.repeat) return;
    e.preventDefault();
    sendPacket({ t: "key", c: e.code, d: true });
  });

  window.addEventListener("keyup", (e) => {
    if (!isInputActive()) return;
    e.preventDefault();
    sendPacket({ t: "key", c: e.code, d: false });
  });

  window.addEventListener("mousemove", (e) => {
    if (!isInputActive()) return;
    if (e.movementX !== 0 || e.movementY !== 0) {
      sendPacket({ t: "mm", dx: e.movementX, dy: e.movementY });
    }
  });

  window.addEventListener("mousedown", (e) => {
    if (!isInputActive()) return;
    e.preventDefault();
    sendPacket({ t: "mb", b: e.button, d: true });
  });

  window.addEventListener("mouseup", (e) => {
    if (!isInputActive()) return;
    e.preventDefault();
    sendPacket({ t: "mb", b: e.button, d: false });
  });

  window.addEventListener("wheel", (e) => {
    if (!isInputActive()) return;
    e.preventDefault();
    sendPacket({ t: "mw", dy: Math.sign(e.deltaY) * 120 });
  }, { passive: false });

  lockBtn.addEventListener("click", () => {
    if (videoStage.requestPointerLock) videoStage.requestPointerLock();
  });

  fsBtn.addEventListener("click", goFullscreenLandscape);

  qualitySelect.addEventListener("change", async () => {
    if (!authToken) return;
    await fetch("/api/quality", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${authToken}`,
      },
      body: JSON.stringify({ profile: qualitySelect.value }),
    });
  });

  function disconnect() {
    if (statsTimer) clearInterval(statsTimer);
    if (gamepadRaf) cancelAnimationFrame(gamepadRaf);
    statsTimer = null;
    gamepadRaf = null;
    if (pc) {
      pc.close();
      pc = null;
    }
    inputChannel = null;
    videoEl.srcObject = null;
    fallbackStream = null;
    prevPacketsLost = 0;
    prevPacketsRecv = 0;
    lastGamepadSnapshots = {};
    resetVirtualPad();
    streamScreen.classList.add("hidden");
    pairScreen.classList.remove("hidden");
    loadHostInfo();
  }

  disconnectBtn.addEventListener("click", disconnect);

  pairForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    pairError.classList.add("hidden");

    const preferredSlotVal = playerSlotSelect.value ? Number(playerSlotSelect.value) : null;
    try {
      const res = await fetch("/api/pair", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          pin: pinInput.value.trim(),
          player_name: playerNameInput.value.trim() || "Player",
          preferred_slot: preferredSlotVal,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        showError(data.detail || "Pairing failed.");
        return;
      }

      authToken = data.token;
      assignedSlot = data.player_slot;
      slotPill.textContent = `Player ${assignedSlot}`;
      abrPill.textContent = `Auto: ${data.abr.height}p${data.abr.fps}`;
      clickHint.innerHTML = DEFAULT_HINT;

      // Touch devices: auto-enable the on-screen gamepad and go fullscreen
      if (isTouchDevice && !touchControlsOn) setTouchControls(true);
      if (isTouchDevice) goFullscreenLandscape();

      pairScreen.classList.add("hidden");
      streamScreen.classList.remove("hidden");
      await startWebRTC();
    } catch (err) {
      showError(err.message || "Connection error.");
      disconnect();
    }
  });

  // Mouse capture is a desktop feature — hide it on touch devices
  if (isTouchDevice) {
    lockBtn.classList.add("hidden");
  }

  loadHostInfo();
})();
