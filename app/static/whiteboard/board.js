/* The Whiteboard board view.

   Live saving: every edit goes into the row's `pending` patch and is sent
   ~1 s after typing stops, or at once on tap-away, on a pick, or when the
   page is hidden (phone lock / app switch). Each row's requests run one
   after another (row.chain) so they arrive in order, and a failed send is
   retried with back-off until it goes through -- nothing typed is lost
   while the page stays open.

   Like a real whiteboard there's always an empty row at the top to start
   writing in. It isn't created on the server until it has something in
   it, and once it has and you move on, a fresh empty row appears above.

   Complete takes two taps ("Complete" -> "Complete?") and still offers Undo: a single
   tap proved too easy to hit by accident. */
(function () {
  'use strict';

  var D = window.WBDates, URLS = window.WB_URLS;
  var root = document.getElementById('wb');
  var rowsEl = document.getElementById('wb-rows');
  var popEl = document.getElementById('wb-pop');
  var toastEl = document.getElementById('wb-toast');
  var savingEl = document.getElementById('wb-saving');
  var filterEl = document.getElementById('wb-filter');
  var addBtn = document.getElementById('wb-add');
  var canEdit = root.dataset.canEdit === '1';
  if (!canEdit) root.classList.add('wb-readonly');
  // The job detail page reuses this script for its one job's row.
  var jobMode = root.dataset.jobId ? parseInt(root.dataset.jobId, 10) : null;
  var hooks = {};   // set by detail.js: onLoad(data, row), onDone(row)
  // Positioned against the page itself, whatever the layout around it.
  document.body.appendChild(popEl);

  var TYPE_DELAY = 1000;
  var st = { statuses: [], statusById: {}, users: [], userById: {}, me: null };
  var rows = [];          // every row on the board, done ones removed
  var keySeq = 0;
  var inFlight = 0, failing = 0;
  var popFor = null;      // {row, kind, cleanup}
  var toastTimer = null;

  // ---------- small helpers ----------------------------------------------

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function today() { return D.startOfDay(new Date()); }
  function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
  /* Wait ms, or less if the phone gets its connection back first. */
  var wakers = [];
  function sleepOrOnline(ms) {
    return new Promise(function (r) {
      var t = setTimeout(go, ms);
      function go() { clearTimeout(t); var i = wakers.indexOf(go); if (i >= 0) wakers.splice(i, 1); r(); }
      wakers.push(go);
    });
  }
  window.addEventListener('online', function () { wakers.slice().forEach(function (go) { go(); }); });
  function firstLine(s) { return String(s || '').split('\n')[0]; }
  function lineKey(s) { return String(s).trim().replace(/\s+/g, ' ').toLowerCase(); }
  function descLines(job) {
    return String(job.description || '').split('\n').filter(function (l) { return l.trim(); });
  }
  function jobUrl(id) { return URLS.jobPage.replace(/0$/, id); }

  function unitDisplay(job) {
    if (job.unit) return job.unit.number + (job.unit.common_name ? ' · ' + job.unit.common_name : '');
    return job.unit_label || '';
  }

  function isBlankPatch(p) {
    for (var k in p) {
      if (!p.hasOwnProperty(k)) continue;
      var v = p[k];
      if (k === 'status_id' || k === 'affects_unit_status') continue;   // defaults alone don't make a job
      if (Array.isArray(v) ? v.length : (v != null && String(v).trim() !== '')) return false;
    }
    return true;
  }

  function HttpError(status, body) { this.status = status; this.body = body; }

  function api(method, url, body) {
    return fetch(url, {
      method: method,
      credentials: 'same-origin',
      headers: body ? { 'Content-Type': 'application/json', 'X-Requested-With': 'fetch' } : { 'X-Requested-With': 'fetch' },
      body: body ? JSON.stringify(body) : undefined,
      keepalive: method !== 'GET'   // lets a save finish even as the phone locks
    }).then(function (resp) {
      return resp.json().catch(function () { return {}; }).then(function (data) {
        if (!resp.ok) throw new HttpError(resp.status, data);
        return data;
      });
    });
  }

  function showSaving() {
    if (failing) { savingEl.textContent = 'No connection. Your changes are kept and will be sent. Keep this page open.'; savingEl.className = 'wb-saving bad'; }
    else if (inFlight) { savingEl.textContent = 'Saving…'; savingEl.className = 'wb-saving'; }
    else { savingEl.textContent = 'Saved'; savingEl.className = 'wb-saving ok'; }
  }

  // ---------- saving -------------------------------------------------------

  function enqueue(row, op) {
    row.chain = row.chain.then(op).catch(function (err) { console.error(err); });
    return row.chain;
  }

  /* Run fn until it succeeds; network errors and 5xx retry, 4xx give up. */
  function withRetry(row, fn) {
    var wait = 2000;
    function attempt() {
      inFlight++; showSaving();
      return fn().then(function (r) {
        inFlight--;
        if (row.failed) { row.failed = false; failing--; row.el.classList.remove('wb-unsaved'); }
        showSaving();
        return r;
      }, function (err) {
        inFlight--;
        if (err instanceof HttpError && err.status < 500) {
          showSaving();
          var msg = err.status === 401 ? 'You were signed out. Reload the page to sign in again.'
                  : (err.body && err.body.error) || 'That change was refused.';
          showToast(msg);
          throw err;
        }
        if (!row.failed) { row.failed = true; failing++; row.el.classList.add('wb-unsaved'); }
        showSaving();
        return sleepOrOnline(wait).then(function () { wait = Math.min(wait * 2, 30000); return attempt(); });
      });
    }
    return attempt();
  }

  function sendPending(row) {
    var patch = row.pending;
    row.pending = {};
    if (!Object.keys(patch).length) return Promise.resolve();
    if (!row.id && isBlankPatch(patch)) {
      // Nothing real yet; keep the choices for when it gets some content.
      row.pending = Object.assign(patch, row.pending);
      return Promise.resolve();
    }
    var creating = !row.id;
    return withRetry(row, function () {
      // Re-read on every attempt so a retry also carries edits made meanwhile.
      var body = Object.assign({}, patch, row.pending);
      return creating && !row.id ? api('POST', URLS.jobs, body) : api('PATCH', URLS.jobs + '/' + row.id, body);
    }).then(function (data) {
      if (!row.id) { row.id = data.job.id; row.el.id = 'job-' + row.id; }
      applyServer(row, data.job);
    });
  }

  function flush(row) {
    clearTimeout(row.timer);
    row.timer = null;
    if (Object.keys(row.pending).length) return enqueue(row, function () { return sendPending(row); });
    return row.chain;
  }

  function change(row, fields, delay) {
    Object.assign(row.pending, fields);
    Object.assign(row.job, fields.hasOwnProperty('unit_text') ? {} : fields);
    clearTimeout(row.timer);
    if (delay) row.timer = setTimeout(function () { flush(row); }, delay);
    else flush(row);
  }

  function applyServer(row, job) {
    // Keep anything typed since this request left; the next save sends it.
    for (var k in row.pending) if (row.pending.hasOwnProperty(k) && k in job) job[k] = row.job[k];
    if (row.pending.hasOwnProperty('unit_text')) { job.unit = row.job.unit; job.unit_label = row.job.unit_label; }
    row.job = job;
    updateRow(row);
    if (hooks.onChange) hooks.onChange(row);
  }

  function flushAll() { rows.forEach(function (r) { flush(r); }); }
  document.addEventListener('visibilitychange', function () { if (document.hidden) flushAll(); });
  window.addEventListener('pagehide', flushAll);
  // Changes still waiting for a connection live only in this page: ask
  // before it's closed or reloaded.
  window.addEventListener('beforeunload', function (e) {
    if (!failing) return;
    e.preventDefault();
    e.returnValue = '';
  });

  // ---------- rows -----------------------------------------------------------

  function newRow(job, local) {
    var row = { key: ++keySeq, id: job.id || null, job: job, pending: {}, chain: Promise.resolve(),
                timer: null, failed: false, local: !!local };
    buildRow(row);
    updateRow(row);
    return row;
  }

  function buildRow(row) {
    var r = el('div', 'wb-row');
    if (row.id) r.id = 'job-' + row.id;

    var cUnit = el('div', 'wb-c wb-c-unit');
    var unitIn = el('input', 'wb-unit-in');
    unitIn.type = 'text'; unitIn.placeholder = 'Unit #'; unitIn.autocomplete = 'off';
    unitIn.setAttribute('aria-label', 'Unit');
    var unitSub = el('div', 'wb-unit-sub');
    cUnit.appendChild(unitIn); cUnit.appendChild(unitSub);

    // The description shows as text (each line a checklist item you can
    // strike off once there are two or more) and turns into a text box
    // when tapped.
    var cDesc = el('div', 'wb-c wb-c-desc');
    var descView = el('div', 'wb-desc-view');
    var desc = el('textarea', 'wb-desc');
    desc.rows = 1; desc.placeholder = "What's wrong?"; desc.setAttribute('aria-label', 'Job description');
    var foot = el('div', 'wb-foot');
    var openA = el('a', 'wb-open');
    var progress = el('span', 'wb-progress');
    var latest = el('span', 'wb-latest');
    var age = el('span', 'wb-age');   // "5 days open": from when the job was added
    foot.appendChild(age); foot.appendChild(openA); foot.appendChild(progress); foot.appendChild(latest);
    cDesc.appendChild(descView); cDesc.appendChild(desc); cDesc.appendChild(foot);

    var statusBtn = el('button', 'wb-chip wb-status-btn'); statusBtn.type = 'button';
    // Parts ETA: only shows while the status asks for it (Waiting on Parts).
    var etaBtn = el('button', 'wb-eta-btn'); etaBtn.type = 'button'; etaBtn.hidden = true;
    var mechBtn = el('button', 'wb-mech-btn'); mechBtn.type = 'button';
    var doneBtn = el('button', 'wb-done-btn', 'Complete'); doneBtn.type = 'button';
    doneBtn.title = 'Finish this job (tap twice; you can undo)';

    [[cUnit], [cDesc], [el('div', 'wb-c wb-c-status'), statusBtn, etaBtn], [el('div', 'wb-c wb-c-mech'), mechBtn],
     [el('div', 'wb-c wb-c-done'), doneBtn]].forEach(function (pair) {
      pair.slice(1).forEach(function (c) { pair[0].appendChild(c); });
      r.appendChild(pair[0]);
    });

    row.el = r;
    row.ui = { unitIn: unitIn, unitSub: unitSub, desc: desc, descView: descView, foot: foot, openA: openA,
               progress: progress, latest: latest, statusBtn: statusBtn, mechBtn: mechBtn,
               age: age, doneBtn: doneBtn, etaBtn: etaBtn };

    descView.addEventListener('click', function (e) {
      var tick = e.target.closest('.wb-tick');
      if (tick) { toggleStrike(row, tick.dataset.line); return; }
      if (e.target.closest('.wb-more')) { row.expanded = !row.expanded; drawDesc(row); return; }
      if (canEdit) editDesc(row);
    });
    desc.addEventListener('focus', function () { row.editing = true; showDescMode(row); });

    if (!canEdit) {
      unitIn.readOnly = true; desc.readOnly = true;
      [statusBtn, mechBtn, etaBtn].forEach(function (b) { b.disabled = true; });
      doneBtn.hidden = true;
    }

    // Unit: type-ahead from EsoFleet units; free text allowed ("Shop").
    unitIn.addEventListener('focus', function () { unitIn.select(); });
    unitIn.addEventListener('input', function () { unitTypeahead(row); });
    unitIn.addEventListener('keydown', function (e) { unitKeys(row, e); });
    unitIn.addEventListener('blur', function () {
      setTimeout(function () {
        if (popFor && popFor.row === row && popFor.kind === 'unit' && !row.picking) closePop();
        row.picking = false;
        var text = unitIn.value.trim();
        if (text !== unitDisplay(row.job)) {
          row.job.unit = null; row.job.unit_label = text || null;
          delete row.pending.equipment_id;
          change(row, { unit_text: text });
        }
      }, 0);
    });

    // Description: saves as you type.
    desc.addEventListener('input', function () {
      autosize(desc);
      row.job.description = desc.value;
      change(row, { description: desc.value }, TYPE_DELAY);
    });
    desc.addEventListener('blur', function () {
      row.editing = false;
      flush(row);
      drawDesc(row);
    });

    statusBtn.addEventListener('click', function () { openStatus(row); });
    mechBtn.addEventListener('click', function () { openMechanics(row); });
    etaBtn.addEventListener('click', function () { openDate(row, 'parts_eta'); });
    doneBtn.addEventListener('click', function () {
      if (row.confirming) { disarmDone(row); markDone(row); return; }
      armDone(row);
    });
    doneBtn.addEventListener('blur', function () { disarmDone(row); });

    // Tap the row's left side or any empty space on it to open the job.
    // Buttons, links, boxes and the description keep doing their own thing.
    r.addEventListener('click', function (e) { openFromRow(row, e); });

    r.addEventListener('focusout', function () {
      setTimeout(function () {
        if (r.contains(document.activeElement) || (popFor && popFor.row === row)) return;
        if (row.blank) {
          // Written in and left: it's a job now; give the board a new blank row.
          if (hasContent(row)) { settle(row); ensureBlank(); }
          return;
        }
        // An extra empty row left behind is dropped.
        if (!row.id && !hasContent(row)) removeRow(row);
      }, 300);
    });
  }

  function canOpen(row) { return !!row.id && !row.blank && !jobMode; }

  function openFromRow(row, e) {
    if (!canOpen(row) || e.defaultPrevented || e.button !== 0) return;
    var t = e.target;
    // The unit box opens the job when it can't be typed in (view-only, or a
    // later job for the same unit, where the number is hidden).
    var unitOpens = t === row.ui.unitIn && (t.readOnly || row.el.classList.contains('wb-cont'));
    if (!unitOpens && t.closest('a, button, input, textarea, select, label')) return;
    // The description is tapped to edit it; for view-only users it opens the job.
    if (canEdit && t.closest('.wb-desc-view')) return;
    // Dragging to select text isn't a tap.
    var sel = window.getSelection && window.getSelection();
    if (sel && !sel.isCollapsed && String(sel).trim()) return;
    var url = jobUrl(row.id);
    if (e.ctrlKey || e.metaKey) { window.open(url, '_blank'); return; }
    location.href = url;
  }

  /* The empty top row has been written in: from now on it's a normal job. */
  function settle(row) {
    row.blank = false;
    row.el.classList.remove('wb-blank');
    row.el.classList.toggle('wb-openable', canOpen(row));
    row.ui.unitIn.placeholder = 'Unit #';
    row.ui.desc.placeholder = "What's wrong?";
  }

  function hasContent(row) {
    return !!(row.id || !isBlankPatch(row.pending) || (row.job.description || '').trim() || unitDisplay(row.job));
  }

  function armDone(row) {
    row.confirming = true;
    row.el.classList.add('wb-confirm');
    row.ui.doneBtn.textContent = 'Complete?';
    clearTimeout(row.confirmTimer);
    row.confirmTimer = setTimeout(function () { disarmDone(row); }, 4000);
  }

  function disarmDone(row) {
    if (!row.confirming) return;
    row.confirming = false;
    clearTimeout(row.confirmTimer);
    row.el.classList.remove('wb-confirm');
    row.ui.doneBtn.textContent = 'Complete';
  }

  function editDesc(row) {
    row.editing = true;
    showDescMode(row);
    var t = row.ui.desc;
    t.focus();
    t.setSelectionRange(t.value.length, t.value.length);
    autosize(t);
  }

  /* Text box while editing (or while empty, so there's somewhere to type);
     the readable checklist view otherwise. */
  function showDescMode(row) {
    var editing = row.editing || !String(row.job.description || '').trim();
    row.ui.desc.hidden = !editing;
    row.ui.descView.hidden = editing;
    if (editing) autosize(row.ui.desc);
  }

  function toggleStrike(row, key) {
    if (!canEdit) return;
    var struck = (row.job.struck || []).slice(), i = struck.indexOf(key);
    if (i >= 0) struck.splice(i, 1); else struck.push(key);
    change(row, { struck: struck });
    drawDesc(row);
  }

  var CLAMP_LINES = 2;
  function drawDesc(row) {
    var job = row.job, view = row.ui.descView, lines = descLines(job);
    var struck = job.struck || [];
    view.textContent = '';
    if (lines.length === 1) {
      view.appendChild(el('div', 'wb-desc-one', lines[0]));
    } else if (lines.length > 1) {
      var clamp = !jobMode && !row.expanded && lines.length > CLAMP_LINES + 1;
      lines.forEach(function (line, i) {
        if (clamp && i >= CLAMP_LINES) return;
        var key = lineKey(line), done = struck.indexOf(key) >= 0;
        var item = el('div', 'wb-item' + (done ? ' wb-struck' : ''));
        var tick = el('button', 'wb-tick', done ? '✓' : '');
        tick.type = 'button';
        tick.dataset.line = key;
        tick.disabled = !canEdit;
        tick.setAttribute('aria-label', (done ? 'Un-strike: ' : 'Strike off: ') + line);
        item.appendChild(tick);
        item.appendChild(el('span', 'wb-item-text', line));
        view.appendChild(item);
      });
      if (clamp) view.appendChild(el('button', 'wb-more', '+' + (lines.length - CLAMP_LINES) + ' more'));
      else if (row.expanded && !jobMode) view.appendChild(el('button', 'wb-more', 'Show less'));
    }
    var doneCount = lines.filter(function (l) { return struck.indexOf(lineKey(l)) >= 0; }).length;
    row.ui.progress.textContent = lines.length > 1 ? doneCount + ' of ' + lines.length + ' done' : '';
    row.el.querySelectorAll('.wb-more').forEach(function (b) { b.type = 'button'; });
    showDescMode(row);
  }

  function drawFoot(row) {
    var job = row.job, ui = row.ui;
    ui.openA.hidden = !row.id || jobMode;
    row.el.classList.toggle('wb-openable', canOpen(row));
    if (row.id) ui.openA.href = jobUrl(row.id);
    ui.openA.textContent = (job.sketch_count ? '✎ ' : '') +
      (job.note_count ? job.note_count + (job.note_count === 1 ? ' note ›' : ' notes ›') : 'Details ›');
    ui.openA.title = (job.note_count ? job.note_count + ' note' + (job.note_count === 1 ? '' : 's') + ' · open job' : 'Open job: notes, checklist, who reported it') +
      (job.sketch_count ? ' · has ' + (job.sketch_count === 1 ? 'a sketch' : job.sketch_count + ' sketches') : '');
    var n = job.latest_note;
    ui.latest.textContent = n && !jobMode ? n.created_by + ' · ' + D.stamp(n.created_at) + ': ' + firstLine(n.body) : '';
    drawAge(row);
    ui.foot.hidden = row.blank || (ui.openA.hidden && !ui.progress.textContent && !ui.latest.textContent && !ui.age.textContent);
  }

  // "5 days open", from when the job was added (the job page says it in full).
  function drawAge(row) {
    var job = row.job, o = jobMode ? null : D.opened(job.created_at);
    row.ui.age.textContent = o ? o.text : '';
    row.ui.age.title = o ? 'Added ' + o.date + (job.created_by ? ' by ' + job.created_by : '') : '';
  }

  function autosize(t) { t.style.height = 'auto'; t.style.height = t.scrollHeight + 'px'; }

  function updateRow(row) {
    var job = row.job, ui = row.ui, active = document.activeElement;
    if (active !== ui.unitIn) ui.unitIn.value = unitDisplay(job);
    if (active !== ui.desc && !row.pending.hasOwnProperty('description')) {
      ui.desc.value = job.description || '';
      autosize(ui.desc);
    }
    if (active !== ui.desc) drawDesc(row);
    drawFoot(row);

    ui.unitSub.textContent = '';
    if (job.unit) {
      if (job.unit.ymm) ui.unitSub.appendChild(el('span', 'wb-ymm', job.unit.ymm));
      if (job.unit.status === 'out_of_service') ui.unitSub.appendChild(el('span', 'wb-oos', 'OOS'));
    }
    if (!job.affects_unit_status) ui.unitSub.appendChild(el('span', 'wb-info-only', 'info only'));
    var prio = job.unit ? job.unit.priority : 'Standard';
    row.el.classList.toggle('prio-critical', prio === 'Critical');
    row.el.classList.toggle('prio-high', prio === 'High');
    row.el.title = prio !== 'Standard' ? prio + ' priority unit' : '';

    var s = st.statusById[job.status_id];
    ui.statusBtn.textContent = s ? s.name : 'Status';
    ui.statusBtn.style.setProperty('--chip', s ? s.color : '#6B7280');

    var asksEta = !!(s && s.asks_parts_eta);
    ui.etaBtn.hidden = !asksEta || (!canEdit && !job.parts_eta_text);
    var eta = job.parts_eta_iso ? D.friendly(job.parts_eta_iso, today()) : null;
    var late = !!(eta && eta.overdue);
    ui.etaBtn.textContent = !job.parts_eta_text ? '+ Parts ETA'
      : D.etaLabel(job.parts_eta_iso, job.parts_eta_text, today());
    ui.etaBtn.classList.toggle('wb-empty-val', !job.parts_eta_text);
    ui.etaBtn.classList.toggle('wb-eta-late', late);
    ui.etaBtn.title = job.parts_eta_iso ? 'Parts ETA ' + job.parts_eta_iso : 'When are the parts coming?';

    var names = (job.mechanic_ids || []).map(function (id) { return st.userById[id]; }).filter(Boolean);
    ui.mechBtn.textContent = names.length ? names.map(function (u) { return u.initials; }).join(' ') : '+';
    ui.mechBtn.classList.toggle('wb-empty-val', !names.length);
    ui.mechBtn.title = names.length ? names.map(function (u) { return u.username; }).join(', ') : 'Pick mechanic';

    drawAge(row);
  }

  // ---------- grouping and drawing -------------------------------------------

  function groupKey(row) {
    var j = row.job;
    if (row.local) return 'new' + row.key;
    if (j.unit) return 'u' + j.unit.id;
    if (j.unit_label) return 'l' + j.unit_label.toLowerCase();
    return 'n' + row.key;
  }

  function unitKey(row) {
    var j = row.job;
    if (j.unit) {
      var n = parseInt(j.unit.number, 10);
      return [0, isNaN(n) ? 1e9 : n, j.unit.number];
    }
    if (j.unit_label) return [1, 0, j.unit_label.toLowerCase()];
    return [2, 0, ''];
  }

  function cmp(a, b) {
    for (var i = 0; i < a.length; i++) { if (a[i] < b[i]) return -1; if (a[i] > b[i]) return 1; }
    return 0;
  }

  // ---------- sorting ------------------------------------------------------------
  // Unit # by default (a unit's jobs stay together, like the real board).
  // Each screen remembers its own choice, so the TV can differ from a phone.

  var SORT_DIR = { unit: 1, added: -1, status: 1, mech: 1 };   // first-tap direction
  var sort = { key: 'unit', dir: 1 };
  try {
    var saved = (localStorage.getItem('wb-sort') || '').split(':');
    if (SORT_DIR.hasOwnProperty(saved[0])) sort = { key: saved[0], dir: saved[1] === '-1' ? -1 : 1 };
  } catch (e) { /* private browsing: just don't remember */ }

  /* [missing, value...]: rows with nothing to sort by always go last, in
     either direction. */
  function sortValue(row) {
    var j = row.job;
    switch (sort.key) {
      case 'added': return [0, row.id || 0];
      case 'status': {
        var s = st.statusById[j.status_id];
        return s ? [0, s.sort_order, s.id] : [1];
      }
      case 'mech': {
        var u = (j.mechanic_ids || []).map(function (id) { return st.userById[id]; }).filter(Boolean)[0];
        return u ? [0, u.initials, u.username] : [1];
      }
      default: return [0].concat(unitKey(row));
    }
  }

  function cmpRows(a, b) {
    var ka = sortValue(a), kb = sortValue(b);
    if (ka[0] !== kb[0]) return ka[0] - kb[0];
    return sort.dir * cmp(ka.slice(1), kb.slice(1)) || cmp(unitKey(a), unitKey(b)) || (a.id || 0) - (b.id || 0);
  }

  function setSort(key, dir) {
    sort = { key: key, dir: dir };
    try { localStorage.setItem('wb-sort', key + ':' + dir); } catch (e) { /* ignore */ }
    drawSortUi();
    render();
  }

  var sortBtns = root.querySelectorAll('.wb-sort-btn');
  var sortSelect = document.getElementById('wb-sort');
  function drawSortUi() {
    Array.prototype.forEach.call(sortBtns, function (b) {
      var on = b.dataset.sort === sort.key;
      b.classList.toggle('wb-sorted', on);
      b.dataset.arrow = on ? (sort.dir > 0 ? '▲' : '▼') : '';
      b.setAttribute('aria-sort', on ? (sort.dir > 0 ? 'ascending' : 'descending') : 'none');
    });
    if (sortSelect) {
      var v = sort.key + ':' + sort.dir;
      var has = Array.prototype.some.call(sortSelect.options, function (o) { return o.value === v; });
      sortSelect.value = has ? v : sort.key + ':' + SORT_DIR[sort.key];
    }
  }
  Array.prototype.forEach.call(sortBtns, function (b) {
    b.addEventListener('click', function () {
      var k = b.dataset.sort;
      setSort(k, k === sort.key ? -sort.dir : SORT_DIR[k]);
    });
  });
  if (sortSelect) sortSelect.addEventListener('change', function () {
    var p = sortSelect.value.split(':');
    setSort(p[0], parseInt(p[1], 10));
  });
  if (!jobMode) drawSortUi();

  /* Status / mechanic filters (remembered per device, like the sort). */
  var filters = { status: '', mech: '' };
  try { filters = Object.assign(filters, JSON.parse(localStorage.getItem('wb-filters') || '{}')); } catch (e) { /* ignore */ }
  var statusFilterEl = document.getElementById('wb-f-status');
  var mechFilterEl = document.getElementById('wb-f-mech');
  var clearFiltersEl = document.getElementById('wb-f-clear');

  function option(value, text) { var o = el('option', '', text); o.value = value; return o; }
  function drawFilterUi() {
    if (!statusFilterEl) return;
    statusFilterEl.textContent = '';
    statusFilterEl.appendChild(option('', 'All statuses'));
    st.statuses.forEach(function (s) { statusFilterEl.appendChild(option(String(s.id), s.name)); });
    mechFilterEl.textContent = '';
    mechFilterEl.appendChild(option('', 'All mechanics'));
    if (st.me) mechFilterEl.appendChild(option('me', 'Mine'));
    mechFilterEl.appendChild(option('none', 'Nobody assigned'));
    st.users.forEach(function (u) { mechFilterEl.appendChild(option(String(u.id), u.initials + ' – ' + u.username)); });
    // A status or person that's gone: drop that filter rather than hide everything.
    if (filters.status && !st.statusById[filters.status]) filters.status = '';
    if (filters.mech && !/^(me|none)$/.test(filters.mech) && !st.userById[filters.mech]) filters.mech = '';
    statusFilterEl.value = filters.status;
    mechFilterEl.value = filters.mech;
    statusFilterEl.classList.toggle('wb-f-on', !!filters.status);
    mechFilterEl.classList.toggle('wb-f-on', !!filters.mech);
    clearFiltersEl.hidden = !(filters.status || filters.mech);
  }
  function setFilter(key, value) {
    filters[key] = value;
    try { localStorage.setItem('wb-filters', JSON.stringify(filters)); } catch (e) { /* ignore */ }
    drawFilterUi();
    render();
  }
  if (statusFilterEl) {
    statusFilterEl.addEventListener('change', function () { setFilter('status', statusFilterEl.value); });
    mechFilterEl.addEventListener('change', function () { setFilter('mech', mechFilterEl.value); });
    clearFiltersEl.addEventListener('click', function () { filters.mech = ''; setFilter('status', ''); });
  }
  function passesFilters(row) {
    if (row.blank || row.local) return true;   // never hide what you're typing
    var j = row.job, ids = j.mechanic_ids || [];
    if (filters.status && String(j.status_id) !== filters.status) return false;
    if (filters.mech === 'none') return !ids.length;
    if (filters.mech === 'me') return ids.indexOf(st.me) >= 0;
    if (filters.mech) return ids.map(String).indexOf(filters.mech) >= 0;
    return true;
  }

  function matches(row, q) {
    if (!passesFilters(row)) return false;
    if (!q || row.blank) return true;
    var j = row.job, hay = [j.unit_label, j.description];
    if (j.unit) {
      hay.push(j.unit.number, j.unit.number.replace(/^0+/, ''), j.unit.common_name, j.unit.ymm);
      hay = hay.concat(j.unit.tags || []);
    }
    var s = st.statusById[j.status_id];
    if (s) hay.push(s.name);
    (j.mechanic_ids || []).forEach(function (id) { if (st.userById[id]) hay.push(st.userById[id].username); });
    // EsoSearch (static/js/search.js) also ignores dashes and spaces, field by field.
    if (window.EsoSearch) return EsoSearch.matches(hay.map(function (h) { return String(h || '').replace(/\|/g, ' '); }).join('|'), q);
    return hay.join('\n').toLowerCase().indexOf(q) >= 0;
  }

  /* Re-draw the order. Row elements are kept and moved, never rebuilt. */
  function render() {
    if (jobMode) {
      if (rows[0] && rows[0].el.parentNode !== rowsEl) { rowsEl.textContent = ''; rowsEl.appendChild(rows[0].el); }
      return;
    }
    var q = filterEl.value.trim().toLowerCase().replace(/^0+(?=\d)/, '');
    var filtered = q || filters.status || filters.mech;
    var locals = rows.filter(function (r) { return r.local; });
    var rest = rows.filter(function (r) { return !r.local; }).sort(cmpRows);
    var groups = [], byKey = {};
    locals.concat(rest).forEach(function (row) {
      // Grouped under one unit only when sorted by unit; otherwise each job
      // stands on its own and shows its unit.
      var k = sort.key === 'unit' ? groupKey(row) : 'r' + row.key;
      if (!byKey[k]) { byKey[k] = []; groups.push(byKey[k]); }
      byKey[k].push(row);
    });

    var frag = document.createDocumentFragment(), shown = 0;
    groups.forEach(function (g) {
      var box = el('div', 'wb-group');
      var visible = g.filter(function (r) { return matches(r, q); });
      g.forEach(function (r, i) {
        r.el.classList.toggle('wb-cont', i > 0);
        r.el.hidden = visible.indexOf(r) < 0;
        box.appendChild(r.el);
      });
      box.hidden = !visible.length;
      shown += visible.length;
      frag.appendChild(box);
    });
    rowsEl.textContent = '';
    rowsEl.appendChild(frag);
    var real = rows.filter(function (r) { return !r.blank; }).length;
    if (!real) rowsEl.appendChild(el('div', 'wb-empty', canEdit ? 'Nothing else on the board. Start typing in the row above.' : 'Nothing on the board.'));
    else if (filtered && shown <= rows.length - real) {
      rowsEl.appendChild(el('div', 'wb-empty', q ? 'Nothing matches "' + filterEl.value.trim() + '".' : 'No jobs match these filters.'));
    }
    rows.forEach(function (r) { if (!r.el.hidden) autosize(r.ui.desc); });
  }

  function removeRow(row) {
    var i = rows.indexOf(row);
    if (i >= 0) rows.splice(i, 1);
    if (row.el.parentNode) {
      var g = row.el.parentNode;
      g.removeChild(row.el);
      if (!g.children.length && g.parentNode) g.parentNode.removeChild(g);
    }
    if (!rows.some(function (r) { return !r.blank; })) render();
  }

  if (filterEl) filterEl.addEventListener('input', render);

  // ---------- add / done / undo ------------------------------------------------

  function blankJob() {
    var def = st.statuses.filter(function (s) { return s.is_default; })[0] || st.statuses[0];
    return { id: null, unit: null, unit_label: null, description: '', status_id: def ? def.id : null,
             date_text: null, date_iso: null, mechanic_ids: [], affects_unit_status: true };
  }

  /* Make sure the empty row is at the top. Inserted without re-drawing the
     rest, so it never steals focus from whoever is typing below. */
  function ensureBlank() {
    if (!canEdit || jobMode || rows.some(function (r) { return r.blank; })) return;
    var row = newRow(blankJob(), true);
    row.blank = true;
    row.el.classList.add('wb-blank');
    row.ui.unitIn.placeholder = 'New job: unit #';
    row.ui.desc.placeholder = "Start typing what's wrong…";
    rows.unshift(row);
    var box = el('div', 'wb-group');
    box.appendChild(row.el);
    rowsEl.insertBefore(box, rowsEl.firstChild);
    return row;
  }

  // "+ Job" (handy when scrolled down on a phone) just jumps to the empty row.
  if (addBtn) addBtn.addEventListener('click', function () {
    if (filterEl.value) { filterEl.value = ''; render(); }
    var row = rows.filter(function (r) { return r.blank; })[0] || ensureBlank();
    window.scrollTo({ top: 0, behavior: 'smooth' });
    row.ui.unitIn.focus();
  });

  function markDone(row) {
    closePop();
    if (!hasContent(row)) return;
    if (jobMode) {
      flush(row);
      enqueue(row, function () {
        return withRetry(row, function () { return api('POST', URLS.jobs + '/' + row.id + '/done'); })
          .then(function (data) { applyServer(row, data.job); if (hooks.onDone) hooks.onDone(row); });
      });
      return;
    }
    if (row.blank) settle(row);
    removeRow(row);
    ensureBlank();
    flush(row);
    enqueue(row, function () {
      return withRetry(row, function () { return api('POST', URLS.jobs + '/' + row.id + '/done'); });
    });
    var label = [unitDisplay(row.job), firstLine(row.job.description)].filter(Boolean).join(' – ') || 'Job';
    showToast('Completed: ' + label, 'Undo', function () {
      enqueue(row, function () {
        return withRetry(row, function () { return api('POST', URLS.jobs + '/' + row.id + '/undone'); })
          .then(function (data) { applyServer(row, data.job); });
      });
      rows.push(row);
      render();
    });
  }

  function showToast(text, actionLabel, action) {
    clearTimeout(toastTimer);
    toastEl.textContent = '';
    toastEl.appendChild(el('span', 'wb-toast-text', text));
    if (actionLabel) {
      var b = el('button', 'wb-toast-btn', actionLabel);
      b.type = 'button';
      b.addEventListener('click', function () { toastEl.hidden = true; action(); });
      toastEl.appendChild(b);
    }
    toastEl.hidden = false;
    toastTimer = setTimeout(function () { toastEl.hidden = true; }, actionLabel ? 7000 : 5000);
  }

  // ---------- pop-ups (status, mechanic, date, unit suggestions) ---------------

  function openPop(row, kind, anchor, build) {
    closePop();
    popEl.textContent = '';
    popEl.className = 'wb-pop wb-pop-' + kind;
    build(popEl);
    popEl.hidden = false;
    var r = anchor.getBoundingClientRect(), pw = popEl.offsetWidth, ph = popEl.offsetHeight;
    var left = Math.max(8, Math.min(r.left, window.innerWidth - pw - 8));
    var top = r.bottom + 4;
    if (top + ph > window.innerHeight - 8 && r.top - ph - 4 > 8) top = r.top - ph - 4;
    // Fits neither below nor above (tall date picker, short screen): keep
    // it all on screen, even if that covers the button that opened it.
    if (top + ph > window.innerHeight - 8) top = Math.max(8, window.innerHeight - ph - 8);
    popEl.style.left = left + window.scrollX + 'px';
    popEl.style.top = top + window.scrollY + 'px';
    popFor = { row: row, kind: kind };
    row.el.classList.add('wb-active');
  }

  function closePop() {
    if (!popFor) return;
    popFor.row.el.classList.remove('wb-active');
    if (popFor.onClose) popFor.onClose();
    popFor = null;
    popEl.hidden = true;
  }

  document.addEventListener('mousedown', outside, true);
  document.addEventListener('touchstart', outside, { capture: true, passive: true });
  function outside(e) {
    if (!popFor || popEl.contains(e.target)) return;
    if (popFor.kind === 'unit' && e.target === popFor.row.ui.unitIn) return;
    closePop();
  }
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') closePop(); });
  window.addEventListener('resize', closePop);
  // Clicking inside the pop shouldn't steal focus from the box being typed in.
  popEl.addEventListener('mousedown', function (e) { if (e.target.tagName !== 'INPUT') e.preventDefault(); });

  function openStatus(row) {
    openPop(row, 'status', row.ui.statusBtn, function (p) {
      st.statuses.forEach(function (s) {
        var b = el('button', 'wb-pop-item wb-chip' + (s.id === row.job.status_id ? ' wb-current' : ''), s.name);
        b.type = 'button';
        b.style.setProperty('--chip', s.color);
        b.addEventListener('click', function () {
          closePop();
          change(row, { status_id: s.id });
          updateRow(row);
          if (s.asks_parts_eta && !row.job.parts_eta_text) {
            setTimeout(function () { openDate(row, 'parts_eta'); }, 0);
          }
        });
        p.appendChild(b);
      });
    });
  }

  function openMechanics(row) {
    openPop(row, 'mech', row.ui.mechBtn, function (p) {
      var me = st.userById[st.me];
      var list = st.users.slice().sort(function (a, b) { return (b.id === st.me) - (a.id === st.me); });
      list.forEach(function (u) {
        var on = row.job.mechanic_ids.indexOf(u.id) >= 0;
        var b = el('button', 'wb-pop-item wb-mech-item' + (on ? ' wb-on' : ''));
        b.type = 'button';
        b.appendChild(el('span', 'wb-initials', u.initials));
        b.appendChild(el('span', '', u.username + (me && u.id === me.id ? ' (me)' : '')));
        b.addEventListener('click', function () {
          var ids = row.job.mechanic_ids.slice(), i = ids.indexOf(u.id);
          if (i >= 0) ids.splice(i, 1); else ids.push(u.id);
          b.classList.toggle('wb-on', i < 0);
          change(row, { mechanic_ids: ids });
          updateRow(row);
        });
        p.appendChild(b);
      });
    });
  }

  function openDate(row, field) {
    // field: 'parts_eta' (a typed text plus the date it reads as). The
    // job's own due date was retired 2026-12-08; its column is gone.
    field = field || 'parts_eta';
    var TK = field + '_text', IK = field + '_iso';
    function patchOf(text, iso) { var o = {}; o[TK] = text; o[IK] = iso; return o; }
    var anchor = row.ui.etaBtn;
    openPop(row, 'date', anchor, function (p) {
      if (field === 'parts_eta') p.appendChild(el('div', 'wb-pop-title', 'When are the parts coming?'));
      var input = el('input', 'wb-date-in');
      input.type = 'text'; input.placeholder = 'Thu, tomorrow, Dec 12…'; input.autocomplete = 'off';
      input.value = row.job[TK] || '';
      var prev = el('div', 'wb-date-preview');
      function showPreview() {
        prev.textContent = input.value.trim() ? D.preview(input.value, today())
          : (row.job[IK] ? row.job[IK] : (field === 'date' ? 'No date set' : 'No ETA yet'));
      }
      function setText(text) {
        var d = D.parse(text, today());
        change(row, patchOf(text.trim() || null, d ? D.iso(d) : null), TYPE_DELAY);
        updateRow(row);
      }
      input.addEventListener('input', function () { showPreview(); setText(input.value); });
      input.addEventListener('keydown', function (e) { if (e.key === 'Enter') { flush(row); closePop(); } });
      p.appendChild(input);
      p.appendChild(prev);

      var quick = el('div', 'wb-date-quick');
      // Pushes count from the later of today and the current date, so
      // "+3 days" on a late job doesn't leave it still late.
      var base = function () {
        var cur = row.job[IK] && D.fromIso(row.job[IK]), t = today();
        return cur && cur > t ? cur : t;
      };
      [['Today', function () { return today(); }],
       ['Tomorrow', function () { return D.addDays(today(), 1); }],
       ['+3 days', function () { return D.addDays(base(), 3); }],
       ['+1 week', function () { return D.addDays(base(), 7); }]].forEach(function (q) {
        var b = el('button', 'wb-quick', q[0]);
        b.type = 'button';
        b.addEventListener('click', function () {
          var d = q[1]();
          closePop();
          change(row, patchOf(D.longLabel(d, today()), D.iso(d)));
          updateRow(row);
        });
        quick.appendChild(b);
      });
      if (row.job[TK]) {
        var clear = el('button', 'wb-quick wb-quick-clear', 'Clear');
        clear.type = 'button';
        clear.addEventListener('click', function () {
          closePop();
          change(row, patchOf(null, null));
          updateRow(row);
        });
        quick.appendChild(clear);
      }
      p.appendChild(quick);

      var cal = el('div', 'wb-cal');
      p.appendChild(cal);
      var shown = D.fromIso(row.job[IK]) || today();
      function drawCal() {
        cal.textContent = '';
        var selected = row.job[IK], t = today();
        var head = el('div', 'wb-cal-head');
        var prevBtn = el('button', 'wb-cal-nav', '‹'), nextBtn = el('button', 'wb-cal-nav', '›');
        prevBtn.type = nextBtn.type = 'button';
        prevBtn.setAttribute('aria-label', 'Previous month');
        nextBtn.setAttribute('aria-label', 'Next month');
        prevBtn.addEventListener('click', function () { shown = new Date(shown.getFullYear(), shown.getMonth() - 1, 1); drawCal(); });
        nextBtn.addEventListener('click', function () { shown = new Date(shown.getFullYear(), shown.getMonth() + 1, 1); drawCal(); });
        head.appendChild(prevBtn);
        head.appendChild(el('span', 'wb-cal-title',
          shown.toLocaleString(undefined, { month: 'long' }) + ' ' + shown.getFullYear()));
        head.appendChild(nextBtn);
        cal.appendChild(head);

        var grid = el('div', 'wb-cal-grid');
        ['S', 'M', 'T', 'W', 'T', 'F', 'S'].forEach(function (d) { grid.appendChild(el('span', 'wb-cal-dow', d)); });
        var first = new Date(shown.getFullYear(), shown.getMonth(), 1);
        for (var i = 0; i < first.getDay(); i++) grid.appendChild(el('span', ''));
        var days = new Date(shown.getFullYear(), shown.getMonth() + 1, 0).getDate();
        for (var day = 1; day <= days; day++) {
          var d = new Date(shown.getFullYear(), shown.getMonth(), day), dIso = D.iso(d);
          var b = el('button', 'wb-cal-day', String(day));
          b.type = 'button';
          if (dIso === D.iso(t)) b.classList.add('wb-cal-today');
          if (dIso === selected) b.classList.add('wb-cal-sel');
          if (d < t) b.classList.add('wb-cal-past');
          b.setAttribute('aria-label', D.longLabel(d, t));
          b.addEventListener('click', (function (picked) {
            return function () {
              closePop();
              change(row, patchOf(D.longLabel(picked, today()), D.iso(picked)));
              updateRow(row);
            };
          })(d));
          grid.appendChild(b);
        }
        cal.appendChild(grid);
      }
      drawCal();
      // Typing a date jumps the calendar to it and highlights it.
      input.addEventListener('input', function () {
        var d = D.parse(input.value, today());
        if (d) shown = new Date(d.getFullYear(), d.getMonth(), 1);
        drawCal();
      });
      showPreview();
      // With a mouse, start in the text box. On a touch screen don't: the
      // keyboard would pop up over the quick buttons and calendar.
      if (!window.matchMedia('(pointer: coarse)').matches) {
        setTimeout(function () { input.focus(); input.select(); }, 0);
      }
    });
    popFor.onClose = function () { flush(row); };
  }

  // Unit type-ahead.
  var unitTimer = null, unitReq = 0;
  function unitTypeahead(row) {
    clearTimeout(unitTimer);
    var q = row.ui.unitIn.value.trim();
    if (!q) { closePop(); return; }
    unitTimer = setTimeout(function () {
      var mine = ++unitReq;
      api('GET', URLS.units + '?q=' + encodeURIComponent(q)).then(function (data) {
        if (mine !== unitReq || document.activeElement !== row.ui.unitIn) return;
        showUnitList(row, data.units);
      }).catch(function () {});
    }, 150);
  }

  function showUnitList(row, units) {
    if (!units.length) { if (popFor && popFor.kind === 'unit') closePop(); return; }
    openPop(row, 'unit', row.ui.unitIn, function (p) {
      units.forEach(function (u, i) {
        var b = el('button', 'wb-pop-item wb-unit-item' + (i === 0 ? ' wb-hl' : ''));
        b.type = 'button';
        var top = el('div', 'wb-unit-item-top');
        top.appendChild(el('strong', '', u.number));
        if (u.common_name) top.appendChild(el('span', '', ' · ' + u.common_name));
        if (u.status === 'out_of_service') top.appendChild(el('span', 'wb-oos', 'OOS'));
        b.appendChild(top);
        var sub = [u.ymm].concat(u.tags || []).filter(Boolean).join(' · ');
        if (sub) b.appendChild(el('div', 'wb-unit-item-sub', sub));
        b.addEventListener('mousedown', function () { row.picking = true; });
        b.addEventListener('click', function () { pickUnit(row, u); });
        b._unit = u;
        p.appendChild(b);
      });
    });
  }

  function unitKeys(row, e) {
    if (!popFor || popFor.kind !== 'unit' || popFor.row !== row) {
      if (e.key === 'Enter') { e.preventDefault(); editDesc(row); }
      return;
    }
    var items = Array.prototype.slice.call(popEl.querySelectorAll('.wb-unit-item'));
    var i = items.findIndex(function (b) { return b.classList.contains('wb-hl'); });
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (i >= 0) items[i].classList.remove('wb-hl');
      i = (i + (e.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length;
      items[i].classList.add('wb-hl');
    } else if (e.key === 'Enter' && i >= 0) {
      e.preventDefault();
      pickUnit(row, items[i]._unit);
    }
  }

  function pickUnit(row, u) {
    closePop();
    row.job.unit = { id: u.id, number: u.number, common_name: u.common_name, ymm: u.ymm,
                     status: u.status, priority: u.priority, tags: u.tags };
    row.job.unit_label = null;
    row.ui.unitIn.value = unitDisplay(row.job);
    delete row.pending.unit_text;
    Object.assign(row.pending, { equipment_id: u.id });
    flush(row);
    updateRow(row);
    editDesc(row);   // next thing to do: say what's wrong
  }

  // ---------- load ---------------------------------------------------------------

  function load() {
    api('GET', jobMode ? URLS.jobs + '/' + jobMode : URLS.board).then(function (data) {
      if (jobMode) data.jobs = [data.job];
      setMeta(data);
      appliedRev = data.rev;
      startLive();
      rows = data.jobs.map(function (j) { return newRow(j, false); });
      ensureBlank();
      render();
      showSaving();
      savingEl.textContent = '';
      var m = /^#job-(\d+)$/.exec(location.hash);
      var target = m && document.getElementById('job-' + m[1]);
      if (target) { target.scrollIntoView({ block: 'center' }); target.classList.add('wb-flash'); }
      if (hooks.onLoad) hooks.onLoad(data, rows[0]);
    }).catch(function (err) {
      console.error(err);
      if (err instanceof HttpError && err.status === 401) { location.reload(); return; }
      rowsEl.textContent = '';
      rowsEl.appendChild(el('div', 'wb-empty', "Can't reach the board. Trying again…"));
      sleepOrOnline(5000).then(load);
    });
  }

  function setMeta(data) {
    st.statuses = data.statuses;
    st.statusById = {};
    data.statuses.forEach(function (s) { st.statusById[s.id] = s; });
    st.users = data.users;
    st.userById = {};
    data.users.forEach(function (u) { st.userById[u.id] = u; });
    st.me = data.me;
    drawFilterUi();
  }

  // ---------- live updates ---------------------------------------------------------
  // Every few seconds: "has anything changed?" (one small number). If so,
  // reload the board and fold it in -- but never under someone's fingers:
  // while anyone is typing, has a picker open or a save is on its way, it
  // waits and tries again on the next tick.

  var LIVE_EVERY = 3000;
  var appliedRev = null, liveTimer = null, liveBusy = false;
  var busyChecks = [];   // panels.js / detail.js add their own

  function busy() {
    if (popFor || inFlight) return true;
    var a = document.activeElement;
    if (a && root.contains(a) && a !== filterEl &&
        (a.tagName === 'TEXTAREA' || a.tagName === 'SELECT' || (a.tagName === 'INPUT' && a.type !== 'checkbox'))) return true;
    if (rows.some(function (r) { return r.timer || Object.keys(r.pending).length; })) return true;
    return busyChecks.some(function (f) { return f(); });
  }

  function startLive() {
    if (liveTimer) return;
    liveTimer = setInterval(tick, LIVE_EVERY);
    document.addEventListener('visibilitychange', function () { if (!document.hidden) tick(); });
  }

  function tick() {
    if (document.hidden || liveBusy) return;
    liveBusy = true;
    api('GET', URLS.rev).then(function (data) {
      if (data.rev === appliedRev || busy()) return;
      return api('GET', jobMode ? URLS.jobs + '/' + jobMode : URLS.board).then(function (fresh) {
        if (busy()) return;   // someone started typing while it loaded
        merge(fresh);
        appliedRev = fresh.rev;
      });
    }).catch(function () { /* offline: the next tick tries again */ })
      .then(function () { liveBusy = false; });
  }

  function merge(data) {
    setMeta(data);
    if (jobMode) {
      if (rows[0]) applyServer(rows[0], data.job);
      if (hooks.onRefresh) hooks.onRefresh(data);
      return;
    }
    var fresh = {};
    data.jobs.forEach(function (j) { fresh[j.id] = j; });
    rows.slice().forEach(function (r) {
      if (!r.id) return;                      // the empty row, or one still being created
      if (fresh[r.id]) { applyServer(r, fresh[r.id]); delete fresh[r.id]; }
      else removeRow(r);                      // finished (or moved) on another screen
    });
    data.jobs.forEach(function (j) { if (fresh[j.id]) rows.push(newRow(j, false)); });
    render();
    if (hooks.onRefresh) hooks.onRefresh(data);
  }

  // A unit's status changed elsewhere (tagged out / back in from the side
  // panel): show it on every job row for that unit.
  function updateUnit(unit) {
    rows.forEach(function (r) {
      if (r.job.unit && r.job.unit.id === unit.id) {
        r.job.unit.status = unit.status;
        r.job.unit.priority = unit.priority;
        updateRow(r);
      }
    });
  }

  // What the job detail page (detail.js) and side panels (panels.js) build on.
  window.WB = {
    api: api, el: el, st: st, hooks: hooks, URLS: URLS, canEdit: canEdit, TYPE_DELAY: TYPE_DELAY,
    change: change, flush: flush, enqueue: enqueue, withRetry: withRetry, showToast: showToast,
    applyServer: applyServer, updateRow: updateRow, showSaving: showSaving,
    load: load, updateUnit: updateUnit,
    addBusyCheck: function (f) { busyChecks.push(f); }
  };

  // Dates like "Tomorrow" and "(6 days ago)" depend on today: refresh them.
  setInterval(function () { rows.forEach(updateRow); }, 60000);

  // detail.js sets its hooks first, then calls WB.load().
  if (!jobMode) load();
})();
