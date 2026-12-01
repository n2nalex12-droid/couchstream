# CouchStream Android client

Keep Kotlin metadata retained; WebRTC classes referenced reflectively by libwebrtc.
-keep class org.webrtc.** { *; }
-dontwarn org.webrtc.**

# OkHttp
-dontwarn okhttp3.**
-dontwarn okio.**
