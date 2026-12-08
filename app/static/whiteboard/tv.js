/* The shop TV: read-only, live, big text, no touching needed.

   - Checks for changes every few seconds (same tiny "revision" number the
     board uses) and redraws when something moved.
   - Auto-fit: the biggest text that fits every job on one screen. Below a
     readable minimum it pages instead: ~15 s a page, "Page 2 of 5", with
     overdue jobs pinned to the top of every page. Only the job rows page;
     the Out of Service and Shop notes column stays put.
   - A tap pauses paging; another tap resumes (or it resumes after a minute). */
(function () {
  'use strict';

  var D = window.WBDates, URLS = window.TV_URLS;
  var jobsEl = document.getElementById('tv-jobs');
  var countsEl = document.getElementById('tv-counts');
  var pageEl = document.getElementById('tv-page');
  var clockEl = document.getElementById('tv-clock');
  var oosEl = document.getElementById('tv-oos');
  var oosCountEl = document.getElementById('tv-oos-count');
  var shopEl = document.getElementById('tv-shop');
  var snowPanel = document.getElementById('tv-snow-panel');
  var snowEl = document.getElementById('tv-snow');
  var offlineEl = document.getElementById('tv-offline');

  // Sizes for a 42" 1080p TV read from 15-20 ft: below ~36px the job text
  // gets hard to read from the back of the shop. Tune on the real TV from
  // the address bar: /whiteboard/tv?min=40&max=52&secs=20
  var q = new URLSearchParams(location.search);
  function num(name, def, lo, hi) {
    var v = parseInt(q.get(name), 10);
    return isNaN(v) ? def : Math.max(lo, Math.min(hi, v));
  }
  var LIVE_EVERY = 3000, PAUSE_FOR = 60000;
  var MIN_FS = num('min', 36, 12, 120);              // px: smallest job text before it pages instead
  var MAX_FS = Math.max(MIN_FS, num('max', 48, 12, 160));
  var PAGE_EVERY = num('secs', 15, 5, 120) * 1000;

  var data = null, rev = null, statusById = {}, userById = {};
  var pages = [[]], pinned = [], page = 0, pausedUntil = 0;

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function today() { return D.startOfDay(new Date()); }
  function lineKey(s) { return String(s).trim().replace(/\s+/g, ' ').toLowerCase(); }
  function lines(s) { return String(s || '').split('\n').filter(function (l) { return l.trim(); }); }

  function get(url) {
    return fetch(url, { credentials: 'same-origin', headers: { 'X-Requested-With': 'fetch' }, cache: 'no-store' })
      .then(function (r) {
        if (r.status === 401 || r.redirected) { location.reload(); throw new Error('signed out'); }
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      });
  }

  // ---------- data -------------------------------------------------------------

  function isOverdue(j) {
    var f = j.date_iso ? D.friendly(j.date_iso, today()) : null;
    return !!(f && f.overdue);
  }

  function unitKey(j) {
    if (j.unit) {
      var n = parseInt(j.unit.number, 10);
      return [0, isNaN(n) ? 1e9 : n, j.unit.number];
    }
    return j.unit_label ? [1, 0, j.unit_label.toLowerCase()] : [2, 0, ''];
  }
  function cmp(a, b) {
    for (var i = 0; i < a.length; i++) { if (a[i] < b[i]) return -1; if (a[i] > b[i]) return 1; }
    return 0;
  }

  function load() {
    return get(URLS.board).then(function (d) {
      data = d;
      rev = d.rev;
      statusById = {}; d.statuses.forEach(function (s) { statusById[s.id] = s; });
      userById = {}; d.users.forEach(function (u) { userById[u.id] = u; });
      offlineEl.hidden = true;
      draw();
    });
  }

  function tick() {
    get(URLS.rev).then(function (d) {
      offlineEl.hidden = true;
      if (d.rev !== rev) return load();
    }).catch(function () { offlineEl.hidden = false; });
  }

  // ---------- drawing --------------------------------------------------------------

  function draw() {
    drawCounts();
    drawSide();
    drawJobs();
    layout();
  }

  function drawCounts() {
    countsEl.textContent = '';
    var by = {};
    data.jobs.forEach(function (j) { by[j.status_id] = (by[j.status_id] || 0) + 1; });
    data.statuses.forEach(function (s) {
      var c = el('span', 'tv-count' + (by[s.id] ? '' : ' tv-zero'));
      c.style.setProperty('--chip', s.color);
      c.appendChild(el('b', '', String(by[s.id] || 0)));
      c.appendChild(document.createTextNode(' ' + s.name));
      countsEl.appendChild(c);
    });
    var late = data.jobs.filter(isOverdue).length;
    var lateEl = el('span', 'tv-count tv-late' + (late ? '' : ' tv-zero'));
    lateEl.appendChild(el('b', '', String(late)));
    lateEl.appendChild(document.createTextNode(' overdue'));
    countsEl.appendChild(lateEl);
    var oos = el('span', 'tv-count tv-oos-count' + (data.oos.length ? '' : ' tv-zero'));
    oos.appendChild(el('b', '', String(data.oos.length)));
    oos.appendChild(document.createTextNode(' out of service'));
    countsEl.appendChild(oos);
  }

  function drawSide() {
    oosEl.textContent = '';
    oosCountEl.textContent = data.oos.length ? '(' + data.oos.length + ')' : '';
    if (!data.oos.length) oosEl.appendChild(el('li', 'tv-muted', 'All units in service.'));
    data.oos.forEach(function (u) {
      var li = el('li', 'tv-oos-item' + (u.priority === 'Critical' ? ' tv-critical' : ''));
      var top = el('div', 'tv-oos-top');
      top.appendChild(el('b', '', u.number));
      if (u.common_name) top.appendChild(document.createTextNode(' · ' + u.common_name));
      li.appendChild(top);
      var sub = el('div', 'tv-oos-sub');
      var m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/.exec(u.since || '');
      var days = m ? D.daysBetween(new Date(Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5])), new Date()) : null;
      sub.appendChild(el('span', 'tv-down', days === null ? 'Down: date unknown' : days <= 0 ? 'Down since today' : 'Down ' + days + (days === 1 ? ' day' : ' days')));
      if (u.job_status) {
        var chip = el('span', 'tv-chip', u.job_status);
        chip.style.setProperty('--chip', u.job_status_color || '#6B7280');
        sub.appendChild(chip);
      }
      li.appendChild(sub);
      if (u.parts_eta_text) {
        var f = u.parts_eta_iso ? D.friendly(u.parts_eta_iso, today()) : null;
        li.appendChild(el('div', 'tv-eta' + (f && f.overdue ? ' tv-eta-late' : ''), D.etaLabel(u.parts_eta_iso, u.parts_eta_text, today())));
      }
      oosEl.appendChild(li);
    });

    drawSnow();

    shopEl.textContent = '';
    if (!data.shop_notes.length) shopEl.appendChild(el('div', 'tv-muted', 'No shop notes.'));
    data.shop_notes.forEach(function (n) {
      var box = el('div', 'tv-note');
      var ls = lines(n.body);
      var head = el('div', 'tv-note-head');
      head.appendChild(el('span', '', (n.created_by || '?') + ' · ' + D.stamp(n.created_at)));
      if (n.for_tag) head.appendChild(el('span', 'tv-for', 'For ' + n.for_tag));
      box.appendChild(head);
      if (ls.length === 1) box.appendChild(el('div', 'tv-note-one', ls[0]));
      else if (ls.length > 1) {
        box.appendChild(el('div', 'tv-note-title', ls[0]));
        ls.slice(1).forEach(function (l) {
          var done = (n.struck || []).indexOf(lineKey(l)) >= 0;
          box.appendChild(el('div', 'tv-item' + (done ? ' tv-struck' : ''), (done ? '✓ ' : '• ') + l));
        });
      }
      shopEl.appendChild(box);
      // A drawing: shown as big as the side column allows.
      if (n.sketch && window.WBSketch) box.appendChild(WBSketch.thumb(n.sketch, null, { maxW: 600, maxH: 340, minLine: 4 }));
    });
  }

  // Snow equipment (winter only): each unit with what's on it, lit up.
  // Short letters with a key under the group title keep it to a glance.
  function drawSnow() {
    snowPanel.hidden = !data.snow;
    snowEl.textContent = '';
    if (!data.snow) return;
    var groups = data.snow.groups || [];
    if (!groups.length) snowEl.appendChild(el('div', 'tv-muted', 'No units listed.'));
    groups.forEach(function (grp) {
      var g = el('div', 'tv-snow-group');
      var head = el('div', 'tv-snow-head');
      head.appendChild(el('span', 'tv-snow-title', grp.title));
      head.appendChild(el('span', 'tv-snow-key', grp.gear.map(function (x) { return x.label; }).join(' · ')));
      g.appendChild(head);
      var grid = el('div', 'tv-snow-grid');
      grp.units.forEach(function (u) {
        var cell = el('div', 'tv-snow-unit' + (u.gear.length ? ' tv-snow-ready' : ''));
        var num = el('span', 'tv-snow-num', u.number);
        if (u.status === 'out_of_service') num.appendChild(el('span', 'tv-snow-oos', 'OOS'));
        cell.appendChild(num);
        var gear = el('span', 'tv-snow-gear');
        grp.gear.forEach(function (x) {
          var on = u.gear.indexOf(x.key) >= 0;
          var b = el('span', 'tv-snow-g' + (on ? ' on' : ''), x.label.split(' ')[0]);
          gear.appendChild(b);
        });
        cell.appendChild(gear);
        grid.appendChild(cell);
      });
      g.appendChild(grid);
      snowEl.appendChild(g);
    });
  }

  function jobRow(j) {
    var r = el('div', 'tv-row');
    var late = isOverdue(j);
    if (late) r.classList.add('tv-row-late');
    if (j.unit && j.unit.priority === 'Critical') r.classList.add('tv-critical');
    r._unit = j.unit ? 'u' + j.unit.id : (j.unit_label ? 'l' + j.unit_label.toLowerCase() : 'n' + j.id);

    var cu = el('div', 'tv-c tv-unit');
    if (j.unit) {
      cu.appendChild(el('div', 'tv-unit-num', j.unit.number));
      if (j.unit.common_name) cu.appendChild(el('div', 'tv-unit-name', j.unit.common_name));
      if (j.unit.status === 'out_of_service') cu.appendChild(el('span', 'tv-oos-tag', 'OOS'));
    } else {
      cu.appendChild(el('div', 'tv-unit-num', j.unit_label || ''));
    }

    var cd = el('div', 'tv-c tv-desc');
    var ls = lines(j.description);
    var struck = j.struck || [];
    if (ls.length <= 1) cd.appendChild(el('div', 'tv-desc-one', ls[0] || ''));
    else {
      var SHOW = 2;   // keeps checklist jobs short: the rest is on the board
      ls.slice(0, SHOW).forEach(function (l) {
        var done = struck.indexOf(lineKey(l)) >= 0;
        cd.appendChild(el('div', 'tv-item' + (done ? ' tv-struck' : ''), (done ? '✓ ' : '○ ') + l));
      });
      var doneCount = ls.filter(function (l) { return struck.indexOf(lineKey(l)) >= 0; }).length;
      cd.appendChild(el('div', 'tv-more', (ls.length > SHOW ? '+' + (ls.length - SHOW) + ' more · ' : '') + doneCount + ' of ' + ls.length + ' done'));
    }
    if (j.latest_note) cd.appendChild(el('div', 'tv-note-line', j.latest_note.created_by + ': ' + lines(j.latest_note.body)[0]));
    if (j.sketch_count) cd.appendChild(el('div', 'tv-more', '✎ ' + (j.sketch_count === 1 ? 'sketch' : j.sketch_count + ' sketches') + ' on the job'));

    var cs = el('div', 'tv-c tv-status');
    var s = statusById[j.status_id];
    var chip = el('span', 'tv-chip', s ? s.name : '—');
    chip.style.setProperty('--chip', s ? s.color : '#6B7280');
    cs.appendChild(chip);
    if (s && s.asks_parts_eta && j.parts_eta_text) {
      var ef = j.parts_eta_iso ? D.friendly(j.parts_eta_iso, today()) : null;
      cs.appendChild(el('div', 'tv-eta' + (ef && ef.overdue ? ' tv-eta-late' : ''), D.etaLabel(j.parts_eta_iso, j.parts_eta_text, today())));
    }

    var cm = el('div', 'tv-c tv-mech', (j.mechanic_ids || []).map(function (id) {
      return userById[id] ? userById[id].initials : '';
    }).filter(Boolean).join(' '));

    var f = j.date_iso ? D.friendly(j.date_iso, today()) : null;
    var cdt = el('div', 'tv-c tv-date' + (late ? ' tv-late-text' : ''), f && !f.overdue ? f.text : (f ? null : (j.date_text || '')));
    if (f && f.overdue) {
      cdt.appendChild(el('div', '', f.date));
      cdt.appendChild(el('div', 'tv-date-ago', '(' + f.ago + ')'));
    }

    [cu, cd, cs, cm, cdt].forEach(function (c) { r.appendChild(c); });
    return r;
  }

  var rowEls = [];
  function drawJobs() {
    jobsEl.textContent = '';
    var jobs = data.jobs.slice().sort(function (a, b) {
      return (isOverdue(b) - isOverdue(a)) || cmp(unitKey(a), unitKey(b)) || a.id - b.id;
    });
    if (!jobs.length) { jobsEl.appendChild(el('div', 'tv-empty', 'Nothing on the board.')); rowEls = []; return; }
    var head = el('div', 'tv-row tv-colhead');
    ['Unit', 'Job', 'Status', 'Mech', 'Date'].forEach(function (h) { head.appendChild(el('div', 'tv-c', h)); });
    jobsEl.appendChild(head);
    rowEls = jobs.map(function (j) {
      var r = jobRow(j);
      r._late = isOverdue(j);
      jobsEl.appendChild(r);
      return r;
    });
  }

  // ---------- fit and pages -----------------------------------------------------------

  function fits() { return jobsEl.scrollHeight <= jobsEl.clientHeight + 1; }

  function layout() {
    rowEls.forEach(function (r) { r.hidden = false; });
    // Biggest text that shows everything.
    var fs = MAX_FS;
    jobsEl.style.setProperty('--tv-fs', fs + 'px');
    while (!fits() && fs > MIN_FS) {
      fs -= 1;
      jobsEl.style.setProperty('--tv-fs', fs + 'px');
    }
    if (fits() || !rowEls.length) { pages = [rowEls]; pinned = []; page = 0; showPage(); return; }

    // Still too many at the smallest readable size: pages.
    var head = jobsEl.querySelector('.tv-colhead');
    var room = jobsEl.clientHeight - (head ? head.offsetHeight : 0) - 48;   // 48: page dots / breathing room
    var late = rowEls.filter(function (r) { return r._late; });
    var rest = rowEls.filter(function (r) { return !r._late; });
    var lateH = late.reduce(function (h, r) { return h + r.offsetHeight; }, 0);
    // Pin overdue jobs to every page -- unless they'd crowd out everything else.
    if (lateH > room * 0.6) { pinned = []; rest = rowEls; }
    else { pinned = late; room -= lateH; }
    pages = [];
    var cur = [], used = 0;
    rest.forEach(function (r) {
      var h = r.offsetHeight;
      if (cur.length && used + h > room) { pages.push(cur); cur = []; used = 0; }
      cur.push(r); used += h;
    });
    if (cur.length || !pages.length) pages.push(cur);
    if (page >= pages.length) page = 0;
    showPage();
  }

  function showPage() {
    var shown = pinned.concat(pages[page] || []);
    rowEls.forEach(function (r) { r.hidden = shown.indexOf(r) < 0; });
    // Same unit as the row above: don't repeat the unit. Every other unit
    // gets a shaded background so rows are easy to follow across the screen.
    var prev = null, alt = true;
    rowEls.forEach(function (r) {
      if (r.hidden) return;
      var cont = !!prev && prev._unit === r._unit;
      if (!cont) alt = !alt;
      r.classList.toggle('tv-cont', cont);
      r.classList.toggle('tv-alt', alt);
      prev = r;
    });
    pageEl.textContent = '';
    if (pages.length > 1) {
      pageEl.appendChild(el('span', '', 'Page ' + (page + 1) + ' of ' + pages.length));
      if (Date.now() < pausedUntil) pageEl.appendChild(el('span', 'tv-paused', 'Paused · tap to resume'));
    }
  }

  setInterval(function () {
    if (pages.length < 2 || Date.now() < pausedUntil) return;
    page = (page + 1) % pages.length;
    showPage();
  }, PAGE_EVERY);

  // A tap pauses paging; another tap resumes it (or it carries on by itself
  // after a minute untouched).
  var resumeTimer = null;
  document.addEventListener('pointerdown', function (e) {
    if (e.target.closest && e.target.closest('.tv-exit')) return;
    clearTimeout(resumeTimer);
    if (Date.now() < pausedUntil) {
      pausedUntil = 0;
    } else {
      pausedUntil = Date.now() + PAUSE_FOR;
      resumeTimer = setTimeout(showPage, PAUSE_FOR + 50);
    }
    showPage();
  });

  // ---------- clock, cursor, refits -------------------------------------------------

  function drawClock() {
    var now = new Date(), h = now.getHours(), m = now.getMinutes();
    clockEl.textContent = (h % 12 || 12) + ':' + (m < 10 ? '0' : '') + m + (h < 12 ? 'am' : 'pm') +
      '  ' + D.longLabel(now, now);
  }
  drawClock();
  setInterval(drawClock, 10000);

  // Way back to the normal board (also leaves full screen). Small and dim:
  // nobody should hit it by accident on a touch TV.
  var exit = el('a', 'tv-exit', 'Exit');
  exit.href = URLS.board.replace(/api\/board$/, '');
  exit.title = 'Back to the normal board';
  exit.addEventListener('click', function () {
    if (document.fullscreenElement && document.exitFullscreen) document.exitFullscreen().catch(function () {});
  });
  clockEl.parentNode.appendChild(exit);
  // Dates ("Tomorrow", "(6 days ago)", days down) move at midnight.
  setInterval(function () { if (data) draw(); }, 5 * 60000);

  var resizeTimer = null;
  window.addEventListener('resize', function () {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(function () { if (data) layout(); }, 200);
  });

  var cursorTimer = null;
  document.addEventListener('mousemove', function () {
    document.body.classList.remove('tv-nocursor');
    clearTimeout(cursorTimer);
    cursorTimer = setTimeout(function () { document.body.classList.add('tv-nocursor'); }, 3000);
  });

  load().catch(function () {
    offlineEl.hidden = false;
    jobsEl.textContent = '';
    jobsEl.appendChild(el('div', 'tv-empty', "Can't reach EsoFleet. Retrying…"));
  });
  setInterval(function () { if (data) tick(); else load().catch(function () {}); }, LIVE_EVERY);
})();
