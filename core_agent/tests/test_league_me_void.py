import pytest
from unittest.mock import patch
from fastapi import Response

from core_agent.routes.league import me


@pytest.mark.asyncio
async def test_league_me_excludes_void_picks_from_settled():
    picks = [
        {"user_id": "u1", "settled": True, "void": False, "finish_position": 1, "won": True, "points": 20},
        {"user_id": "u1", "settled": True, "void": False, "finish_position": 5, "won": False, "points": 0},
        {"user_id": "u1", "settled": True, "void": True, "finish_position": None, "won": False, "points": 0},
        {"user_id": "u1", "settled": False, "void": False},
    ]
    resp = Response()
    with patch("core_agent.routes.league._user_from_token", return_value=("u1", "Mpho", None)), \
         patch("core_agent.routes.league._sync_volume"), \
         patch("core_agent.routes.league._load_user_picks", return_value=picks), \
         patch("core_agent.routes.league._resolve_avatar", return_value={"mode": "initials", "initials": "M"}):
        out = await me(resp, authorization="Bearer fake")

    s = out["summary"]
    assert s["tips"] == 4
    assert s["settled"] == 2
    assert s["void"] == 1
    assert s["pending"] == 1
    assert s["wins"] == 1
    assert s["strike_rate"] == pytest.approx(0.5)
    assert s["points"] == 20
