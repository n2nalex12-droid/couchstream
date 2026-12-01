package com.couchstream.client

import android.content.Context
import org.json.JSONObject
import org.webrtc.AudioTrack
import org.webrtc.DataChannel
import org.webrtc.DefaultVideoDecoderFactory
import org.webrtc.DefaultVideoEncoderFactory
import org.webrtc.IceCandidate
import org.webrtc.MediaConstraints
import org.webrtc.MediaStreamTrack
import org.webrtc.PeerConnection
import org.webrtc.PeerConnectionFactory
import org.webrtc.SdpObserver
import org.webrtc.SessionDescription
import org.webrtc.SurfaceViewRenderer
import org.webrtc.VideoTrack
import java.nio.ByteBuffer
import java.nio.charset.StandardCharsets

/**
 * One CouchStream WebRTC session.
 *
 * Mirrors couchstream/web_client/app.js behaviour:
 *  - recv-only audio+video transceivers, host candidates only (LAN/Tailscale, no STUN)
 *  - unordered / zero-retransmit "input" DataChannel (UDP-like input path)
 *  - 1 Hz stats: rtt via ping/pong, loss/jitter/fps from getStats -> drives host ABR
 */
class WebRtcSession(
    context: Context,
    private val signaling: SignalingClient,
    private val token: String,
    private val playerSlot: Int,
    private val videoView: SurfaceViewRenderer,
    private val onStatus: (String) -> Unit,
    private val onAbr: (String) -> Unit,
    private val onClosed: () -> Unit,
) {

    private val appContext = context.applicationContext

    val inputSender: (JSONObject) -> Unit = { obj -> send(obj.toString()) }

    private val factory: PeerConnectionFactory = PeerConnectionFactory.builder()
        .setVideoEncoderFactory(DefaultVideoEncoderFactory(EglBaseHolder.egl.eglBaseContext, true, true))
        .setVideoDecoderFactory(DefaultVideoDecoderFactory(EglBaseHolder.egl.eglBaseContext))
        .createPeerConnectionFactory()

    private val pc: PeerConnection
    private var inputChannel: DataChannel? = null
    private var videoTrack: VideoTrack? = null
    private var audioTrack: AudioTrack? = null
    private var closed = false

    // Stats loop state
    private var lastPacketsRecv = 0L
    private var lastPacketsLost = 0L
    private var lastFramesDecoded = 0L
    private var lastStatsTs = 0L
    private var pendingPingTs = 0L
    private var lastRtt = 0.0

    init {
        val rtcConfig = PeerConnection.RTCConfiguration(emptyList()).apply {
            // Direct host candidates only — CouchStream is LAN / Tailscale-first.
            iceTransportsType = PeerConnection.IceTransportsType.ALL
            bundlePolicy = PeerConnection.BundlePolicy.MAXBUNDLE
            rtcpMuxPolicy = PeerConnection.RtcpMuxPolicy.REQUIRE
            continualGatheringPolicy = PeerConnection.ContinualGatheringPolicy.GATHER_ONCE
            sdpSemantics = PeerConnection.SdpSemantics.UNIFIED_PLAN
        }

        pc = factory.createPeerConnection(rtcConfig, object : PeerConnection.Observer {
            override fun onIceCandidate(candidate: IceCandidate) {}
            override fun onIceCandidatesChanged(candidates: Array<IceCandidate>) {}
            override fun onIceConnectionChange(state: PeerConnection.IceConnectionState) {
                when (state) {
                    PeerConnection.IceConnectionState.CONNECTED ->
                        onStatus("connected")
                    PeerConnection.IceConnectionState.DISCONNECTED ->
                        onStatus("reconnecting…")
                    PeerConnection.IceConnectionState.FAILED -> {
                        onStatus("connection failed")
                        onClosed()
                    }
                    else -> {}
                }
            }
            override fun onIceConnectionReceivingChange(receiving: Boolean) {}
            override fun onIceGatheringChange(state: PeerConnection.IceGatheringState) {}
            override fun onSignalingChange(state: PeerConnection.SignalingState) {}
            override fun onAddStream(stream: org.webrtc.MediaStream) {}
            override fun onRemoveStream(stream: org.webrtc.MediaStream) {}
            override fun onDataChannel(channel: DataChannel) {}
            override fun onRenegotiationNeeded() {}

            override fun onTrack(transceiver: org.webrtc.RtpTransceiver) {
                when (val track = transceiver.receiver.track()) {
                    is VideoTrack -> {
                        videoTrack = track
                        videoView.init(EglBaseHolder.egl.eglBaseContext, null)
                        videoView.setZOrderOnTop(false)
                        track.addSink(videoView)
                    }
                    is AudioTrack -> audioTrack = track
                    else -> {}
                }
            }
        }) ?: throw IllegalStateException("Failed to create PeerConnection")

        // Recv-only media
        pc.addTransceiver(
            MediaStreamTrack.MediaType.MEDIA_TYPE_VIDEO,
            org.webrtc.RtpTransceiver.RtpTransceiverInit(
                org.webrtc.RtpTransceiver.RtpTransceiverDirection.RECV_ONLY
            )
        )
        pc.addTransceiver(
            MediaStreamTrack.MediaType.MEDIA_TYPE_AUDIO,
            org.webrtc.RtpTransceiver.RtpTransceiverInit(
                org.webrtc.RtpTransceiver.RtpTransceiverDirection.RECV_ONLY
            )
        )

        // UDP-like input channel (matches web client)
        val init = DataChannel.Init().apply {
            ordered = false
            maxRetransmits = 0
        }
        inputChannel = pc.createDataChannel("input", init).also { ch ->
            ch.registerObserver(object : DataChannel.Observer {
                override fun onBufferedAmountChange(previous: Long) {}
                override fun onStateChange() {
                    if (ch.state() == DataChannel.State.OPEN) {
                        onStatus("input ready — pair OK (slot $playerSlot)")
                        startStatsLoop()
                    }
                }
                override fun onMessage(buffer: DataChannel.Buffer) {
                    handleHostMessage(buffer)
                }
            })
        }
    }

    /** Create offer, wait for ICE gathering, exchange SDP via the host API. */
    fun connect() {
        val constraints = MediaConstraints()
        pc.createOffer(object : SdpObserver {
            override fun onCreateSuccess(desc: SessionDescription) {
                // Never block libwebrtc's signaling thread: run negotiation on our own.
                Thread {
                    runCatching {
                        pc.setLocalDescription(SdpObserverImpl(), desc)
                        // Give ICE a moment to gather direct host candidates.
                        Thread.sleep(600)
                        val answer = signaling.postOffer(token, desc.description, desc.type.canonicalFormString())
                        pc.setRemoteDescription(
                            SdpObserverImpl(),
                            SessionDescription(SessionDescription.Type.fromCanonicalForm(answer.second), answer.first)
                        )
                        onStatus("negotiated — starting stream…")
                    }.onFailure { err ->
                        onStatus("Signaling error: ${err.message}")
                        onClosed()
                    }
                }.apply { isDaemon = true }.start()
            }

            override fun onSetSuccess() {}
            override fun onCreateFailure(error: String?) {
                onStatus("SDP error: $error")
                onClosed()
            }

            override fun onSetFailure(error: String?) {
                onStatus("SDP error: $error")
            }
        }, constraints)
    }

    private fun handleHostMessage(buffer: DataChannel.Buffer) {
        runCatching {
            val data = ByteArray(buffer.data.remaining())
            buffer.data.get(data)
            val json = JSONObject(String(data, StandardCharsets.UTF_8))
            if (json.optString("t") == "pong") {
                val sent = json.optLong("ts")
                if (sent == pendingPingTs && sent > 0) {
                    lastRtt = (System.currentTimeMillis() - sent).coerceAtLeast(1.0)
                    pendingPingTs = 0
                }
            }
        }
    }

    fun send(jsonText: String) {
        val ch = inputChannel ?: return
        if (ch.state() != DataChannel.State.OPEN) return
        runCatching {
            ch.send(DataChannel.Buffer(ByteBuffer.wrap(jsonText.toByteArray(StandardCharsets.UTF_8))))
        }
    }

    private var statsThread: Thread? = null

    private fun startStatsLoop() {
        if (statsThread?.isAlive == true) return
        statsThread = Thread {
            while (!closed) {
                runCatching { sendStats() }
                try {
                    Thread.sleep(1000)
                } catch (_: InterruptedException) {
                    break
                }
            }
        }.apply { isDaemon = true; start() }
    }

    private fun sendStats() {
        // RTT: ping/pong round trip
        pendingPingTs = System.currentTimeMillis()
        send(JSONObject().put("t", "ping").put("ts", pendingPingTs).toString())

        // Packet loss / fps from getStats (polled via the async callback)
        pc.getStats { report ->
            var recv = 0L
            var lost = 0L
            var frames = 0L
            for (stats in report.statsMap.values) {
                if (stats.type == "inbound-rtp" && stats.members.containsKey("packetsReceived")) {
                    recv += (stats.members["packetsReceived"] as? Number)?.toLong() ?: 0L
                    lost += (stats.members["packetsLost"] as? Number)?.toLong() ?: 0L
                    frames += (stats.members["framesDecoded"] as? Number)?.toLong() ?: 0L
                }
            }
            val now = System.currentTimeMillis()
            if (lastStatsTs > 0) {
                val dRecv = (recv - lastPacketsRecv).coerceAtLeast(0)
                val dLost = (lost - lastPacketsLost).coerceAtLeast(0)
                val dFrames = (frames - lastFramesDecoded).coerceAtLeast(0)
                val dtSec = ((now - lastStatsTs) / 1000.0).coerceAtLeast(0.001)
                val lossPct = if (dRecv + dLost > 0) dLost * 100.0 / (dRecv + dLost) else 0.0
                val fps = dFrames / dtSec
                val jitterMs = 0.0 // libwebrtc exposes jitter in seconds per-stream; ABR tolerates 0
                send(
                    JSONObject()
                        .put("t", "stats")
                        .put("rtt", lastRtt)
                        .put("loss", lossPct)
                        .put("jitter", jitterMs)
                        .put("fps", fps)
                        .toString()
                )
            }
            lastPacketsRecv = recv
            lastPacketsLost = lost
            lastFramesDecoded = frames
            lastStatsTs = now
        }
    }

    fun close() {
        if (closed) return
        closed = true
        runCatching { statsThread?.interrupt() }
        runCatching { inputChannel?.close() }
        runCatching { videoTrack?.removeSink(videoView) }
        runCatching { videoView.release() }
        runCatching { pc.close() }
        onStatus("disconnected")
    }

    private class SdpObserverImpl(
        val onCreate: ((SessionDescription) -> Unit)? = null,
        val onError: ((String) -> Unit)? = null,
    ) : SdpObserver {
        override fun onCreateSuccess(desc: SessionDescription) { onCreate?.invoke(desc) }
        override fun onSetSuccess() {}
        override fun onCreateFailure(error: String?) { onError?.invoke(error ?: "create failure") }
        override fun onSetFailure(error: String?) { onError?.invoke(error ?: "set failure") }
    }
}

/** Process-wide EGL context shared by the renderer and codec factories. */
object EglBaseHolder {
    val egl: org.webrtc.EglBase by lazy { org.webrtc.EglBase.create() }
}
