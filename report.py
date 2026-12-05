"""sessions/<date-time>/transcript.md + report.md. Every session is recorded. Audio never saved."""
import json
import time

import ai
import config as C
import metrics

NAMES = {"I": "Interviewer", "S": "Student", "?": "?", "B": "Background voice"}


def mmss(t):
    t = int(t or 0)
    return f"{t // 60:02d}:{t % 60:02d}"


def transcript_md(o, bg=True):
    """bg=False: leave out background-voice lines (the AI narrative judges the student only)."""
    lines = ["# Transcript", ""]
    phase = None
    for ev in sorted(o.log + [{"t": s["t"], "kind": "_seg", "seg": s} for s in o.transcript], key=lambda e: e["t"]):
        if ev["kind"] == "phase" and ev["phase"] != phase:
            phase = ev["phase"]
            lines += ["", f"## {phase.title()}" + (f" ({ev.get('cart')})" if ev.get("cart") else ""), ""]
        elif ev["kind"] == "_seg":
            s = ev["seg"]
            if s.get("speaker") == "B":
                if bg:
                    lines.append(f"_[{mmss(s['t'])}] Background voice (not sent to the interviewer): {s['text']}_")
                continue
            tag = " _(wrap-up)_" if s.get("wrap") else " _(improvised, beyond the problem bank)_" if s.get("improvised") else ""
            lines.append(f"**[{mmss(s['t'])}] {NAMES.get(s['speaker'], s['speaker'])}:**{tag} {s['text']}")
    return "\n".join(lines) + "\n"


def cell(s):
    """Table-cell safe: a '|' (e.g. $|x|+|y|=1$) must not split the row."""
    return str(s if s is not None else "").replace("\n", " ").replace("|", "\\|")


def stats_md(o):
    out = ["| Stage | Time | Hints | Errors (self-corrected) | Extensions | Level |", "|---|---|---|---|---|---|"]
    for k, g in o.s["stage_log"].items():
        end = g["end"] if g["end"] is not None else o.now()
        errs = g["errors"]
        sc = sum(e["self_corrected"] for e in errs)
        out.append(f"| {k} {cell(g['goal'])} | {mmss(end - g['start'])} | {g['hints']} | {len(errs)} ({sc}) | "
                   f"{g['extensions']} | {g['level_start']}→{g.get('level_end', o.level)} |")
    notes = [f"- {e['note']} ({'self-corrected' if e['self_corrected'] else 'flagged'})"
             for g in o.s["stage_log"].values() for e in g["errors"]]
    return "\n".join(out) + ("\n\n**Errors**\n" + "\n".join(notes) if notes else "")


def _head(o, smd):
    note = (f"_Interrupted at {mmss(o.now())}: the dashboard was closed or the app stopped mid-interview. "
            "Resume it from the start screen to finish it; this report covers what happened so far._\n\n"
            if o.s.get("interrupted") else "")
    if o.s.get("content_done_at") is not None:
        note += (f"_All bank content covered at {mmss(o.s['content_done_at'])}; later questions were improvised by the "
                 "interviewer, not from the problem bank._\n\n")
    w = o.s.get("wrap")
    if w:
        why = {"time": "time", "student asked": "the student asked to finish"}.get(w.get("why"), w.get("why") or "time")
        end = next((e for e in reversed(o.log) if e.get("kind") == "wrap_end"), None)
        how = {"remarks": "the interviewer's final remarks", "cap": "the wrap-up time cap", "time": "the time limit"}.get(
            (end or {}).get("why"), "")
        note += f"_Wrap-up began at {mmss(w.get('at'))} ({why})" + (f"; ended by {how}" if how else "") + "._\n\n"
    return (f"# Mock interview report\n\n{time.strftime('%d %B %Y, %H:%M')} · {mmss(o.now())} total · "
            f"main: `{o.s['main_id']}` · warm-up: `{o.s['warmup_id'] or '-'}` · final level {o.level}/5\n\n{note}"
            f"{metrics.md(dict(metrics.compute(o), mute=bool(o.s.get('mute'))))}\n## Per stage\n\n{smd}\n\n")


def quick_md(o):
    """Report without the AI narrative (app stopping now): checklist + per-stage stats."""
    return _head(o, stats_md(o)) + "_No written feedback yet: the app stopped before it could be written. Resume the interview, or press Write report on the start screen._\n"


async def build(o):
    """Always generate the full report (in memory). Consent only decides whether it hits disk."""
    gen = getattr(o, "gen", None)
    tmd, smd = transcript_md(o, bg=False), stats_md(o)
    if o.s.get("mute"):
        boards = [f"[{mmss(e['t'])}] board: {e.get('text', '')}" for e in o.log if e.get("kind") == "board_seen"]
        smd = ("MUTE INTERVIEW: the student was somewhere they could not talk; they worked on the board and typed. "
               "Judge the written working (board notes below). Never criticise lack of talking, thinking aloud, "
               "silence or fillers.\n\n" + smd)
        tmd = tmd + "\n\nBoard notes over time:\n" + "\n".join(boards[-40:])
    head = _head(o, smd)          # before the slow call: a reset may come meanwhile
    try:
        narrative = await ai.report_narrative(smd, tmd, o.personal["statement"] if o.s["personal_on"] else "")
    except Exception as e:
        narrative = f"_Narrative failed: {e}. Press Retry._"
    if getattr(o, "gen", None) != gen:
        return head + narrative.strip() + "\n"     # session reset meanwhile: caller drops it, o untouched
    o.report_md = head + narrative.strip() + "\n" + board_md(o)
    return o.report_md


def board_md(o):
    """Final board state per page, linked from the session's board/ folder."""
    d = getattr(o, "report_dir", None)
    shots = sorted((d / "board").glob("*.png")) if d and (d / "board").exists() else []
    last = {}
    for f in shots:
        last[f.stem.rsplit("-p", 1)[-1]] = f.name
    if not last:
        return ""
    return "\n## Board\n\n" + "\n".join(f"![page {int(k) + 1}](board/{v})" for k, v in sorted(last.items())) + \
        f"\n\n_{len(shots)} snapshots in `board/`._\n"


def save(o):
    """Write transcript + report (always). Audio never saved."""
    d = session_dir(o)
    d.mkdir(parents=True, exist_ok=True)
    (d / "transcript.md").write_text(transcript_md(o))
    (d / "transcript.jsonl").write_text("\n".join(json.dumps(s) for s in o.transcript) + "\n")
    if getattr(o, "report_md", None):
        (d / "report.md").write_text(o.report_md)
    o.report_dir = d
    return d


def session_dir(o):
    d = getattr(o, "report_dir", None) or C.SESSIONS / time.strftime("%Y-%m-%d_%H-%M-%S")
    d.mkdir(parents=True, exist_ok=True)
    o.report_dir = d
    return d


def autosave(o):
    """Live recording: transcript + state written as the session runs, so nothing is lost on a restart."""
    d = session_dir(o)
    (d / "transcript.md").write_text(transcript_md(o))
    (d / "transcript.jsonl").write_text("\n".join(json.dumps(s, default=str) for s in o.transcript) + "\n")
    (d / "live.json").write_text(json.dumps({"t0": o.t0, "s": o.s, "log": o.log, "main_id": o.s.get("main_id"),
                                             "stage": o.s.get("stage")}, default=str))
    return d


async def write(o):
    md = await build(o)
    return save(o), md
