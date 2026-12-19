"""1.0.59: player/inventory/world mods not showing in game.

Shape copied from a real 26.71 Xbox ~local_player (audited, not the
file itself): Inventory 36 placeholders with Slot, Armor 5 empty
compounds with NO tags, Offhand 1 empty compound, Mainhand mirroring
the selected slot without Slot, attributes with Base but no Current
(health/movement/attack), PlayerGameMode present.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engine"))
import minecraft as mc
from minecraft import Tag, BYTE, SHORT, INT, FLOAT, STRING, LIST, COMPOUND


def placeholder(slot):
    return Tag(COMPOUND, {"Count": Tag(BYTE, 0), "Damage": Tag(SHORT, 0),
                          "Name": Tag(STRING, ""), "Slot": Tag(BYTE, slot),
                          "WasPickedUp": Tag(BYTE, 0)})


def real_player():
    inv = [placeholder(i) for i in range(36)]
    inv[0] = Tag(COMPOUND, {"Count": Tag(BYTE, 1), "Damage": Tag(SHORT, 0),
                            "Name": Tag(STRING, "minecraft:stick"),
                            "Slot": Tag(BYTE, 0), "WasPickedUp": Tag(BYTE, 1)})
    def attr(name, base, dmax, current=None):
        d = {"Name": Tag(STRING, name), "Base": Tag(FLOAT, base),
             "DefaultMax": Tag(FLOAT, dmax), "DefaultMin": Tag(FLOAT, 0)}
        if current is not None:
            d["Current"] = Tag(FLOAT, current)
        return Tag(COMPOUND, d)
    p = {
        "Inventory": Tag(LIST, (COMPOUND, inv)),
        "Armor": Tag(LIST, (COMPOUND, [Tag(COMPOUND, {}) for _ in range(5)])),
        "Offhand": Tag(LIST, (COMPOUND, [Tag(COMPOUND, {})])),
        "Mainhand": Tag(LIST, (COMPOUND, [Tag(COMPOUND, {
            "Count": Tag(BYTE, 1), "Damage": Tag(SHORT, 0),
            "Name": Tag(STRING, "minecraft:stick"),
            "WasPickedUp": Tag(BYTE, 1)})])),
        "SelectedInventorySlot": Tag(INT, 0),
        "PlayerGameMode": Tag(INT, 5),
        "abilities": Tag(COMPOUND, {"walkSpeed": Tag(FLOAT, 0.1),
                                    "flySpeed": Tag(FLOAT, 0.05)}),
        "Attributes": Tag(LIST, (COMPOUND, [
            attr("minecraft:health", 20, 20),
            attr("minecraft:movement", 0.1, 3.4e38),
            attr("minecraft:attack_damage", 1, 1),
            attr("minecraft:player.hunger", 20, 20, current=16),
        ])),
    }
    return {"Player": Tag(COMPOUND, p)}


class Mods1059(unittest.TestCase):
    def test_armor_offhand_positional(self):
        root = real_player()
        mc.apply_inventory_items(root, [
            {"id": "minecraft:diamond_helmet", "count": 1,
             "slot": "armor_helmet"},
            {"id": "minecraft:shield", "count": 1, "slot": "offhand"},
        ])
        p = root["Player"].value
        armor = p["Armor"].value[1]
        self.assertEqual(len(armor), 5)               # not grown to 6
        self.assertEqual(armor[0].value["Name"].value,
                         "minecraft:diamond_helmet")
        self.assertNotIn("Slot", armor[0].value)      # real shape
        self.assertEqual(armor[4].value, {})          # 5th untouched
        off = p["Offhand"].value[1]
        self.assertEqual(len(off), 1)                 # not grown to 2
        self.assertEqual(off[0].value["Name"].value, "minecraft:shield")
        self.assertNotIn("Slot", off[0].value)

    def test_inventory_in_place_and_mainhand_sync(self):
        root = real_player()
        mc.apply_inventory_items(root, [
            {"id": "minecraft:diamond_sword", "count": 1, "slot": 0},
            {"id": "minecraft:torch", "count": 64, "slot": 9},
        ])
        p = root["Player"].value
        inv = p["Inventory"].value[1]
        self.assertEqual([mc._item_slot(it) for it in inv], list(range(36)))
        self.assertEqual(inv[0].value["Name"].value,
                         "minecraft:diamond_sword")
        mh = p["Mainhand"].value[1]
        self.assertEqual(len(mh), 1)
        self.assertEqual(mh[0].value["Name"].value,
                         "minecraft:diamond_sword")   # no stale stick
        self.assertNotIn("Slot", mh[0].value)

    def test_full_preset_keeps_fifth_armor(self):
        root = real_player()
        mc.apply_inventory_preset(root, "full_starter")
        p = root["Player"].value
        armor = p["Armor"].value[1]
        self.assertEqual(len(armor), 5)
        self.assertNotIn("Slot", armor[0].value)
        self.assertEqual(armor[4].value, {})
        self.assertEqual(len(p["Offhand"].value[1]), 1)
        self.assertNotIn("Slot", p["Offhand"].value[1][0].value)
        self.assertEqual(p["Mainhand"].value[1][0].value["Name"].value,
                         p["Inventory"].value[1][0].value["Name"].value)

    def test_movement_speed_writes_walk_speed(self):
        root = real_player()
        labels = mc.apply_player_stats(
            root, {"attributes": {"movement_speed": 0.2}})
        p = root["Player"].value
        self.assertAlmostEqual(
            p["abilities"].value["walkSpeed"].value, 0.2, places=6)
        self.assertTrue(any("walkSpeed" in x for x in labels))

    def test_gamemode_writes_player_gamemode(self):
        root = real_player()
        mc.apply_player_stats(root, {"gamemode": "creative"})
        self.assertEqual(root["Player"].value["PlayerGameMode"].value, 1)

    def test_built_item_armor_positional(self):
        root = real_player()
        mc.apply_built_item(root, {"id": "minecraft:netherite_boots",
                                   "count": 1, "slot": "armor_boots"})
        armor = root["Player"].value["Armor"].value[1]
        self.assertEqual(len(armor), 5)
        self.assertEqual(armor[3].value["Name"].value,
                         "minecraft:netherite_boots")
        self.assertNotIn("Slot", armor[3].value)


if __name__ == "__main__":
    unittest.main()
