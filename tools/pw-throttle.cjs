/* pw-throttle - machine-wide limit for Playwright browsers started by hub agents.
 *
 * Why: one QA agent running several probe scripts in parallel, each with several pages, can start dozens of
 * headless browser processes at once, pin the CPU and make the user's own browser unusable.
 *
 * How: preloaded into every node process of hub sessions through NODE_OPTIONS (the "env" block that
 * tools/hub_hooks.py prints for .claude/settings.local.json):  NODE_OPTIONS=--require <hub>/tools/pw-throttle.cjs
 * It does nothing until a module whose name contains "playwright" and exports a `chromium` BrowserType is
 * loaded; then it wraps
 *   BrowserType.launch / launchPersistentContext -> waits for one of HUB_PW_BROWSERS machine-wide slots
 *   Browser.newContext                           -> at most HUB_PW_PAGES open contexts per browser
 * Limits: env HUB_PW_BROWSERS / HUB_PW_PAGES, else pw_browsers / pw_pages_per_browser from
 * tmp/_hub/resources.json (python tools/hub_resources.py --write), else 2 / 2.
 * Waiting is automatic (scripts run slower, nothing is refused). A wait never blocks forever: after
 * HUB_PW_WAIT_MIN minutes (default 20) it proceeds anyway and logs it, so no deadlock is possible.
 * Slots: tmp/_hub/pw-slots/slot-N.lock (pid + time); the slot of a dead pid is taken over.
 * Disable: HUB_PW_BROWSERS=0. Log (waits and overrides only): tmp/_hub/pw-throttle.log.
 * This file must never throw: any internal error leaves Playwright untouched.
 */
'use strict';
(function () {
  try {
    const fs = require('fs');
    const path = require('path');
    const Module = require('module');
    const RT = path.join(__dirname, '..', 'tmp', '_hub');
    let prof = {};
    try { prof = JSON.parse(fs.readFileSync(path.join(RT, 'resources.json'), 'utf8')).limits || {}; } catch (_) {}
    const num = (env, fromProfile, dflt) => {
      const v = parseFloat(process.env[env]);
      if (!isNaN(v)) return v;
      return typeof fromProfile === 'number' ? fromProfile : dflt;
    };
    const SLOTS = Math.floor(num('HUB_PW_BROWSERS', prof.pw_browsers, 2));
    if (!(SLOTS > 0)) return;
    const PAGES = Math.max(1, Math.floor(num('HUB_PW_PAGES', prof.pw_pages_per_browser, 2)));
    const WAIT_MS = Math.max(1, num('HUB_PW_WAIT_MIN', undefined, 20)) * 60000;
    const STALE_MS = 3 * 3600 * 1000;
    const DIR = path.join(RT, 'pw-slots');
    const LOG = path.join(RT, 'pw-throttle.log');
    const MARK = Symbol.for('hub.pwThrottle');
    const held = new Set();

    const log = (msg) => {
      try { fs.appendFileSync(LOG, new Date().toISOString().slice(0, 19) + ' pid ' + process.pid + ' ' + msg + '\n'); } catch (_) {}
    };
    const alive = (pid) => {
      try { process.kill(pid, 0); return true; } catch (e) { return !!e && e.code === 'EPERM'; }
    };
    const stamp = () => process.pid + ' ' + Date.now() + ' ' + (process.argv[1] || '').slice(-120);
    const tryTake = () => {
      try { fs.mkdirSync(DIR, { recursive: true }); } catch (_) {}
      for (let i = 1; i <= SLOTS; i++) {
        const f = path.join(DIR, 'slot-' + i + '.lock');
        try {
          const fd = fs.openSync(f, 'wx');
          fs.writeSync(fd, stamp());
          fs.closeSync(fd);
          return f;
        } catch (_) {
          try {
            const parts = fs.readFileSync(f, 'utf8').split(' ');
            const pid = +parts[0];
            const t = +parts[1];
            if (!pid || !alive(pid) || Date.now() - t > STALE_MS) {
              fs.writeFileSync(f, stamp());
              return f; // free or stale slot taken over (owner died without releasing)
            }
          } catch (_) {}
        }
      }
      return null;
    };
    const release = (f) => {
      if (!f || !held.has(f)) return;
      held.delete(f);
      // Released by overwriting with pid 0 (free) - hub tools never delete files an agent may hold.
      try { if (fs.readFileSync(f, 'utf8').split(' ')[0] === String(process.pid)) fs.writeFileSync(f, '0 0 free'); } catch (_) {}
    };
    process.on('exit', () => { for (const f of Array.from(held)) release(f); });
    const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

    async function acquire(what) {
      const t0 = Date.now();
      for (;;) {
        const f = tryTake();
        if (f) {
          held.add(f);
          const w = Date.now() - t0;
          if (w > 2000) log('waited ' + Math.round(w / 1000) + 's for ' + what + ' slot ' + path.basename(f));
          return f;
        }
        if (Date.now() - t0 > WAIT_MS) { log('wait limit reached, launching without a slot (' + what + ')'); return null; }
        await sleep(1000 + Math.random() * 1000);
      }
    }

    function wrapContexts(browser) {
      try {
        if (!browser || browser[MARK] || typeof browser.newContext !== 'function') return;
        browser[MARK] = true;
        let open = 0;
        const orig = browser.newContext.bind(browser);
        browser.newContext = async function (...args) {
          const t0 = Date.now();
          while (open >= PAGES && Date.now() - t0 < 300000) await sleep(150);
          open++;
          let ctx;
          try { ctx = await orig(...args); } catch (e) { open--; throw e; }
          let done = false;
          const dec = () => { if (!done) { done = true; open--; } };
          try { ctx.once('close', dec); } catch (_) {}
          return ctx;
        };
      } catch (_) {}
    }

    function patchBrowserType(bt) {
      try {
        const proto = Object.getPrototypeOf(bt);
        if (!proto || proto[MARK] || typeof proto.launch !== 'function') return;
        proto[MARK] = true;
        const L = proto.launch;
        proto.launch = async function (...args) {
          const slot = await acquire('launch');
          let b;
          try { b = await L.apply(this, args); } catch (e) { release(slot); throw e; }
          try { b.once('disconnected', () => release(slot)); } catch (_) {}
          wrapContexts(b);
          return b;
        };
        if (typeof proto.launchPersistentContext === 'function') {
          const P = proto.launchPersistentContext;
          proto.launchPersistentContext = async function (...args) {
            const slot = await acquire('persistent');
            let c;
            try { c = await P.apply(this, args); } catch (e) { release(slot); throw e; }
            try { c.once('close', () => release(slot)); } catch (_) {}
            return c;
          };
        }
      } catch (_) {}
    }

    const origLoad = Module._load;
    Module._load = function (request) {
      const exp = origLoad.apply(this, arguments);
      try {
        if (exp && (typeof exp === 'object' || typeof exp === 'function') && typeof request === 'string'
            && request.indexOf('playwright') !== -1) {
          const c = exp.chromium;
          if (c && typeof c.launch === 'function') patchBrowserType(c);
        }
      } catch (_) {}
      return exp;
    };
  } catch (_) { /* never break node */ }
})();
