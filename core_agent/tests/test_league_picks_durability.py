"""Durability of the league picks log on a last-write-wins volume.

Regression guard for Dec-2026: a punter picked the whole Kenilworth card, the
app showed the picks as saved, and every one of them was gone by the time the
board refreshed. Modal Volumes are last-write-wins per FILE, so the settlement
pass — which rewrites `league_picks.jsonl` wholesale — published an old copy
over the picks the API container had appended.

The rules these tests pin down:
  * a rewrite is merged onto the freshest committed copy, never a stale one;
  * picks appended after the settle pass read the file are never dropped;
  * a pick a stale sibling deleted outright is restored;
  * a commit that cannot be proven is reported, not swallowed.
"""
import json
import os

import pytest

from core_agent.core import volume_sync
from core_agent.skills.league import settlement


def _write_jsonl(path, rows):
    with open(path, "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def _append_jsonl(path, row):
    with open(path, "a") as f:
        f.write(json.dumps(row) + "\n")


def _read_jsonl(path):
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


def _pick(**kw):
    base = {
        "entity_type": "player",
        "entity_id": "d87ec9c9",
        "entity_name": "Ntombekhaya Tshangatshanga",
        "region": "SA",
        "date": "2026-12-08",
        "settled": False,
        "won": False,
        "points": 0,
        "pick_odds": 4.5,
        "user_id": "d87ec9c9",
        "race_id": "kenilworth-1",
        "course": "Kenilworth",
        "race_number": 1,
        "off_iso": "2026-12-08T11:20:00+02:00",
        "runner_number": 2,
        "runner_name": "One Dawn",
        "field_size": 12,
        "created_at": "2026-12-08T08:20:00+00:00",
        "dedup_key": "kenilworth-1|d87ec9c9",
    }
    base.update(kw)
    return base


class _NoVolume:
    """Stand-in for a volume-backed container in host tests."""

    def __init__(self):
        self.commits = 0

    def commit(self):
        self.commits += 1


@pytest.fixture
def volume(monkeypatch):
    """Treat the host as a Modal container with a working commit."""
    monkeypatch.setenv("MODAL_TASK_ID", "task-test")
    monkeypatch.setattr(volume_sync, "_volume", _NoVolume(), raising=False)
    monkeypatch.setattr(volume_sync, "_last_reload", 0.0, raising=False)
    yield volume_sync._volume


def test_commit_volume_is_true_outside_a_container(monkeypatch):
    monkeypatch.delenv("MODAL_TASK_ID", raising=False)
    assert volume_sync.commit_volume() is True


def test_commit_volume_reports_a_failed_commit(monkeypatch):
    monkeypatch.setenv("MODAL_TASK_ID", "task-test")

    class _Broken:
        def commit(self):
            raise RuntimeError("volume unavailable")

    monkeypatch.setattr(volume_sync, "_volume", _Broken(), raising=False)
    assert volume_sync.commit_volume() is False


def test_pick_ident_prefers_dedup_key():
    row = _pick(dedup_key="race-9|uid-9", user_id="uid-1")
    assert settlement._pick_ident(row) == "race-9|uid-9"


def test_pick_ident_falls_back_to_user_and_race():
    row = _pick()
    row.pop("dedup_key")
    assert settlement._pick_ident(row) == "d87ec9c9|d87ec9c9|kenilworth-1|2026-12-08T08:20:00+00:00"


def test_row_keys_disambiguate_duplicate_dedup_keys():
    """Two rows sharing a dedup_key must not share a settlement."""
    rows = [_pick(), _pick()]
    assert settlement._row_keys(rows) == [
        "kenilworth-1|d87ec9c9", "kenilworth-1|d87ec9c9#1",
    ]


def test_rewrite_keeps_picks_appended_after_the_pass_read(tmp_path, volume):
    """The Dec-2026 bug: the settle pass read, then a punter picked, then the
    pass rewrote the file from its old list and the pick was gone."""
    path = str(tmp_path / "league_picks.jsonl")
    _write_jsonl(path, [_pick()])

    rows = settlement._read_jsonl(path)
    snapshot = settlement._snapshot_rows(rows)
    # Another container accepts a pick while this pass is still working.
    _append_jsonl(path, _pick(
        user_id="uid-mpho", entity_id="uid-mpho", race_id="kenilworth-2",
        race_number=2, runner_name="Mosaic World", dedup_key="kenilworth-2|uid-mpho",
    ))

    # This pass settles its own row, then writes.
    rows[0]["settled"] = True
    rows[0]["won"] = True
    rows[0]["points"] = 12
    assert settlement._write_rows_merged(path, settlement._changed_rows(rows, snapshot))

    final = _read_jsonl(path)
    keys = {r["dedup_key"] for r in final}
    assert keys == {"kenilworth-1|d87ec9c9", "kenilworth-2|uid-mpho"}
    settled = next(r for r in final if r["dedup_key"] == "kenilworth-1|d87ec9c9")
    assert settled["settled"] is True and settled["points"] == 12
    assert volume.commits >= 1


def test_rewrite_restores_a_pick_a_stale_copy_deleted(tmp_path, volume):
    """A sibling that never saw a pick publishes without it; we put it back."""
    path = str(tmp_path / "league_picks.jsonl")
    keep = _pick()
    lost = _pick(
        user_id="uid-mpho", entity_id="uid-mpho", race_id="kenilworth-2",
        race_number=2, runner_name="Mosaic World", dedup_key="kenilworth-2|uid-mpho",
    )
    _write_jsonl(path, [keep, lost])

    rows = settlement._read_jsonl(path)
    snapshot = settlement._snapshot_rows(rows)
    # The stale sibling rewrites the log holding only the first pick.
    _write_jsonl(path, [keep])

    # The pass settles the row it read (the row it holds, not the local dict).
    row_lost = next(r for r in rows if r["dedup_key"] == "kenilworth-2|uid-mpho")
    row_lost["settled"] = True
    row_lost["won"] = True
    assert settlement._write_rows_merged(path, settlement._changed_rows(rows, snapshot))

    final = _read_jsonl(path)
    keys = {r["dedup_key"] for r in final}
    assert "kenilworth-2|uid-mpho" in keys
    restored = next(r for r in final if r["dedup_key"] == "kenilworth-2|uid-mpho")
    assert restored["settled"] is True


def test_rewrite_is_a_noop_without_changes(tmp_path, volume):
    path = str(tmp_path / "league_picks.jsonl")
    _write_jsonl(path, [_pick()])
    assert settlement._write_rows_merged(path, {}) is True
    assert volume.commits == 0


def test_settle_pass_leaves_other_players_picks_untouched(tmp_path, volume):
    """End to end: settling one player must not disturb another's pick."""
    _write_jsonl(os.path.join(str(tmp_path), "settled_winners.jsonl"), [
        {"date": "2026-12-08", "track": "kenilworth", "race": "1",
         "winner": "One Dawn"},
    ])
    _write_jsonl(os.path.join(str(tmp_path), "league_picks.jsonl"), [
        _pick(),
        _pick(
            user_id="uid-mpho", entity_id="uid-mpho", race_id="kenilworth-3",
            race_number=3, runner_name="Nobody", dedup_key="kenilworth-3|uid-mpho",
            date="2026-12-09",
        ),
    ])

    stats = settlement.settle_open_picks(
        str(tmp_path), now_iso="2026-12-08T18:00:00+00:00"
    )
    assert stats["settled"] == 1

    final = _read_jsonl(os.path.join(str(tmp_path), "league_picks.jsonl"))
    keys = {r["dedup_key"] for r in final}
    assert keys == {"kenilworth-1|d87ec9c9", "kenilworth-3|uid-mpho"}
    other = next(r for r in final if r["dedup_key"] == "kenilworth-3|uid-mpho")
    assert other["settled"] is False
