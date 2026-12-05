#!/usr/bin/env python3
"""Cross-platform process helpers for the hub's stand tools. Standard library only; psutil used when present.

  processes()      -> [{pid, ppid, name, cmdline, cwd, started}]   (cwd '' when the OS will not tell us;
                      started = epoch seconds or None)
  connections()    -> [(pid, local_port, remote_port, state)] for TCP, or None when it cannot be read
  kill_tree(pids)  -> stop the given processes and all their descendants, children first
  spawn_hidden(argv, cwd, log)  -> start a background process with no window that outlives the caller

Fallbacks without psutil: Windows uses Get-CimInstance Win32_Process + netstat -ano + taskkill /T /F;
macOS/Linux use ps, /proc/<pid>/cwd (Linux) and lsof -iTCP. Every child runs with CREATE_NO_WINDOW on
Windows - never DETACHED_PROCESS, which makes Windows ignore CREATE_NO_WINDOW and flash a console window for
every git/powershell grandchild.
"""
import json
import os
import re
import signal
import subprocess
import sys
import time

sys.dont_write_bytecode = True
WIN = os.name == "nt"
CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000

try:
    import psutil  # optional
except Exception:
    psutil = None


def run(cmd, timeout=30):
    try:
        kw = {"creationflags": CREATE_NO_WINDOW} if WIN else {}
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, errors="replace", **kw).stdout
    except Exception:
        return ""


def _etime(s):
    """ps etime '[[dd-]hh:]mm:ss' -> seconds."""
    days = 0
    if "-" in s:
        d, s = s.split("-", 1)
        days = int(d)
    parts = [int(x) for x in s.split(":")]
    while len(parts) < 3:
        parts.insert(0, 0)
    return days * 86400 + parts[0] * 3600 + parts[1] * 60 + parts[2]


def processes():
    out = []
    if psutil is not None:
        for p in psutil.process_iter(["pid", "ppid", "name", "cmdline", "create_time"]):
            try:
                info = p.info
                try:
                    cwd = p.cwd()
                except Exception:
                    cwd = ""
                out.append({"pid": info["pid"], "ppid": info.get("ppid") or 0, "name": info.get("name") or "",
                            "cmdline": " ".join(info.get("cmdline") or []), "cwd": cwd,
                            "started": info.get("create_time")})
            except Exception:
                continue
        return out
    if WIN:
        ps = ("Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,Name,CommandLine,"
              "@{n='Started';e={if($_.CreationDate){[int64](($_.CreationDate.ToUniversalTime()-"
              "[datetime]'1970-01-01').TotalSeconds)}else{$null}}} | ConvertTo-Json -Compress")
        raw = run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], timeout=60)
        try:
            rows = json.loads(raw) if raw.strip() else []
        except Exception:
            rows = []
        if isinstance(rows, dict):
            rows = [rows]
        for r in rows:
            out.append({"pid": int(r.get("ProcessId") or 0), "ppid": int(r.get("ParentProcessId") or 0),
                        "name": r.get("Name") or "", "cmdline": r.get("CommandLine") or "", "cwd": "",
                        "started": r.get("Started")})
        return out
    now = time.time()
    for line in run(["ps", "-axo", "pid=,ppid=,etime=,command="], timeout=30).splitlines():
        m = re.match(r"\s*(\d+)\s+(\d+)\s+(\S+)\s+(.*)$", line)
        if not m:
            continue
        pid = int(m.group(1))
        cwd = ""
        if os.path.isdir("/proc/%d" % pid):
            try:
                cwd = os.readlink("/proc/%d/cwd" % pid)
            except Exception:
                cwd = ""
        try:
            started = now - _etime(m.group(3))
        except Exception:
            started = None
        cmd = m.group(4)
        out.append({"pid": pid, "ppid": int(m.group(2)), "name": os.path.basename(cmd.split(" ")[0]),
                    "cmdline": cmd, "cwd": cwd, "started": started})
    return out


def _port(addr):
    m = re.search(r":(\d+)$", addr.strip().rstrip("]"))
    return int(m.group(1)) if m else None


def connections():
    rows = []
    if psutil is not None:
        try:
            for c in psutil.net_connections(kind="tcp"):
                rows.append((c.pid or 0, c.laddr.port if c.laddr else None, c.raddr.port if c.raddr else None,
                             c.status))
            return rows
        except Exception:
            pass   # macOS needs root for psutil here; fall through to lsof
    if WIN:
        raw = run(["netstat", "-ano", "-p", "TCP"]) + run(["netstat", "-ano", "-p", "TCPv6"])
        if not raw.strip():
            return None
        for line in raw.splitlines():
            f = line.split()
            if len(f) == 5 and f[0].upper().startswith("TCP") and f[4].isdigit():
                rows.append((int(f[4]), _port(f[1]), _port(f[2]), f[3].upper()))
        return rows
    raw = run(["lsof", "-nP", "-iTCP"])
    if not raw.strip():
        return None
    for line in raw.splitlines()[1:]:
        f = line.split()
        if len(f) < 9 or not f[1].isdigit():
            continue
        name = " ".join(f[8:])
        state = re.search(r"\((\w+)\)", name)
        addr = name.split(" ")[0]
        local, _, remote = addr.partition("->")
        rows.append((int(f[1]), _port(local), _port(remote) if remote else None,
                     (state.group(1) if state else "").upper()))
    return rows


def children_map(procs):
    kids = {}
    for p in procs:
        kids.setdefault(p["ppid"], []).append(p["pid"])
    return kids


def descendants(pid, kids):
    seen, stack = [], [pid]
    while stack:
        cur = stack.pop()
        for k in kids.get(cur, []):
            if k not in seen and k != pid:
                seen.append(k)
                stack.append(k)
    return seen


def alive(pid):
    if psutil is not None:
        return psutil.pid_exists(pid)
    if WIN:
        return str(pid) in run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"])
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except Exception:
        return False


def kill_tree(pids, procs=None):
    """Stop each pid with all descendants (children first). Returns the list of pids signalled."""
    done = []
    if psutil is not None:
        for pid in pids:
            try:
                root = psutil.Process(pid)
                tree = root.children(recursive=True)[::-1] + [root]
            except Exception:
                continue
            for p in tree:
                try:
                    p.kill()
                    done.append(p.pid)
                except Exception:
                    pass
        return done
    if WIN:
        for pid in pids:
            run(["taskkill", "/T", "/F", "/PID", str(pid)])
            done.append(pid)
        return done
    kids = children_map(procs if procs is not None else processes())
    order = []
    for pid in pids:
        order += descendants(pid, kids)[::-1] + [pid]
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for pid in order:
            try:
                os.kill(pid, sig)
                if pid not in done:
                    done.append(pid)
            except Exception:
                pass
        if sig == signal.SIGTERM:
            time.sleep(3)
    return done


def spawn_hidden(argv, cwd, log_path=None):
    """Background child with no window that survives the caller. Returns the pid or None."""
    out = open(log_path, "a", encoding="utf-8") if log_path else subprocess.DEVNULL
    try:
        if WIN:
            for flags in (CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP | CREATE_BREAKAWAY_FROM_JOB,
                          CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP):
                try:
                    return subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=out,
                                            stderr=subprocess.STDOUT, creationflags=flags).pid
                except OSError:
                    continue   # the job forbids breakaway: retry without it
            return None
        return subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                start_new_session=True).pid
    except Exception:
        return None
    finally:
        if log_path:
            out.close()
