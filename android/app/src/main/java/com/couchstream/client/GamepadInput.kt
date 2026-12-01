package com.couchstream.client

import android.view.KeyEvent
import android.view.MotionEvent
import android.view.InputDevice

/**
 * Maps Android gamepad/keyboard events onto the CouchStream input protocol
 * consumed by couchstream/input_driver.py `TwoPlayerInputRouter.handle_packet`.
 *
 * Wire format (DataChannel "input", unordered/zero-retransmit JSON):
 *   gamepad  {"t":"gp","slot":1,"b":<bitmask>,"lx":..,"ly":..,"rx":..,"ry":..,"lt":..,"rt":..}
 *   keyboard {"t":"key","c":"KeyW","d":true}
 *   mouse    {"t":"mm","dx":..,"dy":..} / {"t":"mb","b":0,"d":true} / {"t":"mw","dy":..}
 *
 * Button bitmask (matches host BTN_* constants):
 *   0=A 1=B 2=X 3=Y 4=LB 5=RB 6=LT 7=RT 8=Back 9=Start 10=L3 11=R3 12=Up 13=Down 14=Left 15=Right
 */
object InputProtocol {

    const val BTN_A = 1 shl 0
    const val BTN_B = 1 shl 1
    const val BTN_X = 1 shl 2
    const val BTN_Y = 1 shl 3
    const val BTN_LB = 1 shl 4
    const val BTN_RB = 1 shl 5
    const val BTN_LT = 1 shl 6
    const val BTN_RT = 1 shl 7
    const val BTN_BACK = 1 shl 8
    const val BTN_START = 1 shl 9
    const val BTN_L3 = 1 shl 10
    const val BTN_R3 = 1 shl 11
    const val BTN_DPAD_UP = 1 shl 12
    const val BTN_DPAD_DOWN = 1 shl 13
    const val BTN_DPAD_LEFT = 1 shl 14
    const val BTN_DPAD_RIGHT = 1 shl 15
}

/** Mutable state of one connected physical gamepad. */
class GamepadState(
    var slot: Int = 1,
    var buttons: Int = 0,
    var lx: Float = 0f,
    var ly: Float = 0f,
    var rx: Float = 0f,
    var ry: Float = 0f,
    var lt: Float = 0f,
    var rt: Float = 0f,
)

/**
 * Event-driven gamepad translator: feed Android KeyEvent/MotionEvent in, get a
 * [GamepadState] delta out. Full-state updates are sent only when something
 * changed, keeping DataChannel traffic minimal.
 */
class GamepadTranslator(private val onPacket: (JSONObject) -> Unit) {

    private val states = HashMap<Int, GamepadState>() // deviceId -> state
    var assignedSlot: Int = 1

    /** Feed a key event; returns true if it was a gamepad button we consumed. */
    fun onKeyEvent(event: KeyEvent): Boolean {
        val device = event.device ?: return false
        if ((device.sources and InputDevice.SOURCE_GAMEPAD) == 0 &&
            (device.sources and InputDevice.SOURCE_DPAD) == 0
        ) return false

        val st = stateFor(device.id, device)
        val bit = when (event.keyCode) {
            KeyEvent.KEYCODE_BUTTON_A -> InputProtocol.BTN_A
            KeyEvent.KEYCODE_BUTTON_B -> InputProtocol.BTN_B
            KeyEvent.KEYCODE_BUTTON_X -> InputProtocol.BTN_X
            KeyEvent.KEYCODE_BUTTON_Y -> InputProtocol.BTN_Y
            KeyEvent.KEYCODE_BUTTON_L1 -> InputProtocol.BTN_LB
            KeyEvent.KEYCODE_BUTTON_R1 -> InputProtocol.BTN_RB
            KeyEvent.KEYCODE_BUTTON_L2 -> InputProtocol.BTN_LT
            KeyEvent.KEYCODE_BUTTON_R2 -> InputProtocol.BTN_RT
            KeyEvent.KEYCODE_BUTTON_SELECT, KeyEvent.KEYCODE_BACK -> InputProtocol.BTN_BACK
            KeyEvent.KEYCODE_BUTTON_START -> InputProtocol.BTN_START
            KeyEvent.KEYCODE_BUTTON_THUMBL -> InputProtocol.BTN_L3
            KeyEvent.KEYCODE_BUTTON_THUMBR -> InputProtocol.BTN_R3
            KeyEvent.KEYCODE_DPAD_UP -> InputProtocol.BTN_DPAD_UP
            KeyEvent.KEYCODE_DPAD_DOWN -> InputProtocol.BTN_DPAD_DOWN
            KeyEvent.KEYCODE_DPAD_LEFT -> InputProtocol.BTN_DPAD_LEFT
            KeyEvent.KEYCODE_DPAD_RIGHT -> InputProtocol.BTN_DPAD_RIGHT
            else -> return false
        }
        if (event.action == KeyEvent.ACTION_DOWN) st.buttons = st.buttons or bit
        else st.buttons = st.buttons and bit.inv()
        sendIfChanged(st)
        return true
    }

    /** Feed a motion event (sticks + triggers). */
    fun onMotionEvent(event: MotionEvent): Boolean {
        val device = event.device ?: return false
        if ((device.sources and InputDevice.SOURCE_CLASS_JOYSTICK) == 0) return false

        val st = stateFor(device.id, device)
        st.lx = event.getAxisValue(MotionEvent.AXIS_X).deadZone()
        st.ly = event.getAxisValue(MotionEvent.AXIS_Y).deadZone()
        st.rx = event.getAxisValue(MotionEvent.AXIS_Z).deadZone()
        st.ry = event.getAxisValue(MotionEvent.AXIS_RZ).deadZone()

        // Triggers come as GAS/BRAKE or RTRIGGER/LTRIGGER depending on vendor.
        val gas = maxOf(event.getAxisValue(MotionEvent.AXIS_GAS), event.getAxisValue(MotionEvent.AXIS_RTRIGGER))
        val brake = maxOf(event.getAxisValue(MotionEvent.AXIS_BRAKE), event.getAxisValue(MotionEvent.AXIS_LTRIGGER))
        st.rt = gas.coerceIn(0f, 1f)
        st.lt = brake.coerceIn(0f, 1f)

        // Some pads report hat-style D-pad through axis values, not key events.
        val hatX = event.getAxisValue(MotionEvent.AXIS_HAT_X)
        val hatY = event.getAxisValue(MotionEvent.AXIS_HAT_Y)
        if (hatX != 0f || hatY != 0f) {
            st.buttons = st.buttons and (InputProtocol.BTN_DPAD_UP or InputProtocol.BTN_DPAD_DOWN or
                    InputProtocol.BTN_DPAD_LEFT or InputProtocol.BTN_DPAD_RIGHT).inv()
            if (hatX < -0.5f) st.buttons = st.buttons or InputProtocol.BTN_DPAD_LEFT
            if (hatX > 0.5f) st.buttons = st.buttons or InputProtocol.BTN_DPAD_RIGHT
            if (hatY < -0.5f) st.buttons = st.buttons or InputProtocol.BTN_DPAD_UP
            if (hatY > 0.5f) st.buttons = st.buttons or InputProtocol.BTN_DPAD_DOWN
        }

        // Analog triggers also set the LT/RT bitmask bits so legacy games see a press.
        if (st.lt > 0.5f) st.buttons = st.buttons or InputProtocol.BTN_LT else
            st.buttons = st.buttons and InputProtocol.BTN_LT.inv()
        if (st.rt > 0.5f) st.buttons = st.buttons or InputProtocol.BTN_RT else
            st.buttons = st.buttons and InputProtocol.BTN_RT.inv()

        sendIfChanged(st)
        return true
    }

    private fun stateFor(deviceId: Int, device: InputDevice): GamepadState {
        return states.getOrPut(deviceId) {
            GamepadState(slot = assignedSlot)
        }
    }

    private fun sendIfChanged(st: GamepadState) {
        val last = lastSent[st.slot]
        val changed = last == null ||
            last.buttons != st.buttons ||
            Math.abs(last.lx - st.lx) > 0.01f || Math.abs(last.ly - st.ly) > 0.01f ||
            Math.abs(last.rx - st.rx) > 0.01f || Math.abs(last.ry - st.ry) > 0.01f ||
            Math.abs(last.lt - st.lt) > 0.02f || Math.abs(last.rt - st.rt) > 0.02f
        if (changed) {
            lastSent[st.slot] = GamepadState(
                slot = st.slot, buttons = st.buttons,
                lx = st.lx, ly = st.ly, rx = st.rx, ry = st.ry, lt = st.lt, rt = st.rt,
            )
            onPacket(gamepadJson(st))
        }
    }

    private val lastSent = HashMap<Int, GamepadState>()

    /** Send neutral state (release all) for every tracked pad. */
    fun releaseAll() {
        for (st in states.values) {
            st.buttons = 0
            st.lx = 0f; st.ly = 0f; st.rx = 0f; st.ry = 0f; st.lt = 0f; st.rt = 0f
            onPacket(gamepadJson(st))
        }
        lastSent.clear()
    }

    companion object {
        private fun Float.deadZone(dead: Float = 0.08f): Float {
            val v = this.coerceIn(-1f, 1f)
            return if (Math.abs(v) < dead) 0f else (v - Math.signum(v) * dead) / (1f - dead)
        }

        fun gamepadJson(st: GamepadState): JSONObject = JSONObject().apply {
            put("t", "gp")
            put("slot", st.slot)
            put("b", st.buttons)
            put("lx", Math.round(st.lx * 1000f) / 1000.0)
            put("ly", Math.round(st.ly * 1000f) / 1000.0)
            put("rx", Math.round(st.rx * 1000f) / 1000.0)
            put("ry", Math.round(st.ry * 1000f) / 1000.0)
            put("lt", Math.round(st.lt * 1000f) / 1000.0)
            put("rt", Math.round(st.rt * 1000f) / 1000.0)
        }

        /** Android KeyEvent -> browser-style KeyboardEvent.code for the host. */
        fun keyJson(code: String, down: Boolean): JSONObject = JSONObject()
            .put("t", "key")
            .put("c", code)
            .put("d", down)
    }
}
