"""Rotation screen: one team, every rotation change the kits suggest, each run once at max potentials.

The simulator casts every ult and skill the moment it's ready. Each case here is one team-file `hold:` entry that
plays differently: never cast an action, hold it until another member's cast has landed, hold it for a break, or
let the main's auto string finish first. Holds wait at most the action's own cooldown (a few fixed caps for ults,
which have none), and the engine releases them before the fight ends (specs/README.md, Team file extras).

Design: docs/superpowers/specs/2026-11-19-rotation-search-design.md.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

from .data import GameData
from .game import levelled_potentials
from .sim import action_profiles
from .team import Build, TeamConfig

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

    def add(mi: int, a: str, what: str, until: str):
        tag = " [replaces team hold]" if (mi, a) in held else ""
        if until == "never":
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
                add(mi, a, "wait for break", until)
            if mi == 0 and main_autos:
                add(mi, a, "finish auto string", "while:auto_end")
    return out


def case_team(team: TeamConfig, case: Case) -> TeamConfig:
    """The team with the case's hold in place of any hold it has on the same action."""
    key = (case.hold["member"], case.hold["action"])
    kept = [h for h in team.hold if (int(h["member"]), h["action"]) != key]
    return replace(team, hold=kept + [case.hold])
