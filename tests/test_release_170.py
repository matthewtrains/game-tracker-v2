"""Release 1.7.0: marking a game completed. The server side is the existing move endpoint; these tests pin down
that it works from every list with no logged time, and that the front end and demo data carry the new bar."""
import os

import pytest

from tests.test_api import _add

STATIC = os.path.join(os.path.dirname(os.path.dirname(__file__)), "gametracker", "static")


@pytest.mark.parametrize("start", ["playing", "backlog", "preorder", "wishlist"])
def test_mark_completed_from_any_list_with_no_playtime(client, start):
    g = _add(client, title="Quick Finish", list=start)
    r = client.post(f"/api/games/{g['id']}/move", json={"list": "completed"})
    assert r.status_code == 200
    game = r.get_json()["game"]
    assert game["list"] == "completed" and game["completed_at"] and game["played_minutes"] == 0


def test_reopen_moves_back_to_now_playing_and_keeps_sessions(client):
    g = _add(client, title="Short Game", list="playing")
    client.post(f"/api/games/{g['id']}/sessions", json={"hours": 2, "date": "2026-12-01"})
    done = client.post(f"/api/games/{g['id']}/move", json={"list": "completed"}).get_json()["game"]
    assert done["list"] == "completed" and done["played_minutes"] == 120
    back = client.post(f"/api/games/{g['id']}/move", json={"list": "playing"}).get_json()["game"]
    assert back["list"] == "playing" and back["played_minutes"] == 120
    assert client.post(f"/api/games/{g['id']}/move", json={"list": "nowhere"}).status_code == 400


def test_completed_games_carry_what_the_bar_needs(client):
    g = _add(client, title="Fast Run", list="playing")
    client.patch(f"/api/games/{g['id']}", json={"completion": "main"})
    game = client.get(f"/api/games/{g['id']}").get_json()["game"]
    assert game["completion"] == "main" and "time_to_beat" in game and "played_minutes" in game and "list" in game


def test_demo_has_a_completed_game_for_the_green_bar(make_app):
    games = make_app(DEMO_MODE=True).test_client().get("/api/games").get_json()["games"]
    done = [x for x in games if x["list"] == "completed"]
    assert done and done[0]["completion"] in ("main", "extras", "complete") and done[0]["time_to_beat"]["extra"]


def test_front_end_has_the_completed_bar_and_button():
    js = open(os.path.join(STATIC, "app.js"), encoding="utf-8").read()
    css = open(os.path.join(STATIC, "style.css"), encoding="utf-8").read()
    assert "Mark completed" in js and "Reopen" in js and "Abandoned at" in js and "Completed in" in js and "(typical" in js
    assert ".progress.complete" in css and "prefers-reduced-motion" in css and "gt-shimmer" in css
