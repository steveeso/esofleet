/* The job detail page: everything about one job that doesn't belong on
   the board. The job's row (five fields, checklist, Done) is drawn by
   board.js in single-job mode; this adds the notes log, Reported by,
   Vendor, the info-only switch, "what was done" and the history.

   Same rules as the board: everything saves as you type, nothing asks
   for confirmation, removing a note can be undone. */
(function () {
  'use strict';

  var WB = window.WB, D = window.WBDates, el = WB.el, URLS = WB.URLS;
  var canEdit = WB.canEdit;
  var row = null;
  var notesEl = document.getElementById('wb-notes');
  var bannerEl = document.getElementById('wb-done-banner');
  var titleEl = document.getElementById('wb-job-title');
  var subEl = document.getElementById('wb-job-sub');
  var historyEl = document.getElementById('wb-history');
  var fields = {
    reported_by: document.getElementById('wb-reported-by'),
    reported_contact: document.getElementById('wb-reported-contact'),
    vendor: document.getElementById('wb-vendor'),
    resolution: document.getElementById('wb-resolution')
  };
  var affects = document.getElementById('wb-affects');

  function noteUrl(id) { return URLS.note.replace(/0$/, id); }
  function autosize(t) { t.style.height = 'auto'; t.style.height = t.scrollHeight + 'px'; }

  // ---------- heading, finished banner -----------------------------------------

  function drawHeading() {
    var job = row.job;
    titleEl.textContent = job.unit
      ? job.unit.number + (job.unit.common_name ? ' · ' + job.unit.common_name : '')
      : (job.unit_label || 'Job');
    subEl.textContent = '';
    if (job.unit) {
      if (job.unit.ymm) subEl.appendChild(el('span', '', job.unit.ymm + ' · '));
      var a = el('a', '', 'Unit record ›');
      a.href = URLS.unitPage.replace(/0$/, job.unit.id);
      subEl.appendChild(a);
    }
    var started = el('span', 'wb-muted', (job.unit ? ' · ' : '') + 'Started ' + D.stamp(job.created_at) +
                     (job.created_by ? ' by ' + job.created_by : ''));
    subEl.appendChild(started);
    document.title = titleEl.textContent + ' · Whiteboard';
  }

  function drawBanner() {
    var job = row.job;
    bannerEl.textContent = '';
    bannerEl.hidden = !job.done_at;
    row.ui.doneBtn.hidden = !!job.done_at || !canEdit;
    if (!job.done_at) return;
    bannerEl.appendChild(el('span', '', 'Finished ' + D.stamp(job.done_at) + (job.done_by ? ' by ' + job.done_by : '') +
                                     '. It\'s off the board.'));
    if (canEdit) {
      var b = el('button', 'wb-quick', 'Put it back on the board');
      b.type = 'button';
      b.addEventListener('click', function () {
        WB.enqueue(row, function () {
          return WB.withRetry(row, function () { return WB.api('POST', URLS.jobs + '/' + row.id + '/undone'); })
            .then(function (data) { WB.applyServer(row, data.job); drawBanner(); });
        });
      });
      bannerEl.appendChild(b);
    }
  }

  // ---------- simple fields ------------------------------------------------------

  function setupFields() {
    Object.keys(fields).forEach(function (name) {
      var input = fields[name];
      input.value = row.job[name] || '';
      input.readOnly = !canEdit;
      if (input.tagName === 'TEXTAREA') autosize(input);
      input.addEventListener('input', function () {
        if (input.tagName === 'TEXTAREA') autosize(input);
        var patch = {};
        patch[name] = input.value;
        WB.change(row, patch, WB.TYPE_DELAY);
      });
      input.addEventListener('blur', function () { WB.flush(row); });
    });
    affects.checked = row.job.affects_unit_status;
    affects.disabled = !canEdit;
    affects.addEventListener('change', function () {
      WB.change(row, { affects_unit_status: affects.checked });
      WB.updateRow(row);
    });

    ['reported_by', 'vendor'].forEach(function (name) {
      WB.api('GET', URLS.suggest.replace('FIELD', name)).then(function (data) {
        var list = document.getElementById(name === 'vendor' ? 'wb-vendor-list' : 'wb-reported-list');
        data.values.forEach(function (v) { var o = document.createElement('option'); o.value = v; list.appendChild(o); });
      }).catch(function () {});
    });
  }

  // ---------- notes log ----------------------------------------------------------
  // Each note saves like a board row: created on its first character,
  // then sent ~1 s after typing stops (or at once on tap-away).

  var noteObjs = [];   // drawn now, for the live-update busy check
  function noteObj(data) {
    var n = { id: data ? data.id : null, data: data || {}, pending: null, timer: null,
              chain: Promise.resolve(), failed: false, el: null };
    noteObjs.push(n);
    return n;
  }

  function buildNote(n, isNew) {
    var box = el('div', 'wb-note' + (isNew ? ' wb-note-new' : ''));
    var head = el('div', 'wb-note-head');
    var t = el('textarea', 'wb-textarea wb-note-body');
    t.rows = isNew ? 2 : 1;
    t.value = n.data.body || '';
    t.readOnly = !canEdit;
    t.placeholder = isNew ? 'Add a note… (saves as you type, e.g. "Called Ford, waiting on Franz")' : '';
    t.setAttribute('aria-label', isNew ? 'New note' : 'Note');
    box.appendChild(head);
    box.appendChild(t);
    n.el = box;
    n.t = t;
    n.head = head;
    drawNoteHead(n);

    t.addEventListener('input', function () {
      autosize(t);
      n.pending = t.value;
      if (box.classList.contains('wb-note-new') && t.value.trim()) {
        // One character makes it real: it gets its time stamp now.
        box.classList.remove('wb-note-new');
        n.data.created_by = n.data.created_by || 'You';
        n.data.created_at = n.data.created_at || new Date().toISOString().slice(0, 19).replace('T', ' ');
        drawNoteHead(n);
      }
      clearTimeout(n.timer);
      n.timer = setTimeout(function () { saveNote(n); }, WB.TYPE_DELAY);
    });
    t.addEventListener('blur', function () {
      saveNote(n);
      if (!t.value.trim() && n.id) removeNote(n);
      // Written in and left: add a fresh box for the next note.
      if (n.id || t.value.trim()) ensureNewNote();
    });
    setTimeout(function () { autosize(t); }, 0);
    return box;
  }

  function drawNoteHead(n) {
    n.head.textContent = '';
    if (!n.data.created_at) return;
    n.head.appendChild(el('strong', '', n.data.created_by || '?'));
    n.head.appendChild(el('span', '', ' · ' + D.stamp(n.data.created_at)));
    if (n.data.updated_by && n.data.updated_by !== n.data.created_by && n.data.updated_at !== n.data.created_at) {
      n.head.appendChild(el('span', 'wb-muted', ' · edited by ' + n.data.updated_by));
    }
  }

  function saveNote(n) {
    clearTimeout(n.timer);
    n.timer = null;
    if (n.pending === null) return n.chain;
    n.chain = n.chain.then(function () {
      var body = n.pending;
      if (body === null) return;
      if (!n.id && !body.trim()) { n.pending = null; return; }
      n.pending = null;
      return WB.withRetry(n, function () {
        var latest = n.pending !== null ? n.pending : body;
        return n.id ? WB.api('PATCH', noteUrl(n.id), { body: latest })
                    : WB.api('POST', URLS.notes + '/' + row.id + '/notes', { body: latest });
      }).then(function (data) {
        n.id = data.note.id;
        n.data = data.note;
        drawNoteHead(n);
      });
    }).catch(function (e) { console.error(e); });
    return n.chain;
  }

  function removeNote(n) {
    var body = n.data.body;
    n.el.remove();
    n.chain = n.chain.then(function () {
      return WB.withRetry(n, function () { return WB.api('DELETE', noteUrl(n.id)); });
    });
    WB.showToast('Note removed', 'Undo', function () {
      n.chain = n.chain.then(function () {
        return WB.withRetry(n, function () { return WB.api('POST', noteUrl(n.id) + '/restore'); })
          .then(function (data) {
            n.data = data.note;
            n.t.value = data.note.body || body;
            var fresh = notesEl.querySelector('.wb-note-new');
            notesEl.insertBefore(n.el, fresh);
            autosize(n.t);
          });
      });
    });
  }

  function ensureNewNote() {
    if (!canEdit || notesEl.querySelector('.wb-note-new')) return;
    notesEl.appendChild(buildNote(noteObj(null), true));
  }

  function drawNotes(notes) {
    notesEl.textContent = '';
    noteObjs = [];
    notes.forEach(function (data) { notesEl.appendChild(buildNote(noteObj(data), false)); });
    if (!notes.length && !canEdit) notesEl.appendChild(el('div', 'wb-muted', 'No notes.'));
    ensureNewNote();
  }

  // Save every note too if the phone locks or the page is left.
  document.addEventListener('visibilitychange', function () {
    if (!document.hidden) return;
    notesEl.querySelectorAll('textarea').forEach(function (t) { t.blur(); });
  });

  // ---------- history ------------------------------------------------------------

  var FIELD_LABELS = {
    unit: 'unit', description: 'job', status: 'status', date: 'date', parts_eta: 'parts ETA', mechanics: 'mechanic',
    done: 'done', checklist: 'checklist', reported_by: 'reported by', reported_contact: 'contact',
    vendor: 'vendor', resolution: 'what was done', affects_unit_status: 'puts unit in Repair Required',
    'note removed': 'note'
  };

  function short(v) {
    v = String(v == null ? '' : v).replace(/\s+/g, ' ').trim();
    return v.length > 60 ? v.slice(0, 57) + '…' : v;
  }

  function drawHistory(items) {
    historyEl.textContent = '';
    items.forEach(function (h) {
      var what;
      if (h.field === 'done') what = h.new_value ? 'marked it Done' : 'put it back on the board';
      else if (h.field === 'note removed') what = h.new_value ? 'restored a note' : 'removed a note';
      else if (h.field === 'affects_unit_status') what = h.new_value === '1' ? 'set it to put the unit in Repair Required' : 'made it info only';
      else if (!h.old_value) what = 'set ' + (FIELD_LABELS[h.field] || h.field) + ' to "' + short(h.new_value) + '"';
      else if (!h.new_value) what = 'cleared ' + (FIELD_LABELS[h.field] || h.field) + ' (was "' + short(h.old_value) + '")';
      else what = 'changed ' + (FIELD_LABELS[h.field] || h.field) + ': "' + short(h.old_value) + '" → "' + short(h.new_value) + '"';
      var li = el('li', '');
      li.appendChild(el('span', 'wb-muted', D.stamp(h.changed_at) + ' · '));
      li.appendChild(el('strong', '', h.changed_by || '?'));
      li.appendChild(document.createTextNode(' ' + what));
      historyEl.appendChild(li);
    });
    if (!items.length) historyEl.appendChild(el('li', 'wb-muted', 'Nothing yet.'));
  }

  // ---------- start ----------------------------------------------------------------

  WB.hooks.onLoad = function (data, r) {
    row = r;
    drawHeading();
    drawBanner();
    setupFields();
    drawNotes(data.notes);
    drawHistory(data.history);
  };
  WB.hooks.onDone = function () { drawBanner(); };

  // Live updates: someone else changed this job (or added a note) on
  // another screen. board.js only calls this when nobody here is typing.
  WB.addBusyCheck(function () {
    return noteObjs.some(function (n) { return n.timer || n.pending !== null; });
  });
  WB.hooks.onRefresh = function (data) {
    drawHeading();
    drawBanner();
    Object.keys(fields).forEach(function (name) {
      var input = fields[name];
      if (document.activeElement === input) return;
      input.value = data.job[name] || '';
      if (input.tagName === 'TEXTAREA') autosize(input);
    });
    affects.checked = data.job.affects_unit_status;
    drawNotes(data.notes);
    drawHistory(data.history);
  };
  WB.hooks.onChange = function () { drawHeading(); };
  WB.load();
})();
