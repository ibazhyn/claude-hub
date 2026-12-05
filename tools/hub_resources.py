#!/usr/bin/env python3
"""Resource profile: size the hub's parallelism to the machine's RAM. Standard library only; Python 3.8+.

The hub runs dev-server stands (web, API, database), headless browsers and parallel agents. Too many at once
swaps the machine and makes the user's own apps unusable; too few wastes a big machine. This tool reads the
total RAM, picks a tier and prints the effective limits that every other tool reads:

  max_stands            stands (dev servers of a worker or QA) up at once, machine-wide   (tools/stand_slot.py)
  min_free_ram_gb       a new stand waits while free RAM is below this                    (start-hidden.ps1/.sh)
  pw_browsers           headless Playwright browsers at once, machine-wide                (tools/pw-throttle.cjs)
  pw_pages_per_browser  open browser contexts per browser                                 (tools/pw-throttle.cjs)
  max_parallel_agents   background agents the orchestrator keeps in flight                (CLAUDE.md §19)
  stand_idle_min        a stand with no connection and no file activity this long is stopped (tools/stand_reaper.py)
  stand_grace_min       a stand younger than this is never stopped                        (tools/stand_reaper.py)

Tiers by total RAM (GB): small <= 16 < medium <= 32 < large <= 64 < xlarge. Precedence, lowest first:
tier defaults -> control/hub-config.json "resources.tiers.<tier>" -> "resources.override" -> env HUB_<LIMIT>
(e.g. HUB_MAX_STANDS=3). "resources.tier" pins a tier instead of "auto".

  python tools/hub_resources.py              human-readable profile
  python tools/hub_resources.py --json       the profile as JSON
  python tools/hub_resources.py --get NAME   one limit (for scripts), e.g. --get min_free_ram_gb
  python tools/hub_resources.py --free       free RAM in GB (one number)
  python tools/hub_resources.py --write      also store the profile in tmp/_hub/resources.json (read by
                                             pw-throttle.cjs and start-hidden.*; setup and SessionStart run it)
  python tools/hub_resources.py --selftest
"""
import argparse
import ctypes
import json
import os
import re
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HUB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GB = 1024 ** 3

TIERS = {
    #          stands free  browsers pages agents idle grace
    "small":  {"max_stands": 1, "min_free_ram_gb": 3, "pw_browsers": 1, "pw_pages_per_browser": 1,
               "max_parallel_agents": 2, "stand_idle_min": 5, "stand_grace_min": 10},
    "medium": {"max_stands": 2, "min_free_ram_gb": 6, "pw_browsers": 1, "pw_pages_per_browser": 2,
               "max_parallel_agents": 4, "stand_idle_min": 5, "stand_grace_min": 10},
    "large":  {"max_stands": 4, "min_free_ram_gb": 12, "pw_browsers": 2, "pw_pages_per_browser": 2,
               "max_parallel_agents": 8, "stand_idle_min": 5, "stand_grace_min": 10},
    "xlarge": {"max_stands": 6, "min_free_ram_gb": 20, "pw_browsers": 3, "pw_pages_per_browser": 3,
               "max_parallel_agents": 12, "stand_idle_min": 10, "stand_grace_min": 10},
}
TIER_ORDER = ("small", "medium", "large", "xlarge")
BOUNDS_GB = (16, 32, 64)   # upper bounds of small / medium / large (inclusive, with a 5 % allowance)
FLOAT_KEYS = ("min_free_ram_gb",)


def _run(cmd):
    try:
        kw = {"creationflags": 0x08000000} if os.name == "nt" else {}   # CREATE_NO_WINDOW, never DETACHED_PROCESS
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10, **kw).stdout
    except Exception:
        return ""


def memory():
    """-> (total_bytes, free_bytes); (0, 0) when unknown. 'free' = available to new processes."""
    try:
        import psutil  # optional
        vm = psutil.virtual_memory()
        return int(vm.total), int(vm.available)
    except Exception:
        pass
    if os.name == "nt":
        try:
            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MS()
            m.dwLength = ctypes.sizeof(MS)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
                return int(m.ullTotalPhys), int(m.ullAvailPhys)
        except Exception:
            pass
        return 0, 0
    if os.path.exists("/proc/meminfo"):
        vals = {}
        try:
            with open("/proc/meminfo") as fh:
                for line in fh:
                    k, _, v = line.partition(":")
                    vals[k.strip()] = int(v.split()[0]) * 1024
            free = vals.get("MemAvailable") or (vals.get("MemFree", 0) + vals.get("Cached", 0))
            return vals.get("MemTotal", 0), free
        except Exception:
            return 0, 0
    if sys.platform == "darwin":
        total = int((_run(["sysctl", "-n", "hw.memsize"]) or "0").strip() or 0)
        vm = _run(["vm_stat"])
        page = re.search(r"page size of (\d+) bytes", vm)
        size = int(page.group(1)) if page else 4096
        pages = 0
        for key in ("Pages free", "Pages inactive", "Pages speculative", "Pages purgeable"):
            m = re.search(re.escape(key) + r":\s+(\d+)", vm)
            if m:
                pages += int(m.group(1))
        return total, pages * size
    return 0, 0


def tier_for(total_gb):
    if total_gb <= 0:
        return "medium"   # unknown machine: a cautious middle
    for name, bound in zip(TIER_ORDER, BOUNDS_GB):
        if total_gb <= bound * 1.05:
            return name
    return "xlarge"


def load_config(path=None):
    try:
        with open(path or os.path.join(HUB, "control", "hub-config.json"), encoding="utf-8-sig") as fh:
            cfg = json.load(fh)
        sec = cfg.get("resources") if isinstance(cfg, dict) else None
        return sec if isinstance(sec, dict) else {}
    except Exception:
        return {}


def _num(key, v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if x < 0:
        return None
    return x if key in FLOAT_KEYS else int(x)


def profile(total=None, free=None, sec=None, env=None):
    """-> dict: total_gb, free_gb, tier, tier_source, limits, sources (limit -> where its value came from)."""
    if total is None or free is None:
        t, f = memory()
        total = t if total is None else total
        free = f if free is None else free
    sec = load_config() if sec is None else sec
    env = os.environ if env is None else env
    total_gb = round(total / GB, 1)
    pinned = str(sec.get("tier") or "auto").lower()
    tier, source = (pinned, "config") if pinned in TIERS else (tier_for(total_gb), "auto")
    limits = dict(TIERS[tier])
    sources = {k: "tier" for k in limits}
    custom = (sec.get("tiers") or {}).get(tier) if isinstance(sec.get("tiers"), dict) else None
    for layer, label in ((custom, "config tiers"), (sec.get("override"), "config override")):
        if isinstance(layer, dict):
            for k, v in layer.items():
                if k in limits and _num(k, v) is not None:
                    limits[k] = _num(k, v)
                    sources[k] = label
    for k in list(limits):
        v = env.get("HUB_" + k.upper())
        if v not in (None, "") and _num(k, v) is not None:
            limits[k] = _num(k, v)
            sources[k] = "env HUB_" + k.upper()
    return {"total_gb": total_gb, "free_gb": round(free / GB, 1), "tier": tier, "tier_source": source,
            "limits": limits, "sources": sources}


def write_runtime(prof, hub=None):
    d = os.path.join(hub or HUB, "tmp", "_hub")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, "resources.json")
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(prof, fh, indent=1)
    os.replace(tmp, p)
    return p


def limit(name, default=None, hub=None):
    """Effective value of one limit for other tools (never raises)."""
    try:
        return profile()["limits"].get(name, default)
    except Exception:
        return default


def launcher_allowed(name, sec=None):
    """Is `name` a program the hidden launchers may start? The allowlist and the never-list are the safety
    guard's (.claude/hooks/safety_guard.py), so the launchers and the guard cannot drift apart; fails closed
    when the guard cannot be loaded."""
    try:
        sys.path.insert(0, os.path.join(HUB, ".claude", "hooks"))
        import safety_guard as g
    except Exception:
        return False
    sec = load_config() if sec is None else sec
    allow = sec.get("launcher_allow")
    if not isinstance(allow, list):
        allow = g.LAUNCHER_ALLOW_DEFAULT
    allowed = set(g.base_cmd(str(a)) for a in allow if isinstance(a, str) and a.strip()) - g.LAUNCHER_NEVER
    name = str(name).strip()
    if not name or re.search(r"[\\/:]", name):
        return False
    return g.base_cmd(name) in allowed


def selftest():
    res = []
    res.append(("launcher: npm allowed by default", launcher_allowed("npm", {})))
    res.append(("launcher: npm.cmd allowed by default", launcher_allowed("npm.cmd", {})))
    res.append(("launcher: bash refused", not launcher_allowed("bash", {"launcher_allow": ["bash", "node"]})))
    res.append(("launcher: a path refused", not launcher_allowed("/usr/bin/node", {})))
    res.append(("launcher: configured list replaces the default",
                not launcher_allowed("npm", {"launcher_allow": ["node"]}) and
                launcher_allowed("pg_ctl", {"launcher_allow": ["pg_ctl"]})))
    res.append(("8 GB -> small", tier_for(8) == "small"))
    res.append(("15.7 GB (16 GB marketed) -> small", tier_for(15.7) == "small"))
    res.append(("31.9 GB -> medium", tier_for(31.9) == "medium"))
    res.append(("61.6 GB -> large", tier_for(61.6) == "large"))
    res.append(("128 GB -> xlarge", tier_for(128) == "xlarge"))
    res.append(("unknown RAM -> medium", tier_for(0) == "medium"))
    p = profile(64 * GB, 20 * GB, {}, {})
    res.append(("64 GB auto: 4 stands, 12 GB floor", p["tier"] == "large" and p["limits"]["max_stands"] == 4
                and p["limits"]["min_free_ram_gb"] == 12))
    p = profile(64 * GB, 20 * GB, {"tier": "small"}, {})
    res.append(("pinned tier wins over RAM", p["tier"] == "small" and p["tier_source"] == "config"))
    p = profile(64 * GB, 20 * GB, {"override": {"max_stands": 3, "bogus": 9}}, {"HUB_PW_BROWSERS": "1"})
    res.append(("override + env layer, unknown keys ignored", p["limits"]["max_stands"] == 3
                and p["limits"]["pw_browsers"] == 1 and "bogus" not in p["limits"]
                and p["sources"]["pw_browsers"] == "env HUB_PW_BROWSERS"))
    p = profile(64 * GB, 20 * GB, {"override": {"max_stands": -1, "min_free_ram_gb": "x"}}, {"HUB_MAX_STANDS": ""})
    res.append(("invalid values ignored", p["limits"]["max_stands"] == 4 and p["limits"]["min_free_ram_gb"] == 12))
    p = profile(32 * GB, 3 * GB, {"tiers": {"medium": {"max_stands": 5}}}, {})
    res.append(("custom tier table", p["limits"]["max_stands"] == 5 and p["sources"]["max_stands"] == "config tiers"))
    with tempfile.TemporaryDirectory() as tmp:
        path = write_runtime(profile(16 * GB, 4 * GB, {}, {}), tmp)
        with open(path, encoding="utf-8") as fh:
            res.append(("runtime file written", json.load(fh)["tier"] == "small"))
    t, f = memory()
    res.append(("this machine's RAM is readable", t > 0 and 0 <= f <= t))
    bad = 0
    for label, ok in res:
        bad += 0 if ok else 1
        print(("PASS  " if ok else "FAIL  ") + label)
    print("%d/%d passed" % (len(res) - bad, len(res)))
    return 1 if bad else 0


def render(p):
    lim = p["limits"]
    lines = ["RAM %.1f GB total, %.1f GB free -> tier %s (%s)" % (p["total_gb"], p["free_gb"], p["tier"],
                                                                p["tier_source"])]
    for k in TIERS["small"]:
        src = p["sources"].get(k, "tier")
        lines.append("  %-22s %-6s%s" % (k, lim[k], "" if src == "tier" else "  [" + src + "]"))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--get")
    ap.add_argument("--free", action="store_true")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--quiet", action="store_true", help="print nothing (SessionStart hook)")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--launcher-check", metavar="PROGRAM",
                    help="exit 0 when the hidden launchers may start PROGRAM (resources.launcher_allow), else 4")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if a.launcher_check is not None:
        return 0 if launcher_allowed(a.launcher_check) else 4
    if a.free:
        print("%.1f" % (memory()[1] / GB))
        return 0
    p = profile()
    if a.write:
        try:
            write_runtime(p)
        except Exception as e:
            if not a.quiet:
                print("could not write tmp/_hub/resources.json: %s" % e, file=sys.stderr)
    if a.quiet:
        return 0
    if a.get:
        if a.get not in p["limits"]:
            print("unknown limit: %s (known: %s)" % (a.get, ", ".join(p["limits"])), file=sys.stderr)
            return 2
        print(p["limits"][a.get])
        return 0
    print(json.dumps(p, indent=1) if a.json else render(p))
    return 0


if __name__ == "__main__":
    sys.exit(main())
