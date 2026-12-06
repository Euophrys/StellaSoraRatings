"""Event and status plumbing: shared status names, event suffixes everywhere, ICDs on tick boundaries, queued
minion hits."""
import math
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
import ssr.sim as sim
from ssr.effects import Modifier, Trigger
from ssr.kit import HitSpec, ResolvedPotential
from ssr.sim import _Fight, _Mod, simulate
from ssr.team import Build, load_team

TEAMS = Path(__file__).parent / "fixtures"   # frozen copies of team files: never load teams/, the build page saves over it


def _bar_off(team):
    return replace(team, enemy=replace(team.enemy, resilience=0))


def _status(name, event, duration=1.0, icd=0.0):
    return Modifier(stat=0, value=0, target="main", name=name, source="test",
                    trigger=Trigger(event=event, duration=duration, icd=icd))


def _procs(*procs):
    return ResolvedPotential(potential_id=-1, level=1, modifiers=[], notes=[], add_hits={}, replace_hits={},
                             add_actions={}, mark_tags=(), extra_casts={}, reset_cd={}, cd_reduce=None,
                             procs=list(procs))


def test_status_from_several_buffs_counts_all_of_them(gd, team):
    """Two buffs giving one status (Teresa's Surging Shield from her skill and from squadmates' casts): it's up
    whenever either source has it, not only while the last one defined does."""
    team = _bar_off(team)
    a, b = _status("s", "timer:20"), _status("s", "timer:30")
    only_a = simulate(gd, team, Build(), extra=[(0, a)]).status_time["s"]
    only_b = simulate(gd, team, Build(), extra=[(0, b)]).status_time["s"]
    both = simulate(gd, team, Build(), extra=[(0, a), (0, b)]).status_time["s"]
    shared = len(set(range(0, int(team.fight_length), 20)) & set(range(0, int(team.fight_length), 30)))
    assert both == pytest.approx(only_a + only_b - shared, abs=0.2)


def test_once_is_kept_until_the_trigger_fires(gd, team):
    """`&once&while:`: matches while the condition is off don't use up the once (timer:10 at 0, 10, 20 miss the
    gate; at 30 the gate, up 25-31, lets it through)."""
    team = _bar_off(team)
    gate = _status("gate", "timer:25", duration=6.0)
    once = _status("once", "timer:10&while:status:gate&once", duration=2.0)
    r = simulate(gd, team, Build(), extra=[(0, gate), (0, once)])
    assert r.status_time["once"] == pytest.approx(2.0, abs=0.1)


def test_recent_combines_with_another_suffix(gd, team):
    once = _status("once", "damage:main&recent:skill_dmg:5&once", duration=2.0)
    r = simulate(gd, team, Build(), extra=[(0, once)])
    assert r.status_time["once"] == pytest.approx(2.0, abs=0.1)


def test_unknown_event_suffix_is_an_error(gd, team):
    with pytest.raises(ValueError, match="unknown suffix"):
        simulate(gd, team, Build(), extra=[(0, _status("x", "damage:main&sometimes"))])


def test_proc_event_takes_while_suffix(gd, team):
    team = _bar_off(team)
    gate = _status("gate", "timer:25", duration=7.0)
    seen = _status("pinged", "marker:main:ping")

    def pinged(event):
        p = HitSpec(hit_id=0, tags=("ping",), event=event)
        return simulate(gd, team, Build(), extra=[(0, gate), (0, seen), (0, _procs(p))]).status_time.get("pinged", 0)
    free, gated = pinged("timer:10"), pinged("timer:10&while:status:gate")
    assert 0 < gated < free


def test_conditions_take_support_and_any(gd, team):
    team = _bar_off(team)

    def up(who):
        r = simulate(gd, team, Build(), extra=[(0, _status("s", f"timer:1&while:cast_within:{who}:skill:2"))])
        return r.status_time.get("s", 0)
    s1, s2, sup, anyone = up(1), up(2), up("support"), up("any")
    assert sup >= max(s1, s2) > 0
    assert anyone >= sup


def test_icd_ends_on_the_tick_it_should():
    """step * dt arithmetic leaves t - last a hair under the ICD; the activation still counts."""
    dt, icd = 0.05, 0.3
    s0 = next(s for s in range(1000) if (s + 6) * dt - s * dt < icd)
    md = _Mod(_status("s", "x", icd=icd), 0, [0], event="x")
    fight = SimpleNamespace(refresh_stacks=True)
    assert _Fight.activate(fight, md, s0 * dt)
    assert not _Fight.activate(fight, md, (s0 + 5) * dt)
    assert _Fight.activate(fight, md, (s0 + 6) * dt)


def test_minion_hits_land_in_order_and_within_the_fight(gd, monkeypatch):
    """A minion attack with several hits queues them: none land early (out of order) or after the fight's end."""
    team = load_team(gd, TEAMS / "nanoha_ann_canace.yaml")
    times = []
    land = _Fight.land

    def spy(self, t, mi, h, action, cid):
        if action == "minion":
            times.append(t)
        return land(self, t, mi, h, action, cid)
    monkeypatch.setattr(sim._Fight, "land", spy)
    simulate(gd, team, Build())
    assert times and times == sorted(times)
    assert max(times) <= team.fight_length + 1e-9


def test_crit_counter_per_listener():
    """Each listener adds the hit's Crit Rate and crits when it passes 1, from 0.5: 50% crits hits 1, 3, 5..."""
    fight = SimpleNamespace(crit_acc={}, crit_p=0.5)
    ok = lambda key: _Fight.crit_ok(fight, key, "crit:0:shot")
    assert [ok("a") for _ in range(4)] == [True, False, True, False]
    fight.crit_p = 0.3
    assert [ok("b") for _ in range(5)] == [False, True, False, False, True]   # 0.8, 1.1, 0.4, 0.7, 1.0
    assert _Fight.crit_ok(fight, "c", "hit:0:shot")   # other events always pass


def _crit_pings(gd, team, extra=(), event="crit:main"):
    """(crit procs fired, the summed Crit Rate of the hits they heard) over one fight."""
    p = HitSpec(hit_id=0, tags=("ping",), event=event)
    seen = {"fired": 0, "mass": 0.0}
    crit_ok = _Fight.crit_ok

    def spy(self, key, ev):
        hit = crit_ok(self, key, ev)
        if key[0] == "proc" and key[2] is p:
            seen["mass"] += self.crit_p
            seen["fired"] += hit
        return hit
    mp = pytest.MonkeyPatch()
    mp.setattr(sim._Fight, "crit_ok", spy)
    try:
        simulate(gd, team, Build(), extra=[(0, _procs(p)), *extra])
    finally:
        mp.undo()
    return seen["fired"], seen["mass"]


def test_crit_events_follow_crit_rate(gd, team):
    """`crit:` procs fire as often as the hits' summed Crit Rate says, and more with a Crit Rate buff."""
    from ssr.stats import CRIT_RATE
    fired, mass = _crit_pings(gd, team)
    assert fired > 0 and abs(fired - mass) <= 1
    buff = Modifier(stat=CRIT_RATE, value=0.3, target="main", source="test")
    more, mass2 = _crit_pings(gd, team, extra=[(0, buff)])
    assert abs(more - mass2) <= 1 and more > fired
    none = Modifier(stat=CRIT_RATE, value=-5.0, target="main", source="test")
    assert _crit_pings(gd, team, extra=[(0, none)])[0] == 0


def test_crit_event_takes_tags(gd, team):
    """`crit:<who>:<tag>` only hears that tag's hits, like `hit:`."""
    all_hits = _crit_pings(gd, team)[1]
    autos = _crit_pings(gd, team, event="crit:main:auto_dmg")[1]
    assert 0 < autos < all_hits


def test_proc_resets_a_cooldown(gd, team):
    """`resets: [skill]`: a proc that makes the skill ready again ("a Crit Hit resets the Main Skill's Cooldown")
    gives more skill casts."""
    team = _bar_off(team)
    base = simulate(gd, team, Build()).casts[(0, "skill")]
    p = HitSpec(hit_id=0, tags=("reset",), event="cast:main:skill", resets=("skill",))
    more = simulate(gd, team, Build(), extra=[(0, _procs(p))]).casts[(0, "skill")]
    assert more > base
