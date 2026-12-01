package com.couchstream.client

import okhttp3.OkHttpClient
import java.security.SecureRandom
import java.security.cert.X509Certificate
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLSocketFactory
import javax.net.ssl.TrustManager
import javax.net.ssl.X509TrustManager

/**
 * Trust manager for the host's self-signed TLS certificate.
 *
 * The CouchStream host generates its own certificate (no public CA), which is
 * fine inside a trusted LAN / Tailscale network but NOT for hostile networks.
 * We verify nothing cryptographically — the PIN pairing over this TLS link is
 * what authenticates the session. Only use this on private networks.
 */
object TrustSelfSigned {

    private val trustManager = object : X509TrustManager {
        override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String) {}
        override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) {}
        override fun getAcceptedIssuers(): Array<X509Certificate> = arrayOf()
    }

    val sslSocketFactory: SSLSocketFactory by lazy {
        val ctx = SSLContext.getInstance("TLS")
        ctx.init(null, arrayOf<TrustManager>(trustManager), SecureRandom())
        ctx.socketFactory
    }

    /** Skip hostname verification (we connect to raw LAN IPs). */
    fun apply(builder: OkHttpClient.Builder): OkHttpClient.Builder {
        // Custom SSLSocketFactory that trusts the host's self-signed certificate (LAN-only).
        return builder
            .sslSocketFactory(sslSocketFactory, trustManager)
            .hostnameVerifier { _, _ -> true }
    }
}
