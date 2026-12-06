"""Chaton (114): Dark Burst as an alternate auto string during Evil Eye Unleashed, and a potential's `set_action`
(the Bouncing Bomb pinks hold the skill: a longer lock and a later cooldown start)."""
from dataclasses import replace
from pathlib import Path

import pytest

from ssr.builds import with_pinks
from ssr.kit import resolve_potential
from ssr.sim import simulate
from ssr.team import Build, load_team

TEAMS = Path(__file__).parent / "fixtures"   # frozen copies of team files: never load teams/, the build page saves over it

CHATON = 114
AREA_EXPLOSION, OVERWHELMING_THROW = 511401, 511402
DOMINANT_FIREPOWER, PENETRATING_BULLET = 511412, 511442


@pytest.fixture(scope="module")
def team(gd):
    return load_team(gd, TEAMS / "chaton_kaede_flora.yaml")


def _with_skill(team, **fields):
    m = team.members[0]
    skill = replace(m.kit.actions["skill"], **fields)
    return replace(team, members=[replace(m, kit=replace(m.kit, actions={**m.kit.actions, "skill": skill}))]
                   + team.members[1:])


def test_set_action_patches_the_skill(gd, team):
    rp = resolve_potential(gd, team.members[0].kit, AREA_EXPLOSION, 1)
    assert rp.set_action == {"skill": {"lock": pytest.approx(1.667), "cd_start": pytest.approx(1.467)}}
    tap = simulate(gd, team, Build())
    held = simulate(gd, with_pinks(team, 0, [AREA_EXPLOSION, OVERWHELMING_THROW]), Build())
    assert held.casts[(0, "skill")] <= tap.casts[(0, "skill")]
    assert held.by_slot[(0, "auto")] < tap.by_slot[(0, "auto")]   # the hold's longer lock costs autos


def test_set_action_rejects_other_fields():
    from ssr.kit import _set_action
    with pytest.raises(ValueError):
        _set_action({"skill": {"hits": []}})


def test_dark_burst_plays_during_evil_eye_unleashed(gd, team):
    base = simulate(gd, team, Build())
    pb = simulate(gd, team, Build().with_potential(CHATON, PENETRATING_BULLET, 6))
    n = base.casts[(0, "ult")]
    assert n >= 2
    # 15 s per ult (the last one may be cut by the fight's end); Penetrating Bullet makes it 20 s
    assert 15 * (n - 1) < base.status_time["evil_eye"] <= 15 * n + 1e-6
    assert pb.status_time["evil_eye"] > base.status_time["evil_eye"] * 1.25
    # Dominant Firepower's ATK SPD only during the state: it runs Dark Burst (Ultimate DMG) faster
    df = simulate(gd, team, Build().with_potential(CHATON, DOMINANT_FIREPOWER, 6))
    assert df.by_slot[(0, "ult")] > base.by_slot[(0, "ult")] * 1.2


def test_skill_casts_eat_into_dark_burst(gd, team):
    # user: the state's timer keeps running while she casts her skill, so a longer skill costs Burst shots
    base = simulate(gd, team, Build())
    slow = simulate(gd, _with_skill(team, lock=3.0), Build())
    assert slow.by_slot[(0, "ult")] < base.by_slot[(0, "ult")] * 0.95
