package com.couchstream.client

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RadialGradient
import android.graphics.Shader
import android.os.Vibrator
import android.view.MotionEvent
import android.view.View

/**
 * On-screen virtual gamepad overlay for phones (no physical controller).
 *
 * Layout: left half = analog stick, right half = A/B/X/Y cluster,
 * top-right corner triggers (LT/RT), plus Start/Back in the middle.
 * Only mirrors the JSON protocol in [InputProtocol]; host-side injection is
 * identical to a physical pad.
 */
class TouchControls(context: Context, private val sendPacket: (org.json.JSONObject) -> Unit) : View(context) {

    var enabled: Boolean = true
        set(value) {
            field = value
            visibility = if (value) VISIBLE else GONE
        }

    var slot: Int = 1

    // Virtual stick state
    private var stickId = -1
    private var stickCx = 0f
    private var stickCy = 0f
    private var stickLx = 0f
    private var stickLy = 0f

    // Held face buttons
    private val held = HashMap<Int, Int>() // pointerId -> button bit
    private var currentButtons = 0

    private val stickPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = 3f
        color = Color.argb(110, 255, 255, 255)
    }
    private val knobPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
        color = Color.argb(90, 232, 165, 45)
    }
    private val labelPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(190, 255, 255, 255)
        textSize = 44f
        textAlign = Paint.Align.CENTER
    }
    private val fillPaint = Paint(Paint.ANTI_ALIAS_FLAG)

    private val vibrator = context.getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator

    private val faceButtons = listOf(
        ButtonDef("A", InputProtocol.BTN_A, 0f, 1f),
        ButtonDef("B", InputProtocol.BTN_B, 1f, 0.55f),
        ButtonDef("X", InputProtocol.BTN_X, -1f, 0.55f),
        ButtonDef("Y", InputProtocol.BTN_Y, 0f, 0.1f),
    )

    private class ButtonDef(val label: String, val bit: Int, val dx: Float, val dy: Float)

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        if (!enabled) return

        val h = height.toFloat()
        val w = width.toFloat()

        // Left stick
        val cx = if (stickCx != 0f) stickCx else w * 0.16f
        val cy = if (stickCy != 0f) stickCy else h * 0.72f
        val r = Math.min(w, h) * 0.10f
        canvas.drawCircle(cx, cy, r, stickPaint)
        canvas.drawCircle(cx + stickLx * r * 0.7f, cy + stickLy * r * 0.7f, r * 0.42f, knobPaint)

        // Face buttons (right side)
        val bx = w * 0.86f
        val by = h * 0.72f
        val br = Math.min(w, h) * 0.055f
        for (b in faceButtons) {
            val px = bx + b.dx * br * 2.1f
            val py = by + b.dy * br * 2.1f
            val pressed = (currentButtons and b.bit) != 0
            fillPaint.shader = RadialGradient(px, py, br, if (pressed) Color.argb(200, 232, 165, 45) else Color.argb(60, 255, 255, 255), Color.argb(if (pressed) 170 else 40, 40, 44, 52), Shader.TileMode.CLAMP)
            canvas.drawCircle(px, py, br, fillPaint)
            fillPaint.shader = null
            canvas.drawText(b.label, px, py + 14f, labelPaint)
        }

        // Triggers top corners
        val tr = Math.min(w, h) * 0.045f
        val pressedLt = (currentButtons and InputProtocol.BTN_LT) != 0
        val pressedRt = (currentButtons and InputProtocol.BTN_RT) != 0
        fillPaint.color = if (pressedLt) Color.argb(190, 232, 165, 45) else Color.argb(70, 255, 255, 255)
        canvas.drawCircle(w * 0.09f, h * 0.14f, tr, fillPaint)
        canvas.drawText("LT", w * 0.09f, h * 0.14f + 14f, labelPaint)
        fillPaint.color = if (pressedRt) Color.argb(190, 232, 165, 45) else Color.argb(70, 255, 255, 255)
        canvas.drawCircle(w * 0.91f, h * 0.14f, tr, fillPaint)
        canvas.drawText("RT", w * 0.91f, h * 0.14f + 14f, labelPaint)

        // Start / Back center
        val mr = Math.min(w, h) * 0.03f
        val pressedStart = (currentButtons and InputProtocol.BTN_START) != 0
        val pressedBack = (currentButtons and InputProtocol.BTN_BACK) != 0
        fillPaint.color = if (pressedStart) Color.argb(190, 78, 210, 120) else Color.argb(70, 255, 255, 255)
        canvas.drawCircle(w * 0.55f, h * 0.5f, mr, fillPaint)
        canvas.drawText("ST", w * 0.55f, h * 0.5f + 12f, labelPaint)
        fillPaint.color = if (pressedBack) Color.argb(190, 78, 210, 120) else Color.argb(70, 255, 255, 255)
        canvas.drawCircle(w * 0.45f, h * 0.5f, mr, fillPaint)
        canvas.drawText("BK", w * 0.45f, h * 0.5f + 12f, labelPaint)
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (!enabled) return false
        val w = width.toFloat()
        val h = height.toFloat()
        val faceZoneX = w * 0.72f
        val stickZoneX = w * 0.34f

        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN, MotionEvent.ACTION_POINTER_DOWN -> {
                val idx = event.actionIndex
                val pid = event.getPointerId(idx)
                val x = event.getX(idx)
                val y = event.getY(idx)
                val bit = hitFaceButton(x, y, w, h)
                if (bit != 0) {
                    held[pid] = bit
                    currentButtons = currentButtons or bit
                    press(bit, true)
                    vibrate()
                } else if (x < stickZoneX) {
                    if (stickId == -1) {
                        stickId = pid
                        stickCx = x
                        stickCy = y
                    }
                }
            }
            MotionEvent.ACTION_MOVE -> {
                for (i in 0 until event.pointerCount) {
                    val pid = event.getPointerId(i)
                    val x = event.getX(i)
                    val y = event.getY(i)
                    if (pid == stickId) {
                        val r = Math.min(w, h) * 0.10f
                        var dx = (x - stickCx) / r
                        var dy = (y - stickCy) / r
                        val mag = Math.sqrt((dx * dx + dy * dy).toDouble()).toFloat()
                        if (mag > 1f) { dx /= mag; dy /= mag }
                        stickLx = dx
                        stickLy = dy
                        sendFull()
                    } else if (x > faceZoneX) {
                        // sliding between face buttons (common gesture)
                        val bit = hitFaceButton(x, y, w, h)
                        val prev = held[pid] ?: 0
                        if (bit != prev) {
                            if (prev != 0) { currentButtons = currentButtons and prev.inv(); press(prev, false) }
                            if (bit != 0) { held[pid] = bit; currentButtons = currentButtons or bit; press(bit, true); vibrate() }
                            else held.remove(pid)
                        }
                    }
                }
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_POINTER_UP -> {
                val idx = event.actionIndex
                val pid = event.getPointerId(idx)
                if (pid == stickId) {
                    stickId = -1
                    stickLx = 0f; stickLy = 0f
                    sendFull()
                }
                val bit = held.remove(pid)
                if (bit != null && bit != 0) {
                    currentButtons = currentButtons and bit.inv()
                    press(bit, false)
                }
            }
            MotionEvent.ACTION_CANCEL -> {
                stickId = -1; stickLx = 0f; stickLy = 0f
                for (bit in held.values) {
                    currentButtons = currentButtons and bit.inv()
                    press(bit, false)
                }
                held.clear()
            }
        }
        invalidate()
        return true
    }

    private fun hitFaceButton(x: Float, y: Float, w: Float, h: Float): Int {
        val bx = w * 0.86f
        val by = h * 0.72f
        val br = Math.min(w, h) * 0.055f
        for (b in faceButtons) {
            val px = bx + b.dx * br * 2.1f
            val py = by + b.dy * br * 2.1f
            if (Math.hypot((x - px).toDouble(), (y - py).toDouble()) <= br * 1.35) return b.bit
        }
        // triggers
        val tr = Math.min(w, h) * 0.045f
        if (Math.hypot((x - w * 0.09f).toDouble(), (y - h * 0.14f).toDouble()) <= tr * 1.5) return InputProtocol.BTN_LT
        if (Math.hypot((x - w * 0.91f).toDouble(), (y - h * 0.14f).toDouble()) <= tr * 1.5) return InputProtocol.BTN_RT
        // start / back
        val mr = Math.min(w, h) * 0.03f
        if (Math.hypot((x - w * 0.55f).toDouble(), (y - h * 0.5f).toDouble()) <= mr * 1.6) return InputProtocol.BTN_START
        if (Math.hypot((x - w * 0.45f).toDouble(), (y - h * 0.5f).toDouble()) <= mr * 1.6) return InputProtocol.BTN_BACK
        return 0
    }

    private fun press(bit: Int, down: Boolean) {
        // The full state (buttons + stick) is re-sent on every press so the host
        // always mirrors the latest touch snapshot, exactly like a physical pad.
        val st = GamepadState(slot = slot, buttons = currentButtons, lx = stickLx, ly = stickLy)
        sendPacket(GamepadTranslator.gamepadJson(st))
    }

    private fun sendFull() {
        val st = GamepadState(slot = slot, buttons = currentButtons, lx = stickLx, ly = stickLy)
        sendPacket(GamepadTranslator.gamepadJson(st))
    }

    private fun vibrate() {
        runCatching { vibrator?.vibrate(12) }
    }

    /** Release everything when leaving the stream screen. */
    fun releaseAll() {
        currentButtons = 0
        stickLx = 0f; stickLy = 0f
        held.clear()
        sendFull()
    }
}
