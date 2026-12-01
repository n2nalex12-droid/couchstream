"""Unit tests for TLS encryption, 6-digit PIN pairing, rate limiting, HMAC tokens, and ABR."""

import tempfile
import unittest
from pathlib import Path

from couchstream.abr import AdaptiveBitrateController, NetworkTelemetry
from couchstream.security import PairingManager, ensure_tls_certificate


class TestSecurityAndABR(unittest.TestCase):
    def test_tls_cert_generation_and_reuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            cert_dir = Path(tmp)
            c1, k1, fp1 = ensure_tls_certificate(
                cert_dir, extra_ips=["192.168.1.50", "100.88.12.34"], hostname="gaming-pc"
            )
            self.assertTrue(c1.exists())
            self.assertTrue(k1.exists())
            self.assertEqual(len(fp1.split(":")), 32)  # SHA-256 = 32 bytes

            # Calling again reuses same cert/fingerprint
            c2, k2, fp2 = ensure_tls_certificate(cert_dir)
            self.assertEqual(fp1, fp2)

    def test_pin_pairing_lockout_and_hmac_token(self):
        pm = PairingManager(pin="482910", max_attempts=3, lockout_seconds=60)

        # Wrong PINs trigger lockout after 3 attempts
        for _ in range(2):
            ok, tok, _ = pm.verify_pin_and_issue_token("000000", "100.64.0.2")
            self.assertFalse(ok)
            self.assertIsNone(tok)

        ok, tok, msg = pm.verify_pin_and_issue_token("111111", "100.64.0.2")
        self.assertFalse(ok)
        self.assertIn("locked", msg.lower())

        # Even valid PIN is blocked while locked out
        ok, _, _ = pm.verify_pin_and_issue_token("482910", "100.64.0.2")
        self.assertFalse(ok)

        # Different IP pairs cleanly
        ok, token, _ = pm.verify_pin_and_issue_token("482910", "100.64.0.3", "Friend")
        self.assertTrue(ok)
        self.assertIsNotNone(token)
        session = pm.validate_token(token)
        self.assertIsNotNone(session)
        self.assertEqual(session["player_name"], "Friend")

        # Tampered token rejected
        self.assertIsNone(pm.validate_token(token[:-2] + "ff"))

    def test_abr_steps_down_on_congestion_and_up_on_clean_link(self):
        changes = []
        abr = AdaptiveBitrateController(
            initial_index=2,  # balanced: 720p60 (4.5 Mbps)
            stable_intervals_for_upgrade=3,
            cooldown_seconds=2.0,
            on_profile_change=lambda p, r: changes.append((p.name, r)),
        )
        self.assertEqual(abr.current_profile.name, "balanced")

        # Severe Indian ISP congestion spike -> drops 2 levels immediately to ultra_low
        abr.update(NetworkTelemetry(rtt_ms=190.0, packet_loss_pct=6.5, jitter_ms=45.0), now=10.0)
        self.assertEqual(abr.current_profile.name, "ultra_low")

        # 3 clean intervals after cooldown -> steps up smoothly to low
        abr.update(NetworkTelemetry(rtt_ms=22.0, packet_loss_pct=0.0, jitter_ms=3.0), now=13.0)
        abr.update(NetworkTelemetry(rtt_ms=24.0, packet_loss_pct=0.0, jitter_ms=4.0), now=14.5)
        self.assertEqual(abr.current_profile.name, "ultra_low")  # Not yet (only 2 clean intervals)
        abr.update(NetworkTelemetry(rtt_ms=21.0, packet_loss_pct=0.1, jitter_ms=3.0), now=16.0)
        self.assertEqual(abr.current_profile.name, "low")

        # Manual lock ignores congestion
        abr.set_manual_profile("balanced")
        abr.update(NetworkTelemetry(rtt_ms=250.0, packet_loss_pct=12.0, jitter_ms=80.0), now=20.0)
        self.assertEqual(abr.current_profile.name, "balanced")


if __name__ == "__main__":
    unittest.main()
