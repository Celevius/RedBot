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
    items = [{"type": "app", "id": 1, "name": "Something Else"}]
    assert pick_steam_match("Valorant", items) is None
    assert pick_steam_match("x", []) is None
