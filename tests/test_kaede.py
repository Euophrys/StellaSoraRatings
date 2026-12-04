"""Kaede (121) and the engine features her kit needs: per-cast `locks`, alternate auto strings (`auto_*` with `when`),
a potential's `on_field` and `status_max`, and `while:squad:<EET>:<n>:<class>`."""
from dataclasses import replace
from pathlib import Path

import pytest

from ssr.builds import with_pinks
from ssr.kit import ActionSpec, resolve_potential
from ssr.sim import _lock, simulate
from ssr.team import Build, load_team

TEAMS = Path(__file__).parent / "fixtures"   # frozen copies of team files: never load teams/, the build page saves over it

KAEDE = 121
CYCLONE, BLAZING_ECHO, BLAZING_VARIANT = 512101, 512104, 512108
SURGE, UNENDING, EMBER_COMBO = 512122, 512121, 512123
OVERFLOW, WHIRL_RESONANCE, RADIANT_BURST = 512125, 512127, 512129


@pytest.fixture(scope="module")
def main_team(gd):
    return load_team(gd, TEAMS / "kaede_flora_chixia.yaml")


@pytest.fixture(scope="module")
def support_team(gd):
    return load_team(gd, TEAMS / "amber_kaede_flora.yaml")


def test_locks_cycle_per_cast():
    a = ActionSpec(name="skill", hits=[], lock=3.0, locks=(0.7, 0.7, 1.5))
    assert [_lock(a, c) for c in (1, 2, 3, 4, 6)] == [0.7, 0.7, 1.5, 0.7, 1.5]
    assert _lock(ActionSpec(name="skill", hits=[], lock=3.0), 2) == 3.0


def test_blazing_every_third_skill_gives_searing_flame(gd, main_team):
    r = simulate(gd, main_team, Build())
    n = r.casts[(0, "skill")]
    assert n >= 20
    assert 0 < r.status_time["searing_flame"] < 120
    # the longer Blazing lock: the same kit with every lock at 0.7 casts at least as often
    m = main_team.members[0]
    skill = m.kit.actions["skill"]
    short = replace(main_team, members=[replace(m, kit=replace(m.kit, actions={**m.kit.actions, "skill": replace(skill, locks=(0.7,))}))]
                    + main_team.members[1:])
    assert simulate(gd, short, Build()).casts[(0, "skill")] >= n


def test_alternate_auto_string_plays_during_its_status(gd, main_team):
    base = simulate(gd, main_team, Build())
    bv = simulate(gd, main_team, Build().with_potential(KAEDE, BLAZING_VARIANT, 1))
    # Strike 1 -> Blazing Cleave is shorter than the full string, so more strings complete
    assert bv.casts[(0, "auto")] > base.casts[(0, "auto")]
    assert bv.by_slot[(0, "auto")] > base.by_slot[(0, "auto")] * 1.3


def test_potential_on_field_replaces_the_kit_value(gd, support_team):
    plain = simulate(gd, support_team, Build())
    combo = simulate(gd, with_pinks(support_team, 1, [SURGE, EMBER_COMBO]), Build())
    per_cast_plain = plain.on_field_time[1] / (plain.casts[(1, "skill")] + plain.casts[(1, "ult")])
    assert combo.on_field_time[1] > plain.on_field_time[1] * 2
    assert per_cast_plain < 6


def test_squad_condition_with_class(gd, support_team, main_team):
    # Radiant Burst needs an Ignis Vanguard: Amber is one; Kaede + Flora + Chixia has none.
    t = with_pinks(support_team, 1, [SURGE, EMBER_COMBO])
    base = simulate(gd, t, Build()).total
    assert simulate(gd, t, Build().with_potential(KAEDE, RADIANT_BURST, 6)).total > base
    kaede_sup = load_team(gd, TEAMS / "amber_kaede_flora.yaml").members[1]
    no_vanguard = replace(main_team, members=[main_team.members[2], kaede_sup, main_team.members[1]])   # Chixia main
    nb = simulate(gd, no_vanguard, Build()).total
    assert simulate(gd, no_vanguard, Build().with_potential(KAEDE, RADIANT_BURST, 6)).total == pytest.approx(nb)


def test_status_max_raises_whirlblade_stacks(gd, support_team):
    kit = support_team.members[1].kit
    assert resolve_potential(gd, kit, OVERFLOW, 6).status_max == {"whirlblade": 16}
    # Whirl Resonance's ATK needs 10 Whirlblade: out of reach at the base 6 stacks, reached with Hexblade Overflow.
    # (Its squad Skill Crit Rate half works either way.)
    def gain(b):
        return simulate(gd, support_team, b.with_potential(KAEDE, WHIRL_RESONANCE, 6)).total / \
            simulate(gd, support_team, b).total
    assert gain(Build().with_potential(KAEDE, OVERFLOW, 1)) > gain(Build()) + 0.02
