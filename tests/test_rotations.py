"""Rotation screen: action profiles, case generation, ranking and the CLI."""
from dataclasses import replace
from pathlib import Path

import pytest
from ssr.parallel import simulate_many
from ssr.rotations import case_team, format_table, generate_cases, main, max_build, screen
from ssr.sim import action_profiles
from ssr.team import load_team

TEAMS = Path(__file__).parent / "fixtures"   # frozen copies of team files: never load teams/, the build page saves over it


@pytest.fixture(scope="module")
def cft(gd):
    return load_team(gd, TEAMS / "chitose_freesia_teresa.yaml")


@pytest.fixture(scope="module")
def noya_cases(gd, team):
    return generate_cases(gd, team, max_build(gd, team))


def test_profiles(gd, team, cft):
    main = action_profiles(gd, team, max_build(gd, team))[0]
    assert {"skill", "ult"} <= set(main)
    assert all(p.first_hit <= p.last_hit for p in main.values())
    assert main["ult"].cd == 0 and main["skill"].cd > 0
    assert action_profiles(gd, cft, max_build(gd, cft))[0]["skill"].charges >= 2


def test_generates_every_family(gd, team, noya_cases):
    name = gd.char_name(team.members[0].char_id)
    labels = [c.label for c in noya_cases]
    assert f"{name} skill: never" in labels
    assert any(lb.startswith(f"{name} skill: sync after ") for lb in labels)
    assert f"{name} skill: finish auto string" in labels
    ults = [c for c in noya_cases if c.hold["action"] == "ult" and c.hold["until"] != "never"]
    assert ults and all(c.hold["max_wait"] in (5, 10, 20) for c in ults)
    assert sorted({c.hold["max_wait"] for c in ults}) == [5, 10, 20]
    assert all(c.hold["max_wait"] == "cd" for c in noya_cases
               if c.hold["action"] == "skill" and c.hold["until"] != "never")
    has_bar = team.enemy.resilience > 0 and team.enemy.breaks
    assert any("wait for break" in lb for lb in labels) == has_bar


def test_no_break_cases_without_bar(gd, team):
    flat = replace(team, enemy=replace(team.enemy, resilience=0))
    assert not any("wait for break" in c.label for c in generate_cases(gd, flat, max_build(gd, flat)))


def test_charged_break_case_releases_on_full(gd, cft):
    cases = generate_cases(gd, cft, max_build(gd, cft))
    brk = [c for c in cases if c.hold["member"] == 0 and c.hold["action"] == "skill" and "break" in c.label]
    assert brk and brk[0].hold["until"] == "while:broken|while:charges:0:skill:full"


def test_support_without_ult_skipped(gd):
    acl = load_team(gd, TEAMS / "amber_chixia_laru.yaml")   # Snowish Laru's ult needs Fuyuka in the squad
    laru = gd.char_name(acl.members[2].char_id)
    assert "ult" not in action_profiles(gd, acl, max_build(gd, acl))[2]
    labels = [c.label for c in generate_cases(gd, acl, max_build(gd, acl))]
    assert not any(lb.startswith(f"{laru} ult") or f"after {laru} ult" in lb for lb in labels)


def test_replaces_team_hold(gd):
    mcc = load_team(gd, TEAMS / "mistique_chixia_cosette.yaml")
    cases = [c for c in generate_cases(gd, mcc, max_build(gd, mcc)) if (c.hold["member"], c.hold["action"]) == (0, "ult")]
    assert cases and all(c.replaces and c.label.endswith("[replaces team hold]") for c in cases)
    held = case_team(mcc, cases[0]).hold
    assert [h for h in held if (h["member"], h["action"]) == (0, "ult")] == [cases[0].hold]


def test_cases_simulate(gd, team, noya_cases):
    build = max_build(gd, team)
    for c in noya_cases:
        simulate_many(gd, case_team(team, c), [dict(build=build)])


def test_sync_gap_from_first_hits(gd, team, noya_cases):
    # Firefly's skill lingers for ~19 s: the sync waits for its first hit, not its last
    prof = action_profiles(gd, team, max_build(gd, team))
    gap = max(0.0, prof[1]["skill"].first_hit - prof[0]["skill"].first_hit)
    c = next(c for c in noya_cases if c.hold["action"] == "skill" and "after Firefly skill" in c.label)
    assert c.hold["until"] == f"while:cast_between:1:skill:{round(gap, 3):g}:{round(gap, 3) + 0.5:g}"
    assert gap < 5


@pytest.fixture(scope="module")
def screened(gd, team):
    return screen(gd, team)


def test_screen_baseline_first_and_sorted(screened):
    assert screened[0].case is None and screened[0].delta == 0
    deltas = [r.delta for r in screened[1:]]
    assert deltas == sorted(deltas, reverse=True)


def test_never_skill_loses(gd, team, screened):
    name = gd.char_name(team.members[0].char_id)
    r = next(r for r in screened[1:] if r.case.label == f"{name} skill: never")
    assert r.delta < 0 and r.casts_changed[(0, "skill")][1] == 0


def test_hold_override_matches_case_team(gd, team, screened):
    from ssr.sim import simulate
    r = next(r for r in screened[1:] if r.delta != 0)
    assert simulate(gd, case_team(team, r.case), max_build(gd, team)).total == pytest.approx(r.total, rel=1e-12)


def test_format_table(team, screened):
    out = format_table(team, screened, verbose=False, yaml_out=False)
    assert "baseline total" in out and "%" in out
    if any(r.delta == 0 and not r.casts_changed for r in screened[1:]):
        assert "no effect:" in out
    assert "until:" in format_table(team, screened, verbose=False, yaml_out=True)


def test_cli_bad_path():
    with pytest.raises(SystemExit) as e:
        main(["nope.yaml"])
    assert e.value.code == 2


def test_charged_break_case_banks_uses(gd, cft):
    # Chitose banks every stored use for a break: no cooldown cap (one recharge would cast before the bank fills)
    cases = generate_cases(gd, cft, max_build(gd, cft))
    brk = next(c for c in cases if c.hold["member"] == 0 and c.hold["action"] == "skill" and "break" in c.label)
    assert "max_wait" not in brk.hold


def test_casts_changed_shows_auto_strings(gd, cft):
    res = screen(gd, cft)
    r = next(r for r in res[1:] if r.case.label.endswith("finish auto string") and r.case.hold["action"] == "skill")
    assert (0, "auto") in r.casts_changed
