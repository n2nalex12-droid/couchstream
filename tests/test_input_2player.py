"""Unit tests for 2-player controller slot allocation and input isolation."""

import unittest

from couchstream.input_driver import BTN_A, BTN_B, BaseInputBackend, TwoPlayerInputRouter


class TestTwoPlayerInput(unittest.TestCase):
    def test_slot_allocation_isolation_and_release(self):
        backend = BaseInputBackend()
        router = TwoPlayerInputRouter(backend)

        # Remote friend joins as Player 2 while host plays locally on Player 1
        slot_friend = router.assign_slot("tok_friend", "Friend", preferred_slot=2)
        self.assertEqual(slot_friend, 2)

        # Second remote client takes Player 1
        slot_p1 = router.assign_slot("tok_p1", "HostRemote")
        self.assertEqual(slot_p1, 1)

        # Third client rejected (max 2 players)
        self.assertIsNone(router.assign_slot("tok_p3", "Extra"))

        # Concurrent gamepad states stay strictly isolated per controller slot
        router.handle_packet(1, {"t": "gp", "b": BTN_A, "lx": 0.9, "ly": 0.0, "rt": 1.0})
        router.handle_packet(2, {"t": "gp", "b": BTN_B, "lx": -0.8, "ly": 0.5, "lt": 0.6})

        self.assertEqual(backend.gamepad_states[1].buttons, BTN_A)
        self.assertAlmostEqual(backend.gamepad_states[1].lx, 0.9)
        self.assertEqual(backend.gamepad_states[2].buttons, BTN_B)
        self.assertAlmostEqual(backend.gamepad_states[2].lx, -0.8)

        # Keyboard & mouse packets route properly
        router.handle_packet(1, {"t": "key", "c": "KeyW", "d": True})
        router.handle_packet(1, {"t": "mm", "dx": 12, "dy": -7})
        self.assertTrue(any(e["t"] == "key" and e["code"] == "KeyW" for e in backend.event_log))
        self.assertTrue(any(e["t"] == "mm" and e["dx"] == 12 for e in backend.event_log))

        # Releasing Player 2 resets virtual gamepad 2 to neutral and frees slot
        router.release_token("tok_friend")
        self.assertEqual(backend.gamepad_states[2].buttons, 0)
        self.assertEqual(backend.gamepad_states[2].lx, 0.0)
        self.assertEqual(router.assign_slot("tok_new", "FriendRejoined"), 2)


if __name__ == "__main__":
    unittest.main()
