"""Unit tests for the Linux browser-key mapping and stale player-slot pruning."""

import time
import unittest

from couchstream.abr import AdaptiveBitrateController
from couchstream.input_driver import (
    BaseInputBackend,
    TwoPlayerInputRouter,
    browser_code_to_evdev_name,
)
from couchstream.security import PairingManager
from couchstream.signaling import HostServerState


class TestBrowserKeyMapping(unittest.TestCase):
    def test_browser_codes_map_to_evdev_names(self):
        self.assertEqual(browser_code_to_evdev_name("KeyW"), "KEY_W")
        self.assertEqual(browser_code_to_evdev_name("KeyZ"), "KEY_Z")
        self.assertEqual(browser_code_to_evdev_name("Digit5"), "KEY_5")
        self.assertEqual(browser_code_to_evdev_name("Digit0"), "KEY_0")
        self.assertEqual(browser_code_to_evdev_name("F1"), "KEY_F1")
        self.assertEqual(browser_code_to_evdev_name("F12"), "KEY_F12")
        self.assertEqual(browser_code_to_evdev_name("ArrowLeft"), "KEY_LEFT")
        self.assertEqual(browser_code_to_evdev_name("ArrowDown"), "KEY_DOWN")
        self.assertEqual(browser_code_to_evdev_name("Space"), "KEY_SPACE")
        self.assertEqual(browser_code_to_evdev_name("Enter"), "KEY_ENTER")
        self.assertEqual(browser_code_to_evdev_name("Semicolon"), "KEY_SEMICOLON")
        self.assertEqual(browser_code_to_evdev_name("Quote"), "KEY_APOSTROPHE")
        self.assertEqual(browser_code_to_evdev_name("MetaLeft"), "KEY_LEFTMETA")
        self.assertEqual(browser_code_to_evdev_name("Backquote"), "KEY_GRAVE")
        # Unknown / empty codes resolve to None (safely ignored)
        self.assertIsNone(browser_code_to_evdev_name(""))
        self.assertIsNone(browser_code_to_evdev_name("NotARealKey"))
        self.assertIsNone(browser_code_to_evdev_name("Key"))  # too short


class TestStaleSlotPruning(unittest.TestCase):
    def _make_state(self, **kwargs) -> HostServerState:
        pairing = PairingManager(pin="111222")
        backend = BaseInputBackend()
        router = TwoPlayerInputRouter(backend)
        state = HostServerState(
            host_name="TestHost",
            pairing=pairing,
            abr=AdaptiveBitrateController(),
            input_router=router,
            test_source=True,
            start_discovery=False,
            **kwargs,
        )
        return state, router, state.pairing

    def test_pairing_without_connection_is_pruned(self):
        state, router, pairing = self._make_state(stale_pairing_seconds=30.0)

        # Two "ghosts" pair successfully but never establish a WebRTC connection
        # (their tabs were closed right after entering the PIN).
        for name in ("Ghost1", "Ghost2"):
            ok, token, _ = pairing.verify_pin_and_issue_token("111222", "127.0.0.1", name)
            self.assertTrue(ok)
            slot = router.assign_slot(token, name)
            self.assertIsNotNone(slot)
            state.token_to_slot[token] = slot
            # Pretend the pairing happened a minute ago.
            state.token_paired_at[token] = time.time() - 60.0

        # Host is now full for a new player...
        self.assertIsNone(router.assign_slot("tok_new", "NewPlayer"))

        # ...but pruning stale pairings frees the slots again.
        state.prune_stale_slots()
        self.assertEqual(router.assign_slot("tok_new", "NewPlayer"), 1)
        self.assertEqual(router.assign_slot("tok_new2", "NewPlayer2"), 2)

    def test_fresh_pairing_is_not_pruned(self):
        state, router, pairing = self._make_state()

        ok, token, _ = pairing.verify_pin_and_issue_token("111222", "127.0.0.1", "Fresh")
        self.assertTrue(ok)
        slot = router.assign_slot(token, "Fresh")
        state.token_to_slot[token] = slot
        state.token_paired_at[token] = time.time()

        state.prune_stale_slots()
        self.assertTrue(router.slots[slot].connected)
        self.assertEqual(router.slots[slot].token, token)


if __name__ == "__main__":
    unittest.main()
