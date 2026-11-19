"""Team-file `hold` rules: own-cooldown waits, never, `|` alternatives, predicted waits, new conditions, end of fight."""
from dataclasses import replace
from pathlib import Path

import pytest
from ssr import sim as S
from ssr.sim import simulate
from ssr.team import Build, load_team

TEAMS = Path(__file__).parent / "fixtures"   # frozen copies of team files: never load teams/, the build page saves over it

# mistique_chixia_cosette with its own hold. 11,918,435 before holds released at the fight's end: its 2nd ult waited for
# Cosette's skill at 120.0 s (the last tick, no damage); it now casts at 114.05 s, when Cosette's next skill is too late.
MCC_TOTAL = 13249843.999100873


@pytest.fixture(scope="module")
def mcc(gd):
    return load_team(gd, TEAMS / "mistique_chixia_cosette.yaml")


@pytest.fixture(scope="module")
def cft(gd):
    return load_team(gd, TEAMS / "chitose_freesia_teresa.yaml")


def run(gd, team, build=Build()):
    """simulate, plus every cast as (member, action, time) and the fight object."""
    casts, fights = [], []
    orig_cast, orig_init = S._Fight.cast, S._Fight.__init__

    def cast(self, m, name, t, from_cd=True):
        casts.append((m.idx, name, round(t, 6)))
        return orig_cast(self, m, name, t, from_cd)

    def init(self, *a, **k):
        orig_init(self, *a, **k)
        fights.append(self)
    S._Fight.cast, S._Fight.__init__ = cast, init
    try:
        r = simulate(gd, team, build)
    finally:
        S._Fight.cast, S._Fight.__init__ = orig_cast, orig_init
    return r, casts, fights[0]


def times(casts, mi, name):
    return [t for i, n, t in casts if i == mi and n == name]


def test_existing_team_hold_unchanged(gd, mcc):
    assert simulate(gd, mcc, Build()).total == pytest.approx(MCC_TOTAL, rel=1e-9)


def test_max_wait_cd_is_own_cooldown(gd, mcc):
    free = replace(mcc, hold=[])
    _, _, fight = run(gd, free)
    cd = fight.members[2].cd["skill"]
    t0 = simulate(gd, free, Build()).first_cast[(2, "skill")]
    held = replace(mcc, hold=[{"member": 2, "action": "skill", "until": "while:mark:4", "max_wait": "cd"}])
    assert simulate(gd, held, Build()).first_cast[(2, "skill")] == pytest.approx(t0 + cd, abs=0.06)


def test_never(gd, mcc):
    for action in ("skill", "ult"):
        team = replace(mcc, hold=[{"member": 2, "action": action, "until": "never"}])
        assert simulate(gd, team, Build()).casts[(2, action)] == 0


def test_until_or(gd, mcc):
    free = simulate(gd, replace(mcc, hold=[]), Build()).first_cast[(0, "ult")]
    rule = {"member": 0, "action": "ult", "until": "while:mark:4|while:cast_within:0:skill:999", "max_wait": 5}
    assert simulate(gd, replace(mcc, hold=[rule]), Build()).first_cast[(0, "ult")] == pytest.approx(free)


def test_predicted_wait_longer_than_max_wait_casts_now(gd, mcc):
    _, casts, _ = run(gd, replace(mcc, hold=[]))
    t_ult = times(casts, 0, "ult")[0]
    nxt = [t for t in times(casts, 2, "skill") if t > t_ult]
    assert nxt and nxt[0] - t_ult > 0.2   # Cosette's skill is still on cooldown when the ult is ready
    rule = {"member": 0, "action": "ult", "until": "while:cast_within:2:skill:0.5", "max_wait": 0.1}
    assert simulate(gd, replace(mcc, hold=[rule]), Build()).first_cast[(0, "ult")] == pytest.approx(t_ult)


def test_cast_between(gd, mcc):
    rule = {"member": 0, "action": "ult", "until": "while:cast_between:2:skill:0.5:0.7", "max_wait": 30}
    _, casts, fight = run(gd, replace(mcc, hold=[rule]))
    cos = times(casts, 2, "skill")
    ults = times(casts, 0, "ult")
    assert ults
    span = fight.hit_span(fight.members[0], "ult")
    for u in [u for u in ults if u < mcc.fight_length - span - 12]:   # before the end-of-fight release can apply
        age = u - max(c for c in cos if c <= u)
        assert 0.5 - 1e-6 <= age <= 0.75


def test_charges_condition(gd, cft):
    free, fcasts, fight = run(gd, replace(cft, hold=[]))
    full = fight.members[0].max_charges["skill"]
    assert full >= 2
    seen = []
    orig = S._Fight.cast

    def cast(self, m, name, t, from_cd=True):
        if m.idx == 0 and name == "skill" and from_cd and t < cft.fight_length - 30:   # not the end-of-fight release
            self.refill(m, name, t)
            seen.append(m.charges[name])
        return orig(self, m, name, t, from_cd)
    S._Fight.cast = cast
    try:
        held = simulate(gd, replace(cft, hold=[{"member": 0, "action": "skill",
                                                 "until": "while:charges:0:skill:full", "max_wait": 1000}]), Build())
    finally:
        S._Fight.cast = orig
    assert seen and all(c == full for c in seen[1:] if c)   # every later cast starts from full uses
    assert held.first_cast[(0, "skill")] == pytest.approx(free.first_cast[(0, "skill")])
    assert held.casts[(0, "skill")] <= free.casts[(0, "skill")]


def test_auto_end(gd, team):
    free = simulate(gd, replace(team, hold=[]), Build())
    held_team = replace(team, hold=[{"member": 0, "action": "skill", "until": "while:auto_end", "max_wait": 1000}])
    r, casts, fight = run(gd, held_team)
    assert r.casts[(0, "skill")] > 1
    assert r.first_cast[(0, "skill")] >= free.first_cast[(0, "skill")] - 1e-9
    # each skill after the first comes right after a finished string, so strings never get cut
    assert r.casts[(0, "auto")] >= r.casts[(0, "skill")] - 1


def test_auto_end_without_autos(gd, mcc):
    # a main with no auto string: nothing to wait for
    _, _, fight = run(gd, replace(mcc, fight_length=1.0))
    fight.auto_hits = []
    assert fight.condition("while:auto_end", 0.5) == 1


NEVER_TRUE = "while:squad:1:4"   # four Aqua Trekkers in a squad of three


def test_no_ult_banked_at_end(gd, team):
    held = replace(team, hold=[{"member": 0, "action": "ult", "until": NEVER_TRUE, "max_wait": 1000}])
    r, casts, fight = run(gd, held)
    span = fight.hit_span(fight.members[0], "ult")
    ults = times(casts, 0, "ult")
    assert len(ults) == 1
    assert team.fight_length - span - team.tick - 1e-6 <= ults[0] <= team.fight_length - span + 1e-6


def test_no_uses_banked_at_end(gd, cft):
    held = replace(cft, hold=[{"member": 0, "action": "skill", "until": NEVER_TRUE, "max_wait": 1000}])
    r, casts, fight = run(gd, held)
    m = fight.members[0]
    span = fight.hit_span(m, "skill")
    skills = times(casts, 0, "skill")
    assert len(skills) == m.max_charges["skill"]
    assert skills[-1] <= cft.fight_length - span + 1e-6


def test_never_is_exempt(gd, team):
    held = replace(team, hold=[{"member": 0, "action": "ult", "until": "never"}])
    assert simulate(gd, held, Build()).casts[(0, "ult")] == 0
