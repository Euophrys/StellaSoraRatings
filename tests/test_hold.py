"""Team-file `hold` rules: own-cooldown waits, never, `|` alternatives, predicted waits, new conditions, end of fight."""
from dataclasses import replace
from pathlib import Path

import pytest
from ssr import sim as S
from ssr.sim import simulate
from ssr.team import Build, load_team

TEAMS = Path(__file__).parent / "fixtures"   # frozen copies of team files: never load teams/, the build page saves over it

MCC_TOTAL = 11918435.010427034   # mistique_chixia_cosette with its own hold, captured before the hold rework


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
