package com.couchstream.client

import android.annotation.SuppressLint
import android.os.Bundle
import android.view.InputDevice
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.Spinner
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.MainScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import org.webrtc.PeerConnectionFactory
import org.webrtc.SurfaceViewRenderer

/**
 * CouchStream Android client — phone & Android TV.
 *
 * Flow: discover host (UDP broadcast or manual IP) -> pair with the 6-digit PIN
 * (POST /api/pair) -> WebRTC offer/answer exchange (POST /api/offer) -> video on
 * SurfaceViewRenderer + input over the "input" DataChannel.
 *
 * Physical gamepads (phone OTG / Bluetooth / TV remote-pads) use the event-driven
 * translator; phones without a pad get the on-screen [TouchControls] overlay.
 */
class MainActivity : AppCompatActivity() {

    private val scope = MainScope()

    private lateinit var setupScreen: ViewGroup
    private lateinit var streamScreen: ViewGroup
    private lateinit var btnDiscover: Button
    private lateinit var hostList: LinearLayout
    private lateinit var tvNoHosts: TextView
    private lateinit var etHostIp: EditText
    private lateinit var etPin: EditText
    private lateinit var etName: EditText
    private lateinit var spinSlot: Spinner
    private lateinit var btnConnect: Button
    private lateinit var tvStatus: TextView
    private lateinit var videoView: SurfaceViewRenderer
    private lateinit var tvStreamStatus: TextView
    private lateinit var btnDisconnect: Button
    private lateinit var btnToggleTouch: Button
    private lateinit var touchControls: TouchControls

    private var selectedHost: DiscoveredHost? = null
    private var session: WebRtcSession? = null
    private val translator = GamepadTranslator { obj -> sendInput(obj) }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        // Initialize libwebrtc once.
        PeerConnectionFactory.initialize(
            PeerConnectionFactory.InitializationOptions.builder(applicationContext)
                .setEnableInternalTracer(false)
                .createInitializationOptions()
        )

        setupScreen = findViewById(R.id.setupScreen)
        streamScreen = findViewById(R.id.streamScreen)
        btnDiscover = findViewById(R.id.btnDiscover)
        hostList = findViewById(R.id.hostList)
        tvNoHosts = findViewById(R.id.tvNoHosts)
        etHostIp = findViewById(R.id.etHostIp)
        etPin = findViewById(R.id.etPin)
        etName = findViewById(R.id.etName)
        spinSlot = findViewById(R.id.spinSlot)
        btnConnect = findViewById(R.id.btnConnect)
        tvStatus = findViewById(R.id.tvStatus)
        videoView = findViewById(R.id.videoView)
        tvStreamStatus = findViewById(R.id.tvStreamStatus)
        btnDisconnect = findViewById(R.id.btnDisconnect)
        btnToggleTouch = findViewById(R.id.btnToggleTouch)
        touchControls = findViewById(R.id.touchControls)

        btnDiscover.setOnClickListener { discoverHosts() }
        btnConnect.setOnClickListener { connectToHost() }
        btnDisconnect.setOnClickListener { disconnect() }
        btnToggleTouch.setOnClickListener {
            touchControls.enabled = !touchControls.enabled
            Toast.makeText(
                this,
                if (touchControls.enabled) "On-screen gamepad ON" else "On-screen gamepad OFF",
                Toast.LENGTH_SHORT
            ).show()
        }
        touchControls.enabled = false

        if (isTv()) {
            btnToggleTouch.visibility = android.view.View.GONE
            tvStatus.text = "TV mode: press Discover, pick a host, enter the PIN with the remote."
        }
    }

    private fun isTv(): Boolean =
        packageManager.hasSystemFeature("android.software.leanback")

    // ---------------- discovery ----------------

    private fun discoverHosts() {
        tvStatus.text = "Searching for CouchStream hosts on this network…"
        btnDiscover.isEnabled = false
        scope.launch {
            val hosts = HostDiscovery.discover()
            btnDiscover.isEnabled = true
            hostList.removeAllViews()
            if (hosts.isEmpty()) {
                tvNoHosts.visibility = TextView.VISIBLE
                tvStatus.text = "No hosts found — enter the host IP manually below."
            } else {
                tvNoHosts.visibility = TextView.GONE
                tvStatus.text = "Found ${hosts.size} host(s)."
                for (host in hosts) addHostRow(host)
            }
        }
    }

    private fun addHostRow(host: DiscoveredHost) {
        val row = Button(this)
        row.text = host.toString()
        row.isAllCaps = false
        row.backgroundTintList = android.content.res.ColorStateList.valueOf(0xFF3A4150.toInt())
        row.setTextColor(0xFFF2F4F7.toInt())
        row.setOnClickListener {
            selectedHost = host
            etHostIp.setText(host.ip)
            tvStatus.text = "Selected ${host.hostName}. Enter the PIN shown on the host screen."
            etPin.requestFocus()
        }
        hostList.addView(row)
    }

    // ---------------- pairing + streaming ----------------

    private fun connectToHost() {
        val pin = etPin.text.toString().trim()
        val ip = etHostIp.text.toString().trim().removePrefix("https://").removeSuffix("/")
        if (pin.length != 6 || !pin.all { it.isDigit() }) {
            tvStatus.text = "Enter the 6-digit PIN shown on the host."
            return
        }
        if (ip.isEmpty()) {
            tvStatus.text = "Pick a discovered host or type its IP."
            return
        }
        val preferredSlot = when (spinSlot.selectedItemPosition) {
            1 -> 1
            2 -> 2
            else -> null
        }
        val playerName = etName.text.toString().ifBlank { "Android" }
        val signaling = SignalingClient(ip)
        selectedHost = DiscoveredHost(ip, ip, 8443)

        tvStatus.text = getString(R.string.pairing)
        btnConnect.isEnabled = false

        scope.launch {
            try {
                val pair = withContext(Dispatchers.IO) { signaling.pair(pin, playerName, preferredSlot) }
                translator.assignedSlot = pair.playerSlot
                touchControls.slot = pair.playerSlot
                tvStatus.text = "Paired as Player ${pair.playerSlot}. Starting WebRTC…"
                startStream(signaling, pair)
            } catch (e: Exception) {
                tvStatus.text = "Pairing failed: ${e.message}"
            } finally {
                btnConnect.isEnabled = true
            }
        }
    }

    @SuppressLint("ClickableViewAccessibility")
    private suspend fun startStream(signaling: SignalingClient, pair: PairResult) {
        withContext(Dispatchers.Main) {
            setupScreen.visibility = ViewGroup.GONE
            streamScreen.visibility = ViewGroup.VISIBLE
            tvStreamStatus.text = getString(R.string.connecting)
        }

        try {
            session = WebRtcSession(
                context = this,
                signaling = signaling,
                token = pair.token,
                playerSlot = pair.playerSlot,
                videoView = videoView,
                onStatus = { msg -> runOnUiThread { tvStreamStatus.text = msg } },
                onAbr = { },
                onClosed = { runOnUiThread { disconnect() } },
            ).also { it.connect() }
        } catch (e: Exception) {
            tvStatus.text = "Stream error: ${e.message}"
            disconnect()
        }
    }

    private fun sendInput(obj: JSONObject) {
        session?.inputSender(obj)
    }

    private fun disconnect() {
        session?.close()
        session = null
        translator.releaseAll()
        touchControls.releaseAll()
        runOnUiThread {
            streamScreen.visibility = ViewGroup.GONE
            setupScreen.visibility = ViewGroup.VISIBLE
            tvStatus.text = "Disconnected."
        }
    }

    // ---------------- hardware gamepad / TV remote ----------------

    override fun onKeyDown(keyCode: Int, event: KeyEvent): Boolean {
        if (streamScreen.visibility == ViewGroup.VISIBLE && translator.onKeyEvent(event)) return true
        return super.onKeyDown(keyCode, event)
    }

    override fun onKeyUp(keyCode: Int, event: KeyEvent): Boolean {
        if (streamScreen.visibility == ViewGroup.VISIBLE && translator.onKeyEvent(event)) return true
        return super.onKeyUp(keyCode, event)
    }

    override fun dispatchGenericMotionEvent(event: MotionEvent): Boolean {
        if (streamScreen.visibility == ViewGroup.VISIBLE &&
            (event.source and InputDevice.SOURCE_CLASS_JOYSTICK) != 0 &&
            translator.onMotionEvent(event)
        ) return true
        return super.dispatchGenericMotionEvent(event)
    }

    override fun onDestroy() {
        disconnect()
        super.onDestroy()
    }
}
