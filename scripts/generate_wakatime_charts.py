"""Generate GitHub-safe static SVG WakaTime charts (dark & light themes).

Pure Python stdlib — zero third-party dependencies.
Usage:
  Live API (GitHub Actions or local):
    WAKATIME_OAUTH_TOKEN=... python scripts/generate_wakatime_charts.py
  Local snapshot directory:
    python scripts/generate_wakatime_charts.py --from-dir C:/Users/kittu/projects/wakatime-charts/data
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import sys
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path

BASE_URL = "https://api.wakatime.com/api/v1"
ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = ROOT / "assets"
LOCAL_TOKEN_FALLBACK = Path(r"C:\Users\kittu\projects\wakatime-charts\.wakatime-oauth.token")

FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif"

# Privacy filters: exclude Google Meet call codes and untagged activity by default.
# Add any private repo names you want hidden via EXCLUDE_PROJECTS (comma-separated env var)
# or directly in DEFAULT_EXCLUDE_PROJECTS.
DEFAULT_EXCLUDE_PROJECTS = {"Unknown Project"}
DEFAULT_EXCLUDE_PREFIXES = ("Meet – ", "Meet - ")

THEMES = {
    "dark": {
        "bg": "#0d1117",
        "panel": "#161b22",
        "border": "#30363d",
        "ink": "#e6edf3",
        "ink2": "#c9d1d9",
        "muted": "#8b949e",
        "grid": "#21262d",
        "baseline": "#30363d",
        "coding": "#60a5fa",
        "ai": "#fbbf24",
        "ai_del": "#d97706",
        "docs": "#4ade80",
        "other": "#6e7681",
        "heat": ["#161b22", "#1e3a5f", "#1f6feb", "#388bfd", "#58a6ff"],
        "heat_stroke": "#21262d",
        "chip_bg": "#161b22",
        "chip_border": "#30363d",
    },
    "light": {
        "bg": "#ffffff",
        "panel": "#f6f8fa",
        "border": "#d0d7de",
        "ink": "#0f172a",
        "ink2": "#334155",
        "muted": "#57606a",
        "grid": "#eaeef2",
        "baseline": "#d0d7de",
        "coding": "#1d4ed8",
        "ai": "#b45309",
        "ai_del": "#d97706",
        "docs": "#166534",
        "other": "#64748b",
        "heat": ["#f1f5f9", "#bfdbfe", "#60a5fa", "#2563eb", "#1e3a8a"],
        "heat_stroke": "#e2e8f0",
        "chip_bg": "#f6f8fa",
        "chip_border": "#d0d7de",
    },
}


def esc(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def fmt_dur(sec: float) -> str:
    sec = max(0.0, float(sec or 0))
    if sec == 0:
        return "0m"
    if sec < 59.5:
        return f"{round(sec)}s"
    h = int(sec // 3600)
    m = round((sec % 3600) / 60)
    if m == 60:
        h += 1
        m = 0
    if h == 0:
        return f"{m}m"
    return f"{h}h {m}m"


def fmt_hrs(sec: float, dp: int = 1) -> str:
    return f"{(float(sec or 0) / 3600):.{dp}f}h"


def get_token() -> str:
    tok = os.environ.get("WAKATIME_OAUTH_TOKEN", "").strip()
    if tok:
        return tok
    if LOCAL_TOKEN_FALLBACK.exists():
        tok = LOCAL_TOKEN_FALLBACK.read_text(encoding="utf-8-sig").strip()
        if tok:
            return tok
    print("Missing WAKATIME_OAUTH_TOKEN env var (or pass --from-dir).", file=sys.stderr)
    sys.exit(1)


def fetch_json(path: str, token: str) -> dict:
    req = urllib.request.Request(
        BASE_URL + path,
        headers={"Authorization": f"Bearer {token}", "User-Agent": "kittupriyatham-profile-charts/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:200]
        print(f"WARN {path} -> HTTP {exc.code}: {body}", file=sys.stderr)
        return {}


def load_data(from_dir: Path | None) -> dict:
    if from_dir:
        def rd(name: str) -> dict:
            p = from_dir / f"{name}.json"
            return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        return {
            "all_time": rd("all_time").get("data", {}),
            "summaries_365d": rd("summaries_365d").get("data", []),
            "insights_languages_1y": rd("insights_languages_1y").get("data", {}).get("languages", []),
        }

    token = get_token()
    today = dt.date.today()
    start = (today - dt.timedelta(days=364)).isoformat()
    end = today.isoformat()
    return {
        "all_time": fetch_json("/users/current/all_time_since_today", token).get("data", {}),
        "summaries_365d": fetch_json(f"/users/current/summaries?start={start}&end={end}", token).get("data", []),
        "insights_languages_1y": fetch_json("/users/current/insights/languages/last_year", token).get("data", {}).get("languages", []),
    }


def is_excluded_project(name: str, extra_exclude: set[str]) -> bool:
    if name in DEFAULT_EXCLUDE_PROJECTS or name in extra_exclude:
        return True
    return any(name.startswith(pref) for pref in DEFAULT_EXCLUDE_PREFIXES)


def process_metrics(raw: dict) -> dict:
    extra_env = os.environ.get("EXCLUDE_PROJECTS", "")
    extra_exclude = {x.strip() for x in extra_env.split(",") if x.strip()}

    s365 = raw.get("summaries_365d", [])
    if not s365:
        print("ERROR: summaries_365d is empty; refusing to overwrite SVG charts.", file=sys.stderr)
        sys.exit(1)

    days = []
    lang_agg: dict[str, float] = defaultdict(float)
    editor_agg: dict[str, float] = defaultdict(float)
    proj_agg: dict[str, float] = defaultdict(float)
    cat_agg: dict[str, float] = defaultdict(float)
    weekday_tot = [0.0] * 7
    weekday_act = [0] * 7

    ai_add = ai_del = hu_add = hu_del = ai_in = ai_out = ai_sess = 0
    ai_cost = 0.0

    for d in s365:
        dstr = d["range"]["date"]
        gt = d.get("grand_total", {})
        tot = float(gt.get("total_seconds") or 0)
        days.append({"date": dstr, "total": tot})
        wd = dt.date.fromisoformat(dstr).weekday()  # Mon=0..Sun=6
        weekday_tot[wd] += tot
        if tot > 0:
            weekday_act[wd] += 1

        for c in d.get("categories", []):
            cat_agg[c["name"]] += float(c.get("total_seconds") or 0)
        for l in d.get("languages", []):
            lang_agg[l["name"]] += float(l.get("total_seconds") or 0)
        for e in d.get("editors", []):
            editor_agg[e["name"]] += float(e.get("total_seconds") or 0)
        for p in d.get("projects", []):
            pn = p["name"]
            if not is_excluded_project(pn, extra_exclude):
                proj_agg[pn] += float(p.get("total_seconds") or 0)

        ai_add += int(gt.get("ai_additions") or 0)
        ai_del += int(gt.get("ai_deletions") or 0)
        hu_add += int(gt.get("human_additions") or 0)
        hu_del += int(gt.get("human_deletions") or 0)
        ai_in += int(gt.get("ai_input_tokens") or 0)
        ai_out += int(gt.get("ai_output_tokens") or 0)
        ai_sess += int(gt.get("ai_sessions") or 0)
        ai_cost += float(gt.get("ai_model_total_cost") or 0.0)

    total_365 = sum(x["total"] for x in days)
    active_days = sum(1 for x in days if x["total"] > 0)
    best_day = max(days, key=lambda x: x["total"])
    coding_total = cat_agg["Coding"] + cat_agg["AI Coding"] + cat_agg["Writing Docs"]
    browsing_total = cat_agg["Browsing"]

    # Weekly swimlane for top 10 public/non-excluded projects across active span
    top_projs = sorted(proj_agg.items(), key=lambda kv: kv[1], reverse=True)[:10]
    proj_names = [n for n, _ in top_projs]
    # Dynamically span first active day's Monday to last day's Monday (capped at 40 weeks)
    active_dates = [dt.date.fromisoformat(x["date"]) for x in days if x["total"] > 0]
    w_first = active_dates[0] - dt.timedelta(days=active_dates[0].weekday()) if active_dates else dt.date.today()
    last_d = dt.date.fromisoformat(days[-1]["date"])
    w_last = last_d - dt.timedelta(days=last_d.weekday())
    weeks = []
    cur = w_first
    while cur <= w_last:
        weeks.append(cur.isoformat())
        cur += dt.timedelta(days=7)
    if len(weeks) > 40:
        weeks = weeks[-40:]
    widx = {w: i for i, w in enumerate(weeks)}
    swim = {n: [0.0] * len(weeks) for n in proj_names}
    for d in s365:
        dd = dt.date.fromisoformat(d["range"]["date"])
        mon = (dd - dt.timedelta(days=dd.weekday())).isoformat()
        if mon not in widx:
            continue
        wi = widx[mon]
        for p in d.get("projects", []):
            if p["name"] in swim:
                swim[p["name"]][wi] += float(p.get("total_seconds") or 0)

    # Language insights lookup
    ins_map = {
        x["name"]: {
            "manual": float(x.get("manual_coding_seconds") or 0),
            "ai": float(x.get("ai_coding_seconds") or 0),
        }
        for x in raw.get("insights_languages_1y", [])
    }
    langs = [
        {"name": n, "sec": s, "manual": ins_map.get(n, {}).get("manual", 0.0), "ai": ins_map.get(n, {}).get("ai", 0.0)}
        for n, s in sorted(lang_agg.items(), key=lambda kv: kv[1], reverse=True)
        if n != "Other" and s > 0
    ][:8]
    other_lang_sec = lang_agg.get("Other", 0.0)

    editors_no_chrome = [
        {"name": n, "sec": s}
        for n, s in sorted(editor_agg.items(), key=lambda kv: kv[1], reverse=True)
        if n != "Chrome" and s > 0
    ][:5]
    chrome_sec = editor_agg.get("Chrome", 0.0)

    all_time = raw.get("all_time", {})
    all_time_sec = float(all_time.get("total_seconds") or 0)
    all_time_start = (all_time.get("range") or {}).get("start_date", "")

    return {
        "days": days,
        "start": days[0]["date"],
        "end": days[-1]["date"],
        "total365": total_365,
        "activeDays": active_days,
        "bestDay": best_day,
        "allTimeSec": all_time_sec,
        "allTimeStart": all_time_start,
        "codingTotal": coding_total,
        "browsingTotal": browsing_total,
        "aiCodingSec": cat_agg["AI Coding"],
        "manualCodingSec": cat_agg["Coding"],
        "docsSec": cat_agg["Writing Docs"],
        "langs": langs,
        "otherLangSec": other_lang_sec,
        "editors": editors_no_chrome,
        "chromeSec": chrome_sec,
        "topProjs": top_projs,
        "swimWeeks": weeks,
        "swim": swim,
        "weekdayTot": weekday_tot,
        "weekdayAct": weekday_act,
        "ai": {
            "add": ai_add,
            "del": ai_del,
            "huAdd": hu_add,
            "huDel": hu_del,
            "inTok": ai_in,
            "outTok": ai_out,
            "sess": ai_sess,
            "cost": ai_cost,
        },
        "updated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d"),
    }


def svg_open(w: int, h: int, t: dict, title: str) -> list[str]:
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-label="{esc(title)}">',
        f'<title>{esc(title)}</title>',
        f'<rect x="0.5" y="0.5" width="{w - 1}" height="{h - 1}" rx="12" fill="{t["bg"]}" stroke="{t["border"]}" stroke-width="1"/>',
    ]


def text_el(x: float, y: float, content: str, fill: str, size: float = 12, weight: int | str = 400, anchor: str = "start") -> str:
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" fill="{fill}" font-family="{FONT}" '
        f'font-size="{size}" font-weight="{weight}" text-anchor="{anchor}">{esc(content)}</text>'
    )


def render_activity(m: dict, t: dict) -> str:
    W, H = 900, 312
    out = svg_open(W, H, t, "WakaTime 365-Day Activity Calendar and Daily Trend")
    out.append(text_el(24, 30, "WakaTime Activity · Last 365 Days", t["ink"], 16, 700))
    out.append(
        text_el(
            24,
            49,
            f"{m['start']} to {m['end']}  ·  {fmt_hrs(m['total365'])} tracked ({fmt_dur(m['codingTotal'])} Coding/AI/Docs, {fmt_hrs(m['browsingTotal'])} Browsing)",
            t["muted"],
            11.5,
            400,
        )
    )
    # Right-side compact KPI badges
    badges = [
        ("ALL-TIME", fmt_hrs(m["allTimeSec"], 0)),
        ("ACTIVE DAYS", f"{m['activeDays']} / {len(m['days'])}"),
        ("BEST DAY", fmt_hrs(m["bestDay"]["total"])),
    ]
    bx = W - 24
    for lbl, val in reversed(badges):
        bw = 104
        bx -= bw
        out.append(f'<rect x="{bx}" y="16" width="{bw}" height="38" rx="7" fill="{t["chip_bg"]}" stroke="{t["chip_border"]}"/>')
        out.append(text_el(bx + bw / 2, 30, lbl, t["muted"], 8.5, 600, "middle"))
        out.append(text_el(bx + bw / 2, 46, val, t["ink"], 13, 700, "middle"))
        bx -= 8

    # Calendar heatmap
    cell, gap = 13, 3
    step = cell + gap
    days = m["days"]
    first_d = dt.date.fromisoformat(days[0]["date"])
    first_dow = (first_d.weekday() + 1) % 7  # Sun=0..Sat=6
    gx0, gy0 = 56, 82
    for r, dname in [(1, "Mon"), (3, "Wed"), (5, "Fri")]:
        out.append(text_el(gx0 - 8, gy0 + r * step + 10, dname, t["muted"], 9.5, 500, "end"))

    def hcol(sec: float) -> str:
        if sec <= 0:
            return t["heat"][0]
        h = sec / 3600
        if h <= 2:
            return t["heat"][1]
        if h <= 4:
            return t["heat"][2]
        if h <= 7:
            return t["heat"][3]
        return t["heat"][4]

    last_ym = ""
    for i, d in enumerate(days):
        pos = first_dow + i
        col = pos // 7
        row = pos % 7
        dd = dt.date.fromisoformat(d["date"])
        ym = d["date"][:7]
        if ym != last_ym and row <= 3:
            last_ym = ym
            if not (i == 0 and dd.day > 14):
                out.append(text_el(gx0 + col * step, gy0 - 7, dd.strftime("%b"), t["muted"], 9.5, 500))
        fill = hcol(d["total"])
        stroke = t["heat_stroke"] if d["total"] <= 0 else "none"
        sw = ' stroke-width="0.8"' if d["total"] <= 0 else ""
        out.append(
            f'<rect x="{gx0 + col * step}" y="{gy0 + row * step}" width="{cell}" height="{cell}" rx="2.5" fill="{fill}" stroke="{stroke}"{sw}>'
            f'<title>{esc(d["date"])}: {esc(fmt_dur(d["total"]))}</title></rect>'
        )

    # Heatmap legend
    lx, ly = W - 24 - 165, 206
    out.append(text_el(lx - 6, ly + 9, "Less", t["muted"], 9.5, 400, "end"))
    for i, col in enumerate(t["heat"]):
        out.append(f'<rect x="{lx + i * 14}" y="{ly}" width="11" height="11" rx="2" fill="{col}" stroke="{t["heat_stroke"]}" stroke-width="0.7"/>')
    out.append(text_el(lx + 5 * 14 + 3, ly + 9, "More  (0h → >7h/day)", t["muted"], 9.5, 400))

    # Daily bar sparkline + 7d rolling average
    sx, sy, sw, sh = 56, 224, W - 80, 56
    max_h = max((d["total"] / 3600 for d in days), default=1) or 1
    y_max = max(4.0, (int(max_h // 4) + 1) * 4.0)
    out.append(f'<line x1="{sx}" y1="{sy + sh}" x2="{sx + sw}" y2="{sy + sh}" stroke="{t["baseline"]}" stroke-width="1"/>')
    out.append(f'<line x1="{sx}" y1="{sy}" x2="{sx + sw}" y2="{sy}" stroke="{t["grid"]}" stroke-width="1" stroke-dasharray="3,3"/>')
    out.append(text_el(sx - 8, sy + 4, f"{int(y_max)}h", t["muted"], 9, 400, "end"))
    out.append(text_el(sx - 8, sy + sh + 3, "0h", t["muted"], 9, 400, "end"))
    bw = sw / len(days)
    roll_pts = []
    for i, d in enumerate(days):
        h_val = d["total"] / 3600
        if h_val > 0:
            bh = max(1.5, (h_val / y_max) * sh)
            out.append(
                f'<rect x="{sx + i * bw:.1f}" y="{sy + sh - bh:.1f}" width="{max(1.2, bw - 0.4):.1f}" height="{bh:.1f}" fill="{t["coding"]}" opacity="0.48" rx="0.6"/>'
            )
        wslice = days[max(0, i - 6) : i + 1]
        ravg = sum(x["total"] / 3600 for x in wslice) / len(wslice)
        roll_pts.append(f"{sx + i * bw + bw / 2:.1f},{sy + sh - (ravg / y_max) * sh:.1f}")
    out.append(f'<polyline points="{" ".join(roll_pts)}" fill="none" stroke="{t["ai"]}" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"/>')
    out.append(text_el(24, 300, f"Peak: {m['bestDay']['date']} ({fmt_dur(m['bestDay']['total'])}) · Orange line = 7-day rolling avg", t["muted"], 9.5, 400))
    out.append(text_el(W - 24, 300, f"Updated {m['updated']}", t["muted"], 9.5, 400, "end"))
    out.append("</svg>")
    return "\n".join(out)


def render_coding(m: dict, t: dict) -> str:
    W, H = 900, 290
    out = svg_open(W, H, t, "WakaTime Languages and Editors Breakdown")
    out.append(text_el(24, 30, "Coding Languages & Editors (Excl. Browsing Noise)", t["ink"], 16, 700))
    other_h = fmt_hrs(m["otherLangSec"])
    out.append(
        text_el(
            24,
            49,
            f'Excludes "Other" ({other_h}, mostly Chrome URLs) and Chrome ({fmt_hrs(m["chromeSec"])}) so IDE & AI coding remain legible',
            t["muted"],
            11.5,
            400,
        )
    )

    # Divider
    out.append(f'<line x1="482" y1="68" x2="482" y2="254" stroke="{t["grid"]}" stroke-width="1"/>')

    # Left: Languages (Manual vs AI)
    out.append(text_el(24, 78, "LANGUAGES · MANUAL VS AI", t["muted"], 9.5, 700))
    langs = m["langs"]
    ltot = sum(x["sec"] for x in langs) or 1
    lmax = max((x["sec"] for x in langs), default=1) or 1
    lx, ly0, lw, row_h = 136, 92, 232, 20
    for i, l in enumerate(langs):
        y = ly0 + i * row_h
        name = l["name"][:16] + ("…" if len(l["name"]) > 16 else "")
        out.append(text_el(lx - 8, y + 11, name, t["ink2"], 10.5, 500, "end"))
        ms = min(l["sec"], l["manual"])
        as_ = min(l["sec"] - ms, l["ai"])
        us = max(0.0, l["sec"] - ms - as_)
        xcur = lx
        if ms + as_ > 0:
            for sec, col in [(ms, t["coding"]), (as_, t["ai"]), (us, t["other"])]:
                if sec <= 0:
                    continue
                segw = max(1.5, (sec / lmax) * lw)
                out.append(f'<rect x="{xcur:.1f}" y="{y}" width="{segw:.1f}" height="13" fill="{col}" rx="1.5"/>')
                xcur += segw
        else:
            segw = max(2.0, (l["sec"] / lmax) * lw)
            out.append(f'<rect x="{xcur:.1f}" y="{y}" width="{segw:.1f}" height="13" fill="{t["other"]}" rx="1.5"/>')
            xcur += segw
        pct = (l["sec"] / ltot) * 100
        out.append(text_el(xcur + 6, y + 11, f"{fmt_dur(l['sec'])} ({pct:.0f}%)", t["ink"], 9.5, 600))

    # Language legend
    leg_y = 272
    for ox, col, lbl in [(24, t["coding"], "Manual"), (92, t["ai"], "AI coding"), (168, t["other"], "Unclassified")]:
        out.append(f'<rect x="{ox}" y="{leg_y - 8}" width="9" height="9" rx="2" fill="{col}"/>')
        out.append(text_el(ox + 13, leg_y, lbl, t["muted"], 9.5, 400))

    # Right: Editors (excl Chrome)
    out.append(text_el(502, 78, "EDITORS & CLI AGENTS (EXCL. CHROME)", t["muted"], 9.5, 700))
    eds = m["editors"]
    etot = sum(x["sec"] for x in eds) or 1
    emax = max((x["sec"] for x in eds), default=1) or 1
    ex, ey0, ew = 638, 94, 152
    for i, e in enumerate(eds):
        y = ey0 + i * 24
        name = e["name"][:21]
        out.append(text_el(ex - 8, y + 12, name, t["ink2"], 10.5, 500, "end"))
        segw = max(2.0, (e["sec"] / emax) * ew)
        col = t["ai"] if "Claude" in e["name"] else t["coding"]
        out.append(f'<rect x="{ex}" y="{y + 1}" width="{segw:.1f}" height="14" fill="{col}" rx="2"/>')
        out.append(text_el(ex + segw + 6, y + 12, f"{fmt_dur(e['sec'])} ({e['sec'] / etot * 100:.0f}%)", t["ink"], 9.5, 600))

    # Compact summary pill bottom right
    out.append(f'<rect x="502" y="232" width="374" height="34" rx="7" fill="{t["panel"]}" stroke="{t["border"]}"/>')
    out.append(
        text_el(
            516,
            253,
            f"Coding: {fmt_dur(m['manualCodingSec'])}  ·  AI Coding: {fmt_dur(m['aiCodingSec'])}  ·  Docs: {fmt_dur(m['docsSec'])}",
            t["ink2"],
            10.5,
            600,
        )
    )
    out.append("</svg>")
    return "\n".join(out)


def render_projects(m: dict, t: dict) -> str:
    W = 900
    rows = m["topProjs"]
    weeks = m["swimWeeks"]
    H = 96 + len(rows) * 21 + 26
    out = svg_open(W, H, t, "WakaTime Top Projects Weekly Sprint Swimlanes")
    out.append(text_el(24, 30, "Project Sprint Swimlanes (Weekly Totals)", t["ink"], 16, 700))
    out.append(
        text_el(
            24,
            49,
            f"Top {len(rows)} projects across {len(weeks)} weeks (excludes Unknown Project & meeting codes)",
            t["muted"],
            11.5,
            400,
        )
    )

    gx0, gy0 = 178, 82
    right_pad = 68
    avail_w = W - gx0 - right_pad
    gap = 2
    cw = max(8, (avail_w - gap * (len(weeks) - 1)) / max(1, len(weeks)))

    # Legend top-right
    lx = W - 24 - 196
    for i, (col, lbl) in enumerate(zip(t["heat"], ["0h", "≤2", "≤6", "≤12", ">12h"])):
        out.append(f'<rect x="{lx + i * 38}" y="22" width="10" height="10" rx="2" fill="{col}" stroke="{t["heat_stroke"]}" stroke-width="0.7"/>')
        out.append(text_el(lx + i * 38 + 13, 31, lbl, t["muted"], 8.5, 400))

    last_ym = ""
    for wi, wk in enumerate(weeks):
        ym = wk[:7]
        if ym != last_ym:
            last_ym = ym
            dd = dt.date.fromisoformat(wk)
            out.append(text_el(gx0 + wi * (cw + gap), gy0 - 8, dd.strftime("%b"), t["muted"], 9.5, 500))

    def pcol(sec: float) -> str:
        if sec <= 0:
            return t["heat"][0]
        h = sec / 3600
        if h <= 2:
            return t["heat"][1]
        if h <= 6:
            return t["heat"][2]
        if h <= 12:
            return t["heat"][3]
        return t["heat"][4]

    for ri, (name, total) in enumerate(rows):
        y = gy0 + ri * 21
        disp = name[:24] + ("…" if len(name) > 24 else "")
        out.append(text_el(gx0 - 10, y + 12.5, disp, t["ink2"], 10.5, 500, "end"))
        for wi, sec in enumerate(m["swim"][name]):
            fill = pcol(sec)
            stroke = t["heat_stroke"] if sec <= 0 else "none"
            sw = ' stroke-width="0.6"' if sec <= 0 else ""
            out.append(
                f'<rect x="{gx0 + wi * (cw + gap):.1f}" y="{y}" width="{cw:.1f}" height="16" rx="2.5" fill="{fill}" stroke="{stroke}"{sw}>'
                f'<title>{esc(name)} · {esc(weeks[wi])}: {esc(fmt_dur(sec))}</title></rect>'
            )
        out.append(text_el(gx0 + len(weeks) * (cw + gap) + 8, y + 12.5, fmt_hrs(total), t["ink"], 10, 600))

    out.append(text_el(24, H - 12, "Includes browsing & coding time tagged to each project by WakaTime", t["muted"], 9.5, 400))
    out.append(text_el(W - 24, H - 12, f"Updated {m['updated']}", t["muted"], 9.5, 400, "end"))
    out.append("</svg>")
    return "\n".join(out)


def render_ai_and_weekday(m: dict, t: dict) -> str:
    W, H = 900, 248
    out = svg_open(W, H, t, "WakaTime Weekday Rhythm and AI vs Human Line Changes")
    out.append(text_el(24, 30, "Weekday Intensity & AI Assistance", t["ink"], 16, 700))
    out.append(text_el(24, 49, "Active-day average avoids diluting sprint days with 0-hour weeks; AI metrics reflect reported 2026 telemetry", t["muted"], 11.5, 400))
    out.append(f'<line x1="478" y1="68" x2="478" y2="226" stroke="{t["grid"]}" stroke-width="1"/>')

    # Left: Weekday active-day average
    out.append(text_el(24, 78, "WEEKDAY ACTIVE-DAY AVERAGE (HOURS)", t["muted"], 9.5, 700))
    wnames = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    avgs = [(m["weekdayTot"][i] / m["weekdayAct"][i] / 3600) if m["weekdayAct"][i] else 0.0 for i in range(7)]
    max_a = max(avgs, default=1) or 1
    y_max = max(2.0, (int(max_a) + 1) * 1.0)
    wx, wy, ww, wh = 48, 96, 402, 108
    for v in (0, y_max / 2, y_max):
        yy = wy + wh - (v / y_max) * wh
        cls = t["baseline"] if v == 0 else t["grid"]
        out.append(f'<line x1="{wx}" y1="{yy:.1f}" x2="{wx + ww}" y2="{yy:.1f}" stroke="{cls}" stroke-width="1"/>')
        out.append(text_el(wx - 7, yy + 3.5, f"{v:.0f}h", t["muted"], 9, 400, "end"))
    slot = ww / 7
    bw = 30
    peak_i = avgs.index(max(avgs))
    for i, avg in enumerate(avgs):
        cx = wx + i * slot + slot / 2
        bh = max(2.0, (avg / y_max) * wh) if avg > 0 else 0
        col = t["ai"] if i == peak_i else t["coding"]
        out.append(f'<rect x="{cx - bw / 2:.1f}" y="{wy + wh - bh:.1f}" width="{bw}" height="{bh:.1f}" rx="3" fill="{col}"/>')
        out.append(text_el(cx, wy + wh - bh - 5, f"{avg:.1f}h", t["ink"], 9.5, 600, "middle"))
        out.append(text_el(cx, wy + wh + 15, wnames[i], t["ink2"], 10, 500, "middle"))
        out.append(text_el(cx, wy + wh + 27, f"n={m['weekdayAct'][i]}", t["muted"], 8.5, 400, "middle"))

    # Right: AI vs Human Line Changes
    out.append(text_el(502, 78, "AI VS HUMAN CODE CHANGES (365 DAYS)", t["muted"], 9.5, 700))
    ai = m["ai"]
    items = [
        ("AI additions", ai["add"], t["ai"]),
        ("AI deletions", ai["del"], t["ai_del"]),
        ("Human additions", ai["huAdd"], t["coding"]),
        ("Human deletions", ai["huDel"], t["other"]),
    ]
    amax = max((v for _, v, _ in items), default=1) or 1
    ax, ay0, aw = 612, 96, 200
    for i, (lbl, val, col) in enumerate(items):
        y = ay0 + i * 24
        out.append(text_el(ax - 10, y + 12, lbl, t["ink2"], 10.5, 500, "end"))
        segw = max(2.0, (val / amax) * aw) if val > 0 else 2.0
        out.append(f'<rect x="{ax}" y="{y + 1}" width="{segw:.1f}" height="14" rx="2.5" fill="{col}"/>')
        out.append(text_el(ax + segw + 7, y + 12, f"{val:,}", t["ink"], 10, 600))

    # Token stats box
    out.append(f'<rect x="502" y="198" width="374" height="34" rx="7" fill="{t["panel"]}" stroke="{t["border"]}"/>')
    out.append(
        text_el(
            516,
            219,
            f"{ai['sess']} sessions  ·  {ai['inTok'] / 1e6:.2f}M in / {ai['outTok'] / 1000:.1f}K out tokens  ·  ~${ai['cost']:.2f} est.",
            t["ink2"],
            10.5,
            600,
        )
    )
    out.append("</svg>")
    return "\n".join(out)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--from-dir", type=Path, default=None, help="Read cached JSON snapshots instead of calling WakaTime API.")
    args = parser.parse_args()

    raw = load_data(args.from_dir)
    metrics = process_metrics(raw)
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)

    renderers = {
        "wakatime-activity": render_activity,
        "wakatime-coding": render_coding,
        "wakatime-projects": render_projects,
        "wakatime-ai-weekday": render_ai_and_weekday,
    }
    for name, fn in renderers.items():
        for theme_name, palette in THEMES.items():
            svg = fn(metrics, palette)
            out_path = ASSETS_DIR / f"{name}-{theme_name}.svg"
            out_path.write_text(svg, encoding="utf-8")
            print(f"Wrote {out_path.relative_to(ROOT)} ({len(svg):,} bytes)")


if __name__ == "__main__":
    main()
