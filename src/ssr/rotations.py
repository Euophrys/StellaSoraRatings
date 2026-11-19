"""Rotation screen: one team, every rotation change the kits suggest, each run once at max potentials.

The simulator casts every ult and skill the moment it's ready. Each case here is one team-file `hold:` entry that
plays differently: never cast an action, hold it until another member's cast has landed, hold it for a break, or
let the main's auto string finish first. Holds wait at most the action's own cooldown (a few fixed caps for ults,
which have none), and the engine releases them before the fight ends (specs/README.md, Team file extras).

Design: docs/superpowers/specs/2026-11-19-rotation-search-design.md.
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path

import yaml

from .data import DEFAULT_DATA_ROOT, GameData
from .game import levelled_potentials
from .parallel import simulate_many
from .sim import action_profiles
from .team import Build, TeamConfig, load_team

ULT_CAPS = (5, 10, 20)   # seconds an ult may wait (ults have no cooldown to wait for)
SYNC_WINDOW = 0.5        # s after the gap in which a synced action may still go


@dataclass(frozen=True)
class Case:
    label: str
    hold: dict
    replaces: bool   # the team file already holds this action; the case replaces that entry


def max_build(gd: GameData, team: TeamConfig) -> Build:
    """Every levelled potential of every member at the team's max level (pinks come from the team file)."""
    return Build({(m.char_id, p): team.max_level for m in team.members
                  for p in levelled_potentials(gd, m.char_id, m.role)})


def generate_cases(gd: GameData, team: TeamConfig, build: Build) -> list[Case]:
    """Every rotation case for the team (the baseline is the team as written, not a case)."""
    profiles = action_profiles(gd, team, build)
    names = [gd.char_name(m.char_id) for m in team.members]
    held = {(int(h["member"]), h["action"]) for h in team.hold}
    has_bar = team.enemy.resilience > 0 and team.enemy.breaks
    auto = team.members[0].kit.actions.get("auto")
    main_autos = bool(auto and auto.hits)
    out: list[Case] = []

    def add(mi: int, a: str, what: str, until: str, uncapped: bool = False):
        tag = " [replaces team hold]" if (mi, a) in held else ""
        if until == "never" or uncapped:   # uncapped: the until can't waste anything (stored uses release when full)
            out.append(Case(f"{names[mi]} {a}: {what}{tag}", {"member": mi, "action": a, "until": until},
                            (mi, a) in held))
            return
        waits = [(c, f" (≤{c} s)") for c in ULT_CAPS] if a == "ult" else [("cd", "")]
        for mw, cap in waits:
            out.append(Case(f"{names[mi]} {a}: {what}{cap}{tag}",
                            {"member": mi, "action": a, "until": until, "max_wait": mw}, (mi, a) in held))

    for mi, prof in enumerate(profiles):
        for a, p in prof.items():
            add(mi, a, "never", "never")
            for bi, bprof in enumerate(profiles):
                if bi == mi:
                    continue
                for x, q in bprof.items():
                    gap = round(max(0.0, q.first_hit - p.first_hit), 3)   # first hit after theirs (some casts linger ~20 s)
                    add(mi, a, f"sync after {names[bi]} {x} (+{gap:.2f} s)",
                        f"while:cast_between:{bi}:{x}:{gap:g}:{gap + SYNC_WINDOW:g}")
            if has_bar:
                until = "while:broken" + (f"|while:charges:{mi}:{a}:full" if p.charges > 1 else "")
                add(mi, a, "wait for break", until, uncapped=p.charges > 1)
            if mi == 0 and main_autos:
                add(mi, a, "finish auto string", "while:auto_end")
    return out


def case_team(team: TeamConfig, case: Case) -> TeamConfig:
    """The team with the case's hold in place of any hold it has on the same action."""
    key = (case.hold["member"], case.hold["action"])
    kept = [h for h in team.hold if (int(h["member"]), h["action"]) != key]
    return replace(team, hold=kept + [case.hold])


@dataclass
class CaseResult:
    case: Case | None   # None: the baseline (the team as written)
    total: float
    delta: float        # total / baseline - 1
    casts_changed: dict = field(default_factory=dict)   # (member, action) -> (baseline casts, case casts)


def screen(gd: GameData, team: TeamConfig) -> list[CaseResult]:
    """The baseline, then every case best first, all at max potentials in one batch."""
    build = max_build(gd, team)
    cases = generate_cases(gd, team, build)
    calls = [dict(build=build)] + [dict(build=build, hold=case_team(team, c).hold) for c in cases]
    results = simulate_many(gd, team, calls)
    base = results[0]
    out = []
    for c, r in zip(cases, results[1:]):
        changed = {k: (base.casts.get(k, 0), n) for k, n in r.casts.items()
                   if n != base.casts.get(k, 0)}
        out.append(CaseResult(c, r.total, r.total / base.total - 1 if base.total else 0.0, changed))
    out.sort(key=lambda x: -x.delta)
    return [CaseResult(None, base.total, 0.0)] + out


def format_table(team: TeamConfig, results: list[CaseResult], verbose: bool = False, yaml_out: bool = False,
                 names: list[str] | None = None) -> str:
    base, rows = results[0], results[1:]
    breaks = "on" if team.enemy.resilience > 0 and team.enemy.breaks else "off"
    lines = [f"Rotation screen: {team.name} (max potentials, {team.fight_length:g} s, breaks {breaks})",
             f"baseline total {base.total:,.0f}", ""]
    shown = [r for r in rows if r.delta != 0 or r.casts_changed]
    idle = [r for r in rows if not (r.delta != 0 or r.casts_changed)]
    width = max([len(r.case.label) for r in shown] + [4])
    lines.append(f"{'#':>3}  {'case':<{width}}  {'total':>15}  {'vs base':>8}  casts changed")
    for i, r in enumerate(shown, 1):
        casts = ", ".join(f"{_who(names, mi)} {'auto strings' if a == 'auto' else a} {b}→{c}" for (mi, a), (b, c) in sorted(r.casts_changed.items())) or "-"
        lines.append(f"{i:>3}  {r.case.label:<{width}}  {r.total:>15,.0f}  {r.delta:>+8.2%}  {casts}")
        if yaml_out:
            lines.append(f"{'':>5}{yaml.safe_dump([r.case.hold], default_flow_style=True, sort_keys=False).strip()}")
    if idle:
        lines.append(f"{'':>5}no effect: {len(idle)} cases" + (" (hold never changed anything)" if not verbose else ":"))
        if verbose:
            lines += [f"{'':>7}{r.case.label}" for r in idle]
    return "\n".join(lines)


def _who(names: list[str] | None, mi: int) -> str:
    return names[mi] if names else f"#{mi}"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Every rotation change the kits suggest, each run once at max potentials")
    ap.add_argument("team", help="team file")
    ap.add_argument("-v", "--verbose", action="store_true", help="list the cases that changed nothing")
    ap.add_argument("--yaml", action="store_true", help="print each case's hold: entry, ready to paste")
    a = ap.parse_args(argv)
    gd = GameData(DEFAULT_DATA_ROOT)
    try:
        team = load_team(gd, Path(a.team))
    except (OSError, ValueError, KeyError) as e:
        print(f"{a.team}: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(2)
    names = [gd.char_name(m.char_id) for m in team.members]
    print(format_table(team, screen(gd, team), a.verbose, a.yaml, names))


if __name__ == "__main__":
    main()
