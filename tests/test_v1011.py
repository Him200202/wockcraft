import pathlib, sys, unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from engine import minecraft as mc, app

ROOT = pathlib.Path(__file__).resolve().parents[1]

def make_level(player=True):
    root = {"LevelName": mc.Tag(mc.STRING, "Test"),
            "GameType": mc.Tag(mc.INT, 0), "Difficulty": mc.Tag(mc.INT, 2),
            "RandomSeed": mc.Tag(mc.LONG, 12345),
            "keepinventory": mc.Tag(mc.BYTE, 1),
            "SpawnX": mc.Tag(mc.INT, 1), "SpawnY": mc.Tag(mc.INT, 64),
            "SpawnZ": mc.Tag(mc.INT, 2)}
    if player:
        root["Player"] = mc.Tag(mc.COMPOUND, {
            "PlayerLevel": mc.Tag(mc.INT, 3),
            "Inventory": mc.Tag(mc.LIST, (mc.COMPOUND, [])),
            "Attributes": mc.Tag(mc.LIST, (mc.COMPOUND, [
                mc.Tag(mc.COMPOUND, {"Name": mc.Tag(mc.STRING, n),
                    "Base": mc.Tag(mc.FLOAT, 20.0), "Current": mc.Tag(mc.FLOAT, 20.0),
                    "DefaultMax": mc.Tag(mc.FLOAT, 20.0), "DefaultMin": mc.Tag(mc.FLOAT, 0.0),
                    "Max": mc.Tag(mc.FLOAT, 20.0), "Min": mc.Tag(mc.FLOAT, 0.0)})
                for n in ("minecraft:health", "minecraft:player.hunger",
                          "minecraft:player.saturation", "minecraft:movement",
                          "minecraft:attack_damage",
                          "minecraft:knockback_resistance", "minecraft:luck")]))})
    return mc.build_level_dat(10, root)

class V1011(unittest.TestCase):
    def test_item_catalog_huge(self):
        items = mc.item_catalog()
        self.assertGreater(len(items), 1500)
        ids = {i["id"] for i in items}
        for x in ("diamond_sword", "netherite_block", "warden_spawn_egg",
                  "command_block", "elytra", "enchanted_golden_apple"):
            self.assertIn(x, ids)
        self.assertEqual(len(ids), len(items))

    def test_inventory_items_slots_enchants(self):
        data, changes = mc.apply_quick_options(make_level(), {
            "inventory_items": [
                {"id": "minecraft:diamond_sword", "count": 1, "slot": 0,
                 "enchants": [{"name": "sharpness", "level": 10},
                              {"name": "wind_burst", "level": 3}]},
                {"id": "cooked_beef", "count": 64, "slot": "auto"},
                {"id": "netherite_helmet", "count": 1, "slot": "armor_helmet"},
                {"id": "shield", "count": 1, "slot": "offhand"}]})
        _v, root = mc.parse_level_dat(data)
        p = root["Player"].value
        inv = p["Inventory"].value[1]
        self.assertEqual(len(inv), 2)
        sword = [i for i in inv if i.value["Slot"].value == 0][0]
        ench = sword.value["tag"].value["ench"].value[1]
        self.assertEqual({e.value["id"].value for e in ench}, {9, 38})
        self.assertEqual(len(p["Armor"].value[1]), 1)
        self.assertEqual(len(p["Offhand"].value[1]), 1)
        self.assertIn("[experimental]", " ".join(changes))

    def test_inventory_unknown_and_no_player(self):
        with self.assertRaises(mc.MinecraftError):
            mc.apply_quick_options(make_level(), {"inventory_items": [
                {"id": "not_a_real_item_xyz", "count": 1, "slot": "auto"}]})
        _d, changes = mc.apply_quick_options(make_level(player=False), {
            "inventory_items": [{"id": "diamond", "count": 1, "slot": "auto"}]})
        self.assertIn("skipped", " ".join(changes))

    def test_max_stats_no_ack_needed(self):
        data, changes = mc.apply_quick_options(make_level(), {
            "player_stats": {"max_stats": True,
                             "effects": [{"name": "speed", "amplifier": 2,
                                          "duration": 12000}]}})
        _v, root = mc.parse_level_dat(data)
        p = root["Player"].value
        self.assertEqual(p["PlayerLevel"].value, 100)
        attrs = {a.value["Name"].value: a.value
                 for a in p["Attributes"].value[1]}
        self.assertEqual(attrs["minecraft:health"]["Current"].value, 100)
        self.assertEqual(attrs["minecraft:health"]["DefaultMax"].value, 100)
        self.assertEqual(root["abilities"].value["mayfly"].value, 1)
        self.assertNotIn("ActiveEffects", p)  # 1.0.26 unverified write removed
        self.assertIn("Effects skipped", " ".join(changes))

    def test_player_stats_individual(self):
        data, _c = mc.apply_quick_options(make_level(), {"player_stats": {
            "health": 15, "hunger": 10, "xp_level": 30,
            "attributes": {"movement_speed": 0.35},
            "pos_x": 10, "pos_y": 70, "pos_z": -5}})
        _v, root = mc.parse_level_dat(data)
        self.assertEqual([t.value for t in
                          root["Player"].value["Pos"].value[1]], [10, 70, -5])

    def test_seeds_catalog(self):
        j = app.seeds_catalog()
        self.assertEqual(len(j["entries"]), 75)
        cats = {e["category"] for e in j["entries"]}
        self.assertGreaterEqual(len(cats), 4)
        self.assertTrue(all(e["seed"].lstrip("-").isdigit()
                            for e in j["entries"] if e["kind"]=="seed"))
        self.assertGreaterEqual(len(j["maps"]), 4)
        self.assertTrue((ROOT / "SEEDS.md").exists())

    def test_items_endpoint_shape(self):
        j = app.items_catalog()
        self.assertGreater(len(j["items"]), 1500)
        self.assertIn("wind_burst", j["enchants"])
        self.assertIn("speed", j["effects"])

    def test_ui_no_keep_no_mobs_no_ack(self):
        html = (ROOT / "ui" / "index.html").read_text()
        self.assertNotIn("Keep current", html)
        self.assertNotIn(">Keep</option>", html)
        self.assertNotIn('placeholder="Keep"', html)
        self.assertNotIn("panel-mobs", html)
        self.assertIn("panel-seeds", html)
        self.assertIn("Seeds &amp; Maps", html)
        self.assertIn("Preset stats", html)
        self.assertIn("itemGrid", html)
        self.assertIn("Super Fast", html)
        self.assertIn("Insane", html)
        self.assertNotIn("edit_experimental_ack", html)
        self.assertNotIn("risk_ack", html)
        self.assertIn("toastExperimental", html)
        self.assertIn("Download a world first", html)
        self.assertIn("gateEditor", html)
        self.assertIn("Preview edits — recompile save", html)
        self.assertIn('v1.0.26', html)
        self.assertEqual(html.count("Send to Xbox</button>"), 1)
        self.assertEqual(app.VERSION, "1.0.26")

    def test_world_summary_current(self):
        s = mc.world_summary(make_level())
        self.assertEqual(s["current"]["keepinventory"], 1)
        self.assertEqual(s["current"]["player"]["PlayerLevel"], 3)

if __name__ == "__main__":
    unittest.main()
