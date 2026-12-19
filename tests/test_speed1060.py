"""1.0.60: movement speed extremely high still slow in game.

Saved walkSpeed/movement are reset by Bedrock on load, so the
movement control must attach the live Speed effect pack on Send.
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))
from engine import minecraft as m, powers1049 as pw
from engine.minecraft import Tag, INT, LONG, STRING


def world_files():
    level = m.build_level_dat(10, {
        "LevelName": Tag(STRING, "S"), "GameType": Tag(INT, 0),
        "RandomSeed": Tag(LONG, 1),
        "baseGameVersion": Tag(STRING, "1.21.50")})
    return {"level.dat": level, "db/CURRENT": b"x\n",
            "levelname.txt": b"S",
            "world_behavior_packs.json": b"[]",
            "world_resource_packs.json": b"[]"}


class Speed1060(unittest.TestCase):
    def test_amplifier_mapping(self):
        self.assertIsNone(pw.speed_amplifier_for(0.1))
        self.assertIsNone(pw.speed_amplifier_for(0.05))
        self.assertEqual(pw.speed_amplifier_for(0.2), 4)    # Speed V, 2x
        self.assertEqual(pw.speed_amplifier_for(0.35), 11)  # 3.4x
        self.assertEqual(pw.speed_amplifier_for(0.6), 24)   # 6x
        self.assertEqual(pw.speed_amplifier_for(10), 49)    # capped 11x

    def test_ensure_speed_attaches_scaled_effect(self):
        files, changes = pw.ensure_speed(world_files(), 0.6)
        cur = pw.current_powers(files)
        self.assertTrue(cur["attached"])
        self.assertIn("super_speed", cur["powers"])
        self.assertEqual(cur["speedAmp"], 24)
        script = b"".join(files.values()).decode("utf-8", "replace")
        self.assertIn("amplifier: 24", script)
        self.assertTrue(any("achievements" in c or
                            "achievement" in c for c in changes))

    def test_ensure_speed_preserves_other_powers(self):
        files, _ = pw.apply_powers(world_files(), ["double_jump"],
                                   all_players={"haste": 2})
        files, _ = pw.ensure_speed(files, 0.2)
        cur = pw.current_powers(files)
        self.assertIn("double_jump", cur["powers"])
        self.assertIn("super_speed", cur["powers"])
        self.assertEqual(cur["allPlayers"], {"haste": 2})
        self.assertEqual(cur["speedAmp"], 4)

    def test_normal_speed_removes_auto_speed_only(self):
        files, _ = pw.ensure_speed(world_files(), 0.6)
        files, changes = pw.ensure_speed(files, 0.1)
        self.assertFalse(pw.current_powers(files)["attached"])
        self.assertTrue(any("removed" in c for c in changes))
        # No speed ever attached: normal is a no-op.
        files2, changes2 = pw.ensure_speed(world_files(), 0.1)
        self.assertEqual(changes2, [])

    def test_version_and_ui_copy(self):
        from engine import app
        html = (ROOT / "ui/index.html").read_text(encoding="utf-8")
        self.assertEqual(app.VERSION, "1.0.60")
        self.assertIn("v1.0.60", html)
        self.assertIn("game resets saved speed", html)
        self.assertIn("POWERS_LOADED", html)


if __name__ == "__main__":
    unittest.main()
