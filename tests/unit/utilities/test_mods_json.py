import pytest

from soumetsu_api.resources.scores import ScoreData
from soumetsu_api.utilities.mods import Mod
from soumetsu_api.utilities.mods import mods_from_score
from soumetsu_api.utilities.mods import score_rate
from soumetsu_api.utilities.mods import sent_mods

ROW = dict(
    id=1,
    beatmap_md5="x",
    player_id=2,
    score=5_000_000_000,
    max_combo=1,
    full_combo=True,
    mods=64,
    count_300=1,
    count_100=0,
    count_50=0,
    count_katus=0,
    count_gekis=0,
    count_misses=0,
    submitted_at=1,
    play_mode=0,
    completed=3,
    accuracy=100.0,
    pp=1.0,
    playtime=1,
    variant=0,
    is_stable=True,
)


def test_falls_back_to_the_mod_bits_without_a_json_list():
    mods = mods_from_score(1 << 3)

    assert [m.acronym for m in mods] == ["CL", "HD"]


@pytest.mark.parametrize(
    ("mods", "expected"),
    [(0, 1.0), (1 << 6, 1.5), (1 << 9 | 1 << 6, 1.5), (1 << 8, 0.75)],
)
def test_rate_without_a_list_is_the_mods_own(mods, expected):
    assert score_rate(mods) == expected


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        ([Mod(acronym="HD")], 1.0),
        ([Mod(acronym="DT")], 1.5),
        ([Mod(acronym="DC")], 0.75),
        ([Mod(acronym="CL"), Mod(acronym="HT", settings={"speed_change": 0.5})], 0.5),
    ],
)
def test_rate_comes_from_the_stored_list(stored, expected):
    assert score_rate(0, stored) == expected


def test_score_data_works_the_rate_out():
    stored = [{"acronym": "DT", "settings": {"speed_change": 1.3}}]

    assert ScoreData(**ROW, mods_json=stored).playback_rate == 1.3
    assert ScoreData(**ROW).playback_rate == 1.5


def test_prefers_the_patchers_own_list():
    stored = [Mod(acronym="DT", settings={"speed_change": 1.3})]

    assert mods_from_score(1 << 6, stored) == stored


def test_only_the_patchers_lists_have_classic():
    sent = [{"acronym": "CL"}, {"acronym": "HD"}]

    assert sent_mods(sent) == sent
    assert sent_mods([{"acronym": "HD"}]) is None
    assert sent_mods([]) is None
