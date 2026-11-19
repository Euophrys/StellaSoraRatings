import pytest
from ssr.kit import load_kit, pink_ids, resolve_potential, SPECS
from ssr.stats import SKILL_CRIT_RATE


def test_pinks_resolved(gd):
    assert {gd.item_name(i) for i in pink_ids(gd, 162, ["Lucent Blitz", "Dawnflare"])} == {"Lucent Blitz", "Dawnflare"}


def test_resolve_potential_scopes_override(gd):
    k = load_kit(gd, SPECS / "162.yaml", "main")
    rp = resolve_potential(gd, k, 516205, 6)
    crit = [m for m in rp.modifiers if m.stat == SKILL_CRIT_RATE]
    assert crit and {"longsword", "glow"} <= set(crit[0].hit_tags) and not crit[0].needs_scope
    assert any(h.hit_id == 162310006 for h in rp.add_hits["skill"])


def test_ref_values_resolve_at_level(gd):
    """A spec value from a LevelUp param follows the potential's level: Wind Chime's chance is 25% + Param1."""
    k = load_kit(gd, SPECS / "123.yaml", "main")
    chance = [resolve_potential(gd, k, 512307, lv).procs[0].chance for lv in (1, 6)]
    assert chance == [pytest.approx(0.25 + 0.035), pytest.approx(0.25 + 0.21)]


def test_base_rules_reset_cd(gd):
    k = load_kit(gd, SPECS / "115.yaml", "support")
    assert k.reset_cd == {"ult": "skill"}


def test_noya_starender_buff(gd):
    from ssr.kit import resolve_buffs
    from ssr.stats import CRIT_RATE
    k = load_kit(gd, SPECS / "162.yaml", "main")
    b = [m for m in resolve_buffs(gd, k, {"ult": 10}) if m.stat == CRIT_RATE]
    assert b[0].value == pytest.approx(0.2) and b[0].trigger.duration == 30


def test_noya_glimmer_buffs(gd):
    from ssr.kit import resolve_buffs
    from ssr.stats import elem_stat, ELEM_TAKEN_BASE, DMG_MULT
    k = load_kit(gd, SPECS / "162.yaml", "main")
    b = resolve_buffs(gd, k, {"auto": 10, "skill": 10, "ult": 10})
    g = [m for m in b if m.name == "glimmer"][0]
    assert g.stat == elem_stat(ELEM_TAKEN_BASE, 5) and g.value == pytest.approx(0.005) and g.target == "enemy"
    assert g.trigger.event == "mark:self" and g.trigger.max_stacks == 3 and g.trigger.duration == 6
    a = [m for m in b if m.stat == DMG_MULT and "auto" in m.hit_tags][0]
    assert a.value == pytest.approx(0.12) and a.trigger.event == "while:status:glimmer" and a.trigger.per_stack


def test_buff_requires_all_gerie_lethal(gd):
    """Gerie's Lethal lasts 8.5 s, +4 s with Lingering Hunger, x1.5 cage with Piercing Sorrow; both: 16.75 s."""
    from ssr.kit import resolve_buffs
    k = load_kit(gd, SPECS / "149.yaml", "main")

    def lethal(owned):
        return sorted(m.trigger.duration for m in resolve_buffs(gd, k, {"skill": 10}, owned) if m.name == "lethal")

    assert lethal(set()) == [8.5]
    assert lethal({514907}) == [12.5]
    assert lethal({514910}) == [12.75]
    assert lethal({514907, 514910}) == [16.75]
