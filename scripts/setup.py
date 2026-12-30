#!/usr/bin/env python3
"""Turns the setup quiz into your personal settings. Claude runs this from /setup; you can too.

    python3 scripts/setup.py status               # is this folder set up yet?
    python3 scripts/setup.py themes               # every theme, one line each
    python3 scripts/setup.py theme space          # the facts on one theme (add --live for current numbers)
    python3 scripts/setup.py styles               # the ready-made portfolio mixes
    python3 scripts/setup.py apply answers.json   # write the settings (--force to redo; old files are backed up)
    python3 scripts/setup.py scout                # which theme is the scout on today?
    python3 scripts/setup.py scout --set mon=space fri=off
    python3 scripts/setup.py add-theme theme.json # add your own theme

Everything personal goes into trader/ and themes/custom.json, which git ignores.
See examples/answers.example.json for every answer. Education and tooling, not financial advice.
"""
import argparse
import datetime as dt
import json
import os
import re
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
P = lambda *a: os.path.join(ROOT, *a)
DAYS = ["mon", "tue", "wed", "thu", "fri"]
FILES = ["profile", "framework", "config", "watchlist", "portfolio", "recommendations"]
CORE = {"us500": ("VOO", "S&P 500: the 500 largest US companies"), "us-total": ("VTI", "the whole US market"),
        "world": ("VT", "the whole world, US included")}
INDEX_FUNDS = ["VOO", "IVV", "SPY", "SPLG", "VTI", "ITOT", "SCHB", "SCHX", "VT", "VXUS"]
STYLES = {  # target % of the account, then the most one stock / one theme may be
    "careful": dict(core=[60, 70], large=[10, 20], small=[0, 10], cash=[10, 15], stock=5, small_stock=3, theme=10,
                    text="Mostly index funds. A few large companies."),
    "balanced": dict(core=[50, 60], large=[20, 25], small=[5, 15], cash=[5, 10], stock=7, small_stock=4, theme=12,
                     text="Half or more in index funds, the rest in picks."),
    "growth": dict(core=[40, 50], large=[20, 30], small=[15, 25], cash=[5, 10], stock=8, small_stock=5, theme=15,
                   text="More in picks. Expect bigger drops."),
    "aggressive": dict(core=[30, 40], large=[20, 30], small=[25, 35], cash=[5, 10], stock=10, small_stock=6, theme=15,
                       text="Most of it in picks, many of them small. Halving is possible."),
}


class SetupError(Exception):
    pass


def load(path, default=None):
    try:
        with open(P(path)) as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def dump(path, obj):
    os.makedirs(os.path.dirname(P(path)), exist_ok=True)
    with open(P(path) + ".tmp", "w") as f:
        json.dump(obj, f, indent=1, ensure_ascii=False)
        f.write("\n")
    os.replace(P(path) + ".tmp", P(path))


def themes():
    """Built-in themes plus the user's own. A custom theme with the same id wins."""
    out = {t["id"]: t for t in load("themes/catalog.json", {"themes": []})["themes"]}
    out.update({t["id"]: t for t in (load("themes/custom.json") or {"themes": []})["themes"]})
    return out


def check_theme(t):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", str(t.get("id", ""))):
        raise SetupError("a theme needs an id in lowercase letters, numbers and dashes")
    if not t.get("name") or not t.get("what"):
        raise SetupError(f"theme '{t['id']}' needs a name and a 'what' line")
    for x in t.get("examples", []):
        if not x.get("ticker") or x.get("bucket") not in ("large", "small"):
            raise SetupError(f"theme '{t['id']}': every example needs a ticker and a bucket (large or small)")
    return dict(dict(moves=[], risks=[], etfs=[], examples=[], scout_questions=[]), **t)


def add_theme(t):
    t = check_theme(t)
    mine = load("themes/custom.json") or {"themes": []}
    mine["themes"] = [x for x in mine["themes"] if x["id"] != t["id"]] + [t]
    dump("themes/custom.json", mine)
    return t


# ------------------------------------------------------------------ the quiz answers -> settings
def pick(a, name, options, default=None):
    v = a.get(name, default)
    if v not in options:
        raise SetupError(f"'{name}' must be one of: {', '.join(options)} (got {v!r})")
    return v


def number(a, name, lo, hi, default):
    v = a.get(name, default)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
        raise SetupError(f"'{name}' must be a number from {lo} to {hi} (got {v!r})")
    return v


def build(a, today=None, catalog=None):
    """Answers -> ({file: contents}, warnings). Writes nothing."""
    today = today or dt.date.today().isoformat()
    cat = dict(themes() if catalog is None else catalog)
    for t in a.get("custom_themes", []):
        cat[t.get("id")] = check_theme(t)
    warn = []
    style = pick(a, "style", STYLES)
    horizon = pick(a, "horizon", ("under_3y", "3_to_10y", "over_10y"))
    experience = pick(a, "experience", ("new", "some", "experienced"), "new")
    size = number(a, "account_size", 0, 1e9, 0)
    s = dict(STYLES[style], **(a.get("custom_mix") or {}))

    mix = {k: s[k] for k in ("core", "large", "small", "cash")}
    for k, r in mix.items():
        if not (isinstance(r, list) and len(r) == 2 and 0 <= r[0] <= r[1] <= 100):
            raise SetupError(f"the {k} range must be [low, high] between 0 and 100 (got {r!r})")
    lo, hi = sum(r[0] for r in mix.values()), sum(r[1] for r in mix.values())
    if not lo <= 100 <= hi:
        raise SetupError(f"the mix can't add up to 100%: the lows sum to {lo}% and the highs to {hi}%")

    chosen = list(dict.fromkeys(a.get("themes", [])))
    unknown = [t for t in chosen if t not in cat]
    if unknown:
        raise SetupError(f"unknown theme: {', '.join(unknown)}. Known: {', '.join(sorted(cat))}")
    if horizon == "under_3y" and style != "careful":
        warn.append(f"You may need this money within 3 years, but '{style}' can be down for longer than that. "
                    "Money needed soon usually belongs in savings, not stocks.")
    if a.get("emergency_fund") is False:
        warn.append("You said there's no emergency savings yet. A few months of expenses in cash usually comes first, "
                    "so a bad month doesn't force you to sell at a loss.")
    if experience == "new" and a.get("allow_options"):
        warn.append("Options can lose all their value fast. Consider leaving them off until you've traded shares for a while.")

    core = str(a.get("core_ticker") or CORE[pick(a, "core", CORE, "us500")][0]).upper()
    wl = {core: dict(bucket="core", group="Core index"), "SPY": dict(bucket="core", group="Core index")}
    for tid in chosen:
        for x in cat[tid].get("examples", []):
            wl.setdefault(x["ticker"].upper(), dict(bucket=x["bucket"], group=cat[tid]["name"], theme=tid))
    for x in a.get("extra_tickers", []):
        x = {"ticker": x} if isinstance(x, str) else x
        e = dict(bucket=x.get("bucket", "large"), group=x.get("group", "My picks"))
        if e["bucket"] not in mix or e["bucket"] == "cash":
            raise SetupError(f"{x['ticker']}: bucket must be core, large or small")
        if x.get("theme"):
            if x["theme"] not in cat:
                raise SetupError(f"{x['ticker']}: unknown theme {x['theme']}")
            e.update(theme=x["theme"], group=x.get("group", cat[x["theme"]]["name"]))
        wl[x["ticker"].upper()] = e

    pos = []
    for i, x in enumerate(a.get("positions", []), 1):
        t, sh, cost = str(x["ticker"]).upper(), float(x["shares"]), float(x["total_cost"])
        if sh <= 0 or cost < 0:
            raise SetupError(f"{t}: shares must be above 0 and total_cost can't be negative")
        lot = dict(id=f"{t}-{i}", date=x.get("bought", today), shares=sh, cost=cost)
        same = next((p for p in pos if p["ticker"] == t), None)
        if same:
            same["shares"] += sh
            same["lots"].append(lot)
        else:
            pos.append(dict(ticker=t, shares=sh, lots=[lot]))
        if t not in wl:
            wl[t] = dict(bucket=x.get("bucket", "large"), group="My picks")
            warn.append(f"{t} isn't in a theme you chose. It was filed as a '{wl[t]['bucket']}' pick; change it in trader/watchlist.json.")

    slot = a.get("conviction_slot") or {}
    if slot and not (slot.get("ticker") and isinstance(slot.get("max"), (int, float))):
        raise SetupError("conviction_slot needs a ticker and a max percent")
    names = {t: cat[t]["name"] for t in chosen}
    labels = dict(core="Core index", large="Large companies", small="Small companies", cash="Cash")
    limits = dict(core=(max(0, mix["core"][0] - 5), min(100, mix["core"][1] + 5)), large=(0, min(100, mix["large"][1] + 5)),
                  small=(0, mix["small"][1]), cash=(mix["cash"][0], None))
    framework = dict(
        agreed=today, style=style,
        buckets={k: dict(label=labels[k], target=mix[k], min=limits[k][0], max=limits[k][1]) for k in labels},
        per_stock_max=dict(core=limits["core"][1], large=s["stock"], small=s["small_stock"]),
        conviction_slot=slot, theme_max=s["theme"], theme_buckets=["large", "small"],
        cap_margin_pts=number(a, "cap_margin_pts", 0, 10, 1), themes=names,
        quality_bar=a.get("quality_bar") or "real revenue plus at least 1 year of cash runway",
        rebalance=a.get("rebalance") or "quarterly, 5-point band", wash_sale=[])
    config = dict(
        budget=size, cash_buffer_pct=mix["cash"][0], max_position_pct=max(s["stock"], slot.get("max", 0)),
        max_index_position_pct=limits["core"][1], cap_margin_pct=framework["cap_margin_pts"],
        index_funds=list(dict.fromkeys([core] + INDEX_FUNDS)),
        max_order_usd=round(size * limits["core"][1] / 100) if size else 500, min_order_usd=5, max_orders_per_day=10,
        fractional=bool(a.get("fractional", True)), broker=a.get("broker") or "none", paper=bool(a.get("paper", True)),
        blocked=[t.upper() for t in a.get("blocked", [])], allow_options=bool(a.get("allow_options", False)),
        allow_margin=False, allow_short=False, sec_user_agent=a.get("sec_contact") or "")
    profile = dict(created=today, goal=a.get("goal") or "", horizon=horizon, experience=experience, style=style,
                   themes=chosen, scout=scout_plan(a.get("scout"), chosen, cat),
                   check_time=a.get("check_time") or "after the close", explain=experience == "new")
    if not config["sec_user_agent"]:
        warn.append("No SEC contact given, so company filings will be skipped. Add sec_user_agent to trader/config.json to turn them on.")
    cash = number(a, "cash", 0, 1e9, 0 if pos else size)
    return dict(profile=profile, framework=framework, config=config,
                watchlist=dict(note="Tickers the daily check scans. They came from your themes; add or remove any.", tickers=wl),
                portfolio=dict(source=f"Setup quiz {today}", cash=cash, positions=pos, options=[]),
                recommendations=dict(note="Claude's current calls. scripts/daily.py checks each one.", updated=today,
                                     recommendations=[])), warn


# ------------------------------------------------------------------ the theme scout's week
def scout_plan(want, chosen, cat):
    """None or 'rotate' = one chosen theme a day. 'off' = never. A dict sets days by hand."""
    if want == "off" or not (chosen or isinstance(want, dict)):
        return {d: "off" for d in DAYS}
    plan = {d: (chosen[i % len(chosen)] if chosen else "off") for i, d in enumerate(DAYS)}
    if isinstance(want, dict):
        for d, v in want.items():
            if d not in DAYS:
                raise SetupError(f"scout day must be one of {', '.join(DAYS)} (got {d!r})")
            if v != "off" and v not in cat:
                raise SetupError(f"scout: unknown theme {v!r}. Known: {', '.join(sorted(cat))}")
            plan[d] = v
    elif want not in (None, "rotate"):
        raise SetupError("scout must be 'rotate', 'off' or a day-to-theme list")
    return plan


def apply(a, force=False):
    files, warn = build(a)
    have = [f for f in FILES if os.path.exists(P("trader", f + ".json"))]
    if have and not force:
        raise SetupError(f"already set up ({', '.join(have)} exist). Use --force to redo it; the old files are backed up first.")
    if have:
        folder = P("trader/state", "before-setup-" + dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
        os.makedirs(folder)
        for f in have:
            shutil.copy2(P("trader", f + ".json"), folder)
        warn.append(f"Your old settings are in {os.path.relpath(folder, ROOT)}.")
        # redoing the quiz must not wipe the account or the calls unless new holdings were given
        if "portfolio" in have and not a.get("positions") and "cash" not in a:
            files.pop("portfolio")
        if "recommendations" in have:
            files.pop("recommendations")
        old = load("trader/framework.json", {})
        files["framework"]["wash_sale"] = old.get("wash_sale", [])
    for t in a.get("custom_themes", []):
        add_theme(t)
    for f, obj in files.items():
        dump(f"trader/{f}.json", obj)
    return files, warn


# ------------------------------------------------------------------ printing
def show_theme(t, live=False):
    L = [f"{t['name']} ({t['id']})", f"  {t['what']}", "  What moves it:"] + [f"    - {x}" for x in t["moves"]]
    L += ["  What can go wrong:"] + [f"    - {x}" for x in t["risks"]]
    if t["etfs"]:
        L.append(f"  Funds that hold the whole group: {', '.join(t['etfs'])}")
    if t["examples"]:
        L.append("  Well-known names to study (not recommendations): " + ", ".join(f"{x['ticker']} ({x.get('what', '')})" for x in t["examples"]))
    if t.get("history"):
        L.append(f"  How bumpy: {t['history']}")
    if live and t["etfs"]:
        import scan  # noqa: PLC0415
        px, errs, _ = scan.scan(t["etfs"])
        for m in px.values():
            L.append(f"  Now: {m['t']} ${m['price']:,.2f}, {m['y1']:+.0f}% over 12 months, {m['offhi']:.0f}% from its 52-week high")
        L += [f"  {k}: no data ({v})" for k, v in errs.items()]
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("themes")
    sub.add_parser("styles")
    x = sub.add_parser("theme")
    x.add_argument("id")
    x.add_argument("--live", action="store_true")
    x = sub.add_parser("apply")
    x.add_argument("answers")
    x.add_argument("--force", action="store_true")
    x = sub.add_parser("add-theme")
    x.add_argument("file")
    x = sub.add_parser("scout")
    x.add_argument("--day", choices=DAYS + ["sat", "sun"])
    x.add_argument("--set", nargs="+", metavar="DAY=THEME")
    a = ap.parse_args(argv)
    try:
        cat = themes()
        if a.cmd == "status":
            p = load("trader/profile.json")
            print(f"Set up {p['created']}: {p['style']}, themes: {', '.join(p['themes']) or 'none'}" if p else "Not set up yet. Run /setup in Claude.")
            return 0 if p else 1
        if a.cmd == "themes":
            for t in cat.values():
                print(f"{t['id']:<14}{t['name']}: {t['what']}")
        elif a.cmd == "styles":
            for k, s in STYLES.items():
                print(f"{k:<11}{s['text']} Index {s['core'][0]}-{s['core'][1]}%, large {s['large'][0]}-{s['large'][1]}%, small {s['small'][0]}-{s['small'][1]}%, "
                      f"cash {s['cash'][0]}-{s['cash'][1]}%. One stock at most {s['stock']}%.")
        elif a.cmd == "theme":
            if a.id not in cat:
                raise SetupError(f"unknown theme {a.id!r}. Known: {', '.join(sorted(cat))}")
            print(show_theme(cat[a.id], a.live))
        elif a.cmd == "add-theme":
            with open(a.file) as f:
                t = add_theme(json.load(f))
            print(f"Added {t['name']} ({t['id']}).")
        elif a.cmd == "apply":
            with open(a.answers) as f:
                files, warn = apply(json.load(f), a.force)
            print("Wrote " + ", ".join(f"trader/{f}.json" for f in files))
            for w in warn:
                print("NOTE  " + w)
        elif a.cmd == "scout":
            p = load("trader/profile.json")
            if not p:
                raise SetupError("not set up yet. Run /setup in Claude.")
            if a.set:
                bad = [x for x in a.set if "=" not in x]
                if bad:
                    raise SetupError(f"write it as day=theme (got {bad[0]!r})")
                p["scout"] = scout_plan(dict(p["scout"], **dict(x.split("=", 1) for x in a.set)), p["themes"], cat)
                dump("trader/profile.json", p)
            print("Week: " + ", ".join(f"{d} {v}" for d, v in p["scout"].items()))
            day = a.day or dt.date.today().strftime("%a").lower()
            t = cat.get(p["scout"].get(day, "off"))
            print(f"\nToday ({day}): " + ("nothing scheduled" if not t else show_theme(t) + "\n  Questions to answer:\n"
                  + "\n".join(f"    - {q}" for q in t["scout_questions"])))
    except (SetupError, OSError, json.JSONDecodeError, KeyError) as e:
        print(f"setup: {'missing field ' + str(e) if isinstance(e, KeyError) else e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
