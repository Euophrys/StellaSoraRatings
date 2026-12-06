"""Kaede (121) and the engine features her kit needs: per-cast `locks`, alternate auto strings (`auto_*` with `when`),
a potential's `on_field` and `status_max`, `while:members:<group>:<n|all>` and `faction:` groups (Petal Bloom)."""
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from ssr.builds import with_pinks
from ssr.kit import ActionSpec, resolve_potential
from ssr.sim import _lock, simulate
from ssr.team import Build, load_team, team_from_doc

TEAMS = Path(__file__).parent / "fixtures"   # frozen copies of team files: never load teams/, the build page saves over it

KAEDE = 121
CYCLONE, BLAZING_ECHO, BLAZING_VARIANT = 512101, 512104, 512108
SURGE, UNENDING, EMBER_COMBO = 512122, 512121, 512123
OVERFLOW, WHIRL_RESONANCE, RADIANT_BURST = 512125, 512127, 512129
SISTERLY_WISH = 512111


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


def _main_doc_with(supports: list[dict]) -> dict:
    doc = yaml.safe_load((TEAMS / "kaede_flora_chixia.yaml").read_text())
    doc["members"] = doc["members"][:1] + supports
    return doc


NAZUNA = {"trekker": "Nazuna", "role": "support", "pinks": []}     # Terra, Petal Bloom
TILIA = {"trekker": "Tilia", "role": "support", "pinks": []}       # Lux, not Petal Bloom
FLORA = {"trekker": "Flora", "role": "support", "pinks": []}       # Ignis


def _gain(gd, team, pid, level=6):
    return simulate(gd, team, Build().with_potential(KAEDE, pid, level)).total / simulate(gd, team, Build()).total - 1


def test_members_condition_with_class_and_faction(gd, support_team, main_team):
    # Radiant Burst: an Ignis Vanguard (Amber) or another Petal Bloom member; Kaede + Flora + Chixia has neither.
    assert _gain(gd, with_pinks(support_team, 1, [SURGE, EMBER_COMBO]), RADIANT_BURST) > 0
    kaede_sup = load_team(gd, TEAMS / "amber_kaede_flora.yaml").members[1]
    no_vanguard = replace(main_team, members=[main_team.members[2], kaede_sup, main_team.members[1]])   # Chixia main
    assert _gain(gd, no_vanguard, RADIANT_BURST) == pytest.approx(0)


def test_petal_bloom_counts_for_all_ignis_lines(gd):
    # Sisterly Wish: "only Ignis Trekkers or Petal Bloom members": Nazuna (Terra) counts, Tilia (Lux) doesn't
    with_nazuna = team_from_doc(gd, _main_doc_with([FLORA, NAZUNA]))
    with_tilia = team_from_doc(gd, _main_doc_with([FLORA, TILIA]))
    assert _gain(gd, with_nazuna, SISTERLY_WISH) > 0.05
    assert _gain(gd, with_tilia, SISTERLY_WISH) == pytest.approx(0)


def test_faction_target_passes_the_disc_element_lock(gd):
    from ssr.sim import _ModSink
    from ssr.effects import Modifier
    team = team_from_doc(gd, _main_doc_with([FLORA, NAZUNA]))
    sink = _ModSink(team, classes=[2, 3, 3], elements=[2, 2, 3], factions=[12, 0, 12])
    sink.add(Modifier(stat=1, value=0.1, source="t", target="element:2+faction:12"), 0, element=2)
    sink.add(Modifier(stat=1, value=0.1, source="t", target="team"), 0, element=2)
    assert sink.mods[0].receivers == [0, 1, 2]   # Nazuna is named as Petal Bloom
    assert sink.mods[1].receivers == [0, 1]      # the squad: Ignis only


def test_status_max_raises_whirlblade_stacks(gd, support_team):
    kit = support_team.members[1].kit
    assert resolve_potential(gd, kit, OVERFLOW, 6).status_max == {"whirlblade": 16}
    # Whirl Resonance's ATK needs 10 Whirlblade: out of reach at the base 6 stacks, reached with Hexblade Overflow.
    # (Its squad Skill Crit Rate half works either way.)
    def gain(b):
        return simulate(gd, support_team, b.with_potential(KAEDE, WHIRL_RESONANCE, 6)).total / \
            simulate(gd, support_team, b).total
    assert gain(Build().with_potential(KAEDE, OVERFLOW, 1)) > gain(Build()) + 0.02


def test_crimson_riposte_is_armed_by_the_mains_marks(gd, support_team):
    # "Within 15 s after the main triggers Ignis Mark, the next Lunge is cast twice": the status is spent by the
    # second Lunge, so it's up for part of the fight only
    team = with_pinks(support_team, 1, [SURGE, EMBER_COMBO])
    r = simulate(gd, team, Build().with_potential(KAEDE, 512128, 6))
    assert 0 < r.status_time["riposte"] < 100
    assert _gain(gd, team, 512128) > 0.1


def test_a_doubled_lunge_leaves_one_slash(gd, support_team, monkeypatch):
    # User, frame-timed: after a Crimson Riposte double, the next slash pair is a single slash (the following Lunge
    # keeps its beat). Without Riposte every slash slot plays both strikes.
    import ssr.sim as sim_module
    from collections import Counter
    seen = Counter()
    monkeypatch.setattr(sim_module, "hit_damage", lambda hd, *a, **kw: seen.update([hd.id]) or 1.0)
    team = with_pinks(support_team, 1, [SURGE, EMBER_COMBO])
    simulate(gd, team, Build())
    plain = dict(seen)
    assert plain[121110001] > 0 and plain[121110001] - plain[121110002] <= 1   # one can fall past the fight's end
    seen.clear()
    simulate(gd, team, Build().with_potential(KAEDE, 512128, 6))
    doubled = seen[121320002] - plain[121320002]   # the extra Lunges
    assert doubled > 0
    assert plain[121110001] - seen[121110001] <= 1   # the single slash plays later, so it can fall past the end
    assert 0 < plain[121110002] - seen[121110002] <= doubled + 1
