from redbot.games import clean_name, game_key, pick_steam_match


def test_game_key_groups_spelling_variants():
    assert game_key("Counter-Strike 2") == game_key("counter strike 2") == "counterstrike2"
    assert game_key("Tom Clancy's Rainbow Six® Siege") == game_key("tom clancys rainbow six siege")
    assert game_key("Pokémon") == "pokemon"


def test_clean_name():
    assert clean_name("  ELDEN RING™  ") == "ELDEN RING"


def test_pick_steam_match_prefers_exact():
    items = [
        {"type": "app", "id": 1, "name": "Minecraft Dungeons"},
        {"type": "app", "id": 2, "name": "Minecraft"},
    ]
    assert pick_steam_match("minecraft", items)["id"] == 2


def test_pick_steam_match_rejects_unrelated():
    items = [{"type": "app", "id": 1, "name": "Something Else"}, {"type": "app", "id": 2, "name": "Valorant Soundtrack"}]
    assert pick_steam_match("Valorant", items) is None
    assert pick_steam_match("x", []) is None


def test_discord_catalog_matches_names_and_aliases():
    from redbot.games import DiscordCatalog

    catalog = DiscordCatalog()
    catalog.load([
        {"id": "1", "name": "League of Legends", "icon": "lol", "aliases": ["LoL"]},
        {"id": "2", "name": "Overwatch 2", "icon": None},
        {"id": "3", "name": "Overwatch 2", "icon": "ow"},  # duplicate with icon wins
    ])
    assert catalog.find("league of legends").icon_url.endswith("/1/lol.png?size=256")
    assert catalog.find("lol").name == "League of Legends"
    assert catalog.find("Overwatch 2").icon_url.endswith("/3/ow.png?size=256")
    assert catalog.find("Unknown Game") is None
