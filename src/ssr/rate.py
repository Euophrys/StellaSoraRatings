"""Rating pipeline: discs -> emblems -> reference build -> potentials (design doc, Pipeline)."""
from __future__ import annotations

from dataclasses import dataclass, field

from .data import GameData
from .effects import disc_modifiers
from .game import available_discs, char_element, potential_pools
from .kit import resolve_potential
from .parallel import simulate_many
from .sim import SimResult, simulate
from .emblems import line_relevant, uses_auto_level
from .stats import DEF, ELEM_PEN_BASE
from .team import FILLER, Build, EmblemLine, EmblemSkillLevel, TeamConfig, emblem_lines

ALL_FILLER = ([(FILLER, 6)] * 3, [(FILLER, 6)] * 3)


def gain(base: SimResult, new: SimResult) -> float:
    return new.total / base.total - 1.0 if base.total else 0.0


# ---------------------------------------------------------------- discs

@dataclass
class DiscRow:
    disc_id: int
    name: str
    main_c1: float
    main_c6: float
    support_c1: float
    support_c6: float
    notes: list[str] = field(default_factory=list)


def rate_discs(gd: GameData, team: TeamConfig, disc_ids: list[int] | None = None, build: Build | None = None,
               emblems: bool = False, on_result=None) -> list[DiscRow]:
    """Each disc at C1 and C6 alone in one main or support slot (the other five filler), as the gain over six
    fillers. `on_result` is passed to `simulate_many` (progress and cancel)."""
    build = build or Build()
    if disc_ids is None:
        disc_ids = available_discs(gd)
    fill = (FILLER, 6)
    calls = [dict(build=build, emblems=emblems, discs=ALL_FILLER)]
    for d in disc_ids:
        for c in (1, 6):
            calls.append(dict(build=build, emblems=emblems, discs=([(d, c), fill, fill], [fill] * 3)))
            calls.append(dict(build=build, emblems=emblems, discs=([fill] * 3, [(d, c), fill, fill])))
    results = simulate_many(gd, team, calls, on_result)
    base, rest = results[0], iter(results[1:])
    rows = []
    for d in disc_ids:
        vals = {}
        unknown: set[str] = set()
        for c in (1, 6):
            r_main, r_sup = next(rest), next(rest)
            vals[("main", c)] = gain(base, r_main)
            vals[("support", c)] = gain(base, r_sup)
            unknown |= {u for u in r_main.unknown_modifiers if str(d) in u}
        decode_notes = disc_modifiers(gd, d, 1)[1]
        rows.append(DiscRow(d, gd.item_name(d), vals[("main", 1)], vals[("main", 6)],
                            vals[("support", 1)], vals[("support", 6)], decode_notes + sorted(unknown)))
    rows.sort(key=lambda r: -r.main_c1)
    return rows


# ---------------------------------------------------------------- emblems

@dataclass
class EmblemRow:
    member: int
    char_id: int
    line_name: str
    personal: float
    team: float
    notes: list[str] = field(default_factory=list)


def rate_emblems(gd: GameData, team: TeamConfig, build: Build, members: list[int] | None = None) -> list[EmblemRow]:
    lines = emblem_lines(gd)

    def second_line(line) -> bool:
        return isinstance(line, EmblemLine) and ELEM_PEN_BASE <= line.stat < ELEM_PEN_BASE + 6

    todo = []   # (member, line): one simulation each, plus one for a second line where that's rated
    for i, m in enumerate(team.members):
        if members is not None and i not in members:
            continue
        element = char_element(gd, m.char_id)
        sup_auto = uses_auto_level(gd, m.kit)
        todo += [(i, line) for line in lines if line_relevant(line, element, m.role, sup_auto)]
    calls = [dict(build=build, emblems=False)]
    for i, line in todo:
        calls += [dict(build=build, emblems=False, extra=[(i, line)] * k) for k in ((1, 2) if second_line(line) else (1,))]
    results = simulate_many(gd, team, calls)
    base, rest = results[0], iter(results[1:])
    rows = []
    for i, line in todo:
        m = team.members[i]
        r = next(rest)
        rows.append(EmblemRow(i, m.char_id, line.name,
                              r.by_member.get(i, 0) / base.by_member[i] - 1 if base.by_member.get(i) else 0.0,
                              gain(base, r)))
        if second_line(line):
            r2 = next(rest)
            rows.append(EmblemRow(i, m.char_id, f"{line.name} (2nd line)",
                                  r2.by_member.get(i, 0) / r.by_member[i] - 1 if r.by_member.get(i) else 0.0,
                                  gain(r, r2), ["gain of a second line on top of the first"]))
    return rows


# ---------------------------------------------------------------- potentials

def _candidates(gd: GameData, team: TeamConfig, i: int) -> list[tuple[int, str]]:
    m = team.members[i]
    pools = potential_pools(gd, m.char_id, m.role)
    return [(p, "normal") for p in pools["normal"]] + [(p, "common") for p in pools["common"]]


def build_reference(gd: GameData, team: TeamConfig, base: Build) -> Build:
    """`reference.include`: potential names always in the reference at its level (e.g. FL Noya's Astral Brilliance,
    so emblem PEN lines are rated on top of its 105 Lux PEN); the greedy picks come on top."""
    ref = base
    cfg = team.reference
    lv = int(cfg.get("level", 6))
    for name in cfg.get("include") or ():
        hits = [(m.char_id, p) for i, m in enumerate(team.members) for p, _ in _candidates(gd, team, i)
                if gd.item_name(p) == name]
        if not hits:
            raise KeyError(f"reference.include: no member has a normal / common potential named {name!r}")
        for cid, p in hits:
            ref = ref.with_potential(cid, p, lv)
    for _ in range(int(cfg.get("steps", 2))):
        cur = simulate(gd, team, ref)
        picks = []
        for i, m in enumerate(team.members):
            n_pick = int(cfg.get("main_picks", 2) if m.role == "main" else cfg.get("support_picks", 1))
            todo = [p for p, _kind in _candidates(gd, team, i) if (m.char_id, p) not in ref.potentials]
            results = simulate_many(gd, team, [dict(build=ref.with_potential(m.char_id, p, lv)) for p in todo])
            scored = [(gain(cur, r), p) for p, r in zip(todo, results)]
            scored.sort(key=lambda x: (-x[0], x[1]))
            picks += [(m.char_id, p) for _, p in scored[:n_pick]]
        for cid, p in picks:
            ref = ref.with_potential(cid, p, lv)
    return ref


@dataclass
class PotRow:
    member: int
    char_id: int
    potential_id: int
    name: str
    kind: str
    in_reference: bool
    gains: list[float]
    notes: list[str] = field(default_factory=list)


def rate_potentials(gd: GameData, team: TeamConfig, ref: Build, levels=range(1, 10),
                    only: list[tuple[int, int]] | None = None) -> list[PotRow]:
    levels = list(levels)
    todo = [(i, m, p, kind) for i, m in enumerate(team.members) for p, kind in _candidates(gd, team, i)
            if only is None or (m.char_id, p) in only]
    calls = [dict(build=ref)]
    for i, m, p, kind in todo:   # a reference potential is rated from the build without it
        in_ref = (m.char_id, p) in ref.potentials
        base_build = ref.without(m.char_id, p) if in_ref else ref
        calls += [dict(build=base_build)] * in_ref
        calls += [dict(build=base_build.with_potential(m.char_id, p, lv)) for lv in levels]
    results = simulate_many(gd, team, calls)
    ref_result, rest = results[0], iter(results[1:])
    rows = []
    for i, m, p, kind in todo:
        in_ref = (m.char_id, p) in ref.potentials
        base = next(rest) if in_ref else ref_result
        gains = []
        unknown: set[str] = set()
        for lv in levels:
            r = next(rest)
            gains.append(gain(base, r))
            unknown |= {u for u in r.unknown_modifiers if f"({p})" in u}
        rp = resolve_potential(gd, m.kit, p, 6)
        notes = list(dict.fromkeys(rp.notes + sorted(unknown)))
        if all(abs(g) < 1e-12 for g in gains):
            why = "no simulated damage value"
            blockers = [x for x in rp.excludes if (m.char_id, x) in ref.potentials or x in m.pinks]
            if blockers:
                why += f" (does nothing with {', '.join(gd.item_name(x) for x in blockers)})"
            elif not rp.modifiers and not rp.add_hits:
                why += " (utility/behaviour only, or not modelled)"
            elif rp.modifiers and all(mm.stat == DEF for mm in rp.modifiers):
                why += " (DEF only)"
            else:
                why += " (depends on something not in this build, or a stat with no effect here)"
            notes.insert(0, why)
        rows.append(PotRow(i, m.char_id, p, gd.item_name(p), kind, in_ref, gains, notes))
    return rows
