package com.couchstream.client

import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.util.concurrent.TimeUnit

/** Result of the PIN pairing step. */
data class PairResult(val token: String, val playerSlot: Int)

/**
 * HTTPS signaling calls to the CouchStream host (couchstream/signaling.py).
 *
 *  - POST /api/pair    {pin, player_name, preferred_slot}  -> {token, player_slot, abr, message}
 *  - POST /api/offer   {sdp, type} + Bearer token          -> {sdp, type} (answer)
 *  - POST /api/quality {profile}  + Bearer token           -> {abr}
 *
 * TLS uses the self-signed trust manager from [TrustSelfSigned] — LAN-only.
 */
class SignalingClient(hostIp: String, httpsPort: Int = 8443) {

    private val base = "https://$hostIp:$httpsPort"

    private val http: OkHttpClient = TrustSelfSigned.apply(
        OkHttpClient.Builder()
            .connectTimeout(6, TimeUnit.SECONDS)
            .readTimeout(15, TimeUnit.SECONDS)
            .writeTimeout(15, TimeUnit.SECONDS)
    ).build()

    /** Exchange the 6-digit PIN for a bearer token. */
    fun pair(pin: String, playerName: String, preferredSlot: Int?): PairResult {
        val body = JSONObject().apply {
            put("pin", pin)
            put("player_name", playerName.ifBlank { "Android" })
            if (preferredSlot != null) put("preferred_slot", preferredSlot)
        }.toString().toRequestBody("application/json".toMediaType())

        val req = Request.Builder().url("$base/api/pair").post(body).build()
        http.newCall(req).execute().use { resp ->
            val text = resp.body?.string().orEmpty()
            if (!resp.isSuccessful) {
                val detail = runCatching { JSONObject(text).optString("detail") }.getOrNull()
                throw IllegalStateException(detail ?: "Pairing failed (HTTP ${resp.code})")
            }
            val json = JSONObject(text)
            return PairResult(
                token = json.getString("token"),
                playerSlot = json.getInt("player_slot"),
            )
        }
    }

    /** Send our SDP offer, receive the host's answer. */
    fun postOffer(token: String, offerSdp: String, offerType: String): Pair<String, String> {
        val body = JSONObject()
            .put("sdp", offerSdp)
            .put("type", offerType)
            .toString().toRequestBody("application/json".toMediaType())

        val req = Request.Builder()
            .url("$base/api/offer")
            .post(body)
            .header("Authorization", "Bearer $token")
            .build()

        http.newCall(req).execute().use { resp ->
            val text = resp.body?.string().orEmpty()
            if (!resp.isSuccessful) {
                val detail = runCatching { JSONObject(text).optString("detail") }.getOrNull()
                throw IllegalStateException(detail ?: "Signaling failed (HTTP ${resp.code})")
            }
            val json = JSONObject(text)
            return json.getString("sdp") to json.getString("type")
        }
    }

    /** Manually force a quality profile ("auto" re-enables ABR). */
    fun setQuality(token: String, profile: String) {
        val body = JSONObject().put("profile", profile)
            .toString().toRequestBody("application/json".toMediaType())
        val req = Request.Builder()
            .url("$base/api/quality")
            .post(body)
            .header("Authorization", "Bearer $token")
            .build()
        http.newCall(req).execute().use { }
    }
}
