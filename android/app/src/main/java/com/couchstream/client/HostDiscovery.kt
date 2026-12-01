package com.couchstream.client

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.SocketTimeoutException

/** A CouchStream host found on the local network. */
data class DiscoveredHost(
    val hostName: String,
    val ip: String,
    val httpsPort: Int,
) {
    override fun toString(): String = "$hostName ($ip)"
}

/**
 * Client-side LAN discovery — mirrors couchstream/network.py.
 *
 * Broadcasts the discovery magic to UDP port 8444; every running CouchStream
 * host on the segment replies with a small JSON payload describing itself.
 */
object HostDiscovery {

    private const val DISCOVERY_MAGIC = "COUCHSTREAM_DISCOVER_V1"
    private const val DISCOVERY_UDP_PORT = 8444
    private const val RESPONSE_WINDOW_MS = 2500

    suspend fun discover(): List<DiscoveredHost> = withContext(Dispatchers.IO) {
        val found = LinkedHashMap<String, DiscoveredHost>()
        try {
            DatagramSocket().use { sock ->
                sock.broadcast = true
                sock.soTimeout = RESPONSE_WINDOW_MS

                val magic = DISCOVERY_MAGIC.toByteArray(Charsets.UTF_8)
                // One broadcast is enough — the host responder listens on all interfaces.
                runCatching {
                    sock.send(DatagramPacket(magic, magic.size, InetAddress.getByName("255.255.255.255"), DISCOVERY_UDP_PORT))
                }

                val buf = ByteArray(1024)
                val deadline = System.currentTimeMillis() + RESPONSE_WINDOW_MS
                while (System.currentTimeMillis() < deadline) {
                    try {
                        val pkt = DatagramPacket(buf, buf.size)
                        sock.receive(pkt)
                        val json = JSONObject(String(buf, 0, pkt.length, Charsets.UTF_8))
                        if (json.optString("app") == "CouchStream") {
                            val ip = json.optString("ip", pkt.address.hostAddress ?: "")
                            if (ip.isNotEmpty()) {
                                found[ip] = DiscoveredHost(
                                    hostName = json.optString("host_name", "CouchStream host"),
                                    ip = ip,
                                    httpsPort = json.optInt("port", 8443),
                                )
                            }
                        }
                    } catch (_: SocketTimeoutException) {
                        break
                    } catch (_: Exception) {
                        // Ignore malformed responses and keep listening.
                    }
                }
            }
        } catch (_: Exception) {
            // Broadcast blocked (AP isolation, some Wi-Fi APs) — caller shows manual IP entry.
        }
        found.values.toList()
    }
}
