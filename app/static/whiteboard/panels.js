/* The board's side column: Out of Service and Shop notes.

   Out of Service comes straight from the unit records (status Out of
   Service), so it always agrees with the unit pages. Tag out / Back in
   service act at once and can be undone.

   Shop notes work like everything else on the board: an always-empty box
   at the top, saves as you type, Complete takes two taps, Undo instead of
   "are you sure". One line is a plain note; more lines make the first one
   a title and the rest a list you can tick off. */
(function () {
  'use strict';

  var WB = window.WB, D = window.WBDates, el = WB.el, URLS = WB.URLS;
  var canEdit = WB.canEdit;

  function lineKey(s) { return String(s).trim().replace(/\s+/g, ' ').toLowerCase(); }
  function autosize(t) { t.style.height = 'auto'; t.style.height = t.scrollHeight + 'px'; }
  function unitUrl(id) { return URLS.unitPage.replace(/0$/, id); }
  function jobUrl(id) { return URLS.jobPage.replace(/0$/, id); }
  function unitLabel(u) { return u.number + (u.common_name ? ' · ' + u.common_name : ''); }

  // Saving goes through the board's retry/"Saving…" machinery, which wants
  // a thing with an element to mark when the connection drops.
  var oosSaver = { chain: Promise.resolve(), failed: false, el: document.getElementById('wb-oos') };

  // ================= Out of Service =============================================

  var oosList = document.getElementById('wb-oos-list');
  var oosCount = document.getElementById('wb-oos-count');
  var tagBtn = document.getElementById('wb-tag-out');
  var oosUnits = [];

  function daysDown(since) {
    var m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/.exec(since || '');
    if (!m) return null;
    var then = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]));
    return D.daysBetween(then, new Date());
  }

  function drawOos(list) {
    oosUnits = list;
    oosList.textContent = '';
    oosCount.textContent = list.length ? list.length : '';
    if (!list.length) oosList.appendChild(el('li', 'wb-side-empty', 'All units in service.'));
    list.forEach(function (u) {
      var li = el('li', 'wb-oos-item' + (u.priority === 'Critical' ? ' prio-critical' : u.priority === 'High' ? ' prio-high' : ''));
      var a = el('a', 'wb-oos-link');
      a.href = u.job_id ? jobUrl(u.job_id) : unitUrl(u.id);
      a.title = u.job_id ? 'Open the job' : 'No open job: open the unit record';
      var top = el('div', 'wb-oos-top');
      top.appendChild(el('strong', '', u.number));
      if (u.common_name) top.appendChild(el('span', '', ' · ' + u.common_name));
      a.appendChild(top);
      var sub = el('div', 'wb-oos-sub');
      var d = daysDown(u.since);
      sub.appendChild(el('span', 'wb-oos-days',
        d === null ? 'Down: date unknown' : d <= 0 ? 'Down since today' : 'Down ' + d + (d === 1 ? ' day' : ' days')));
      if (u.priority !== 'Standard') sub.appendChild(el('span', 'wb-oos-prio', u.priority));
      if (u.job_status) {
        var chip = el('span', 'wb-oos-chip', u.job_status);
        chip.style.setProperty('--chip', u.job_status_color || '#6B7280');
        sub.appendChild(chip);
        if (u.parts_eta_text) {
          var f = u.parts_eta_iso ? D.friendly(u.parts_eta_iso, D.startOfDay(new Date())) : null;
          sub.appendChild(el('span', 'wb-oos-eta' + (f && f.overdue ? ' late' : ''),
            D.etaLabel(u.parts_eta_iso, u.parts_eta_text, D.startOfDay(new Date()))));
        }
      } else {
        sub.appendChild(el('span', 'wb-muted', 'no job on the board'));
      }
      a.appendChild(sub);
      li.appendChild(a);
      if (canEdit) {
        var back = el('button', 'wb-oos-back', 'Back in service');
        back.type = 'button';
        back.addEventListener('click', function () { backInService(u); });
        li.appendChild(back);
      }
      oosList.appendChild(li);
    });
  }

  function statusCall(u, action, body) {
    return WB.withRetry(oosSaver, function () {
      return WB.api('POST', URLS.unitApi + '/' + u.id + '/' + action, body);
    }).then(function (data) {
      drawOos(data.oos);
      WB.updateUnit(data.unit);
      return data;
    });
  }

  function undoable(u, data, text) {
    var previous = data.previous;
    WB.showToast(text, 'Undo', function () {
      WB.enqueue(oosSaver, function () { return statusCall(u, 'restore-status', previous); });
    });
  }

  function backInService(u) {
    // Take it off the list straight away; the server's answer redraws it.
    var before = oosUnits;
    drawOos(oosUnits.filter(function (x) { return x.id !== u.id; }));
    WB.enqueue(oosSaver, function () {
      return statusCall(u, 'back-in-service').then(function (data) {
        var still = data.unit.status === 'repair_required';
        undoable(u, data, unitLabel(u) + (still ? ' back in service (open jobs: Repair Required)' : ' back in service'));
      }, function (err) { drawOos(before); throw err; });
    });
  }

  function tagOut(u) {
    closePicker();
    WB.enqueue(oosSaver, function () {
      return statusCall(u, 'tag-out').then(function (data) {
        undoable(u, data, 'Tagged out: ' + unitLabel(u));
      });
    });
  }

  // "+ Tag out": a search box right in the panel.
  var picker = null;
  function closePicker() {
    if (!picker) return;
    picker.remove();
    picker = null;
    if (tagBtn) tagBtn.hidden = false;
  }

  function openPicker() {
    closePicker();
    picker = el('div', 'wb-oos-picker');
    var input = el('input', 'wb-oos-search');
    input.type = 'search';
    input.placeholder = 'Unit #, name or tag';
    input.setAttribute('aria-label', 'Unit to tag out of service');
    input.autocomplete = 'off';
    var results = el('div', 'wb-oos-results');
    var cancel = el('button', 'wb-quick', 'Cancel');
    cancel.type = 'button';
    cancel.addEventListener('click', closePicker);
    picker.appendChild(input);
    picker.appendChild(results);
    picker.appendChild(cancel);
    tagBtn.hidden = true;
    tagBtn.parentNode.insertBefore(picker, tagBtn);

    var timer = null, seq = 0;
    input.addEventListener('input', function () {
      clearTimeout(timer);
      var q = input.value.trim();
      if (!q) { results.textContent = ''; return; }
      timer = setTimeout(function () {
        var mine = ++seq;
        WB.api('GET', URLS.units + '?q=' + encodeURIComponent(q)).then(function (data) {
          if (mine !== seq) return;
          results.textContent = '';
          data.units.forEach(function (u, i) {
            var isOos = u.status === 'out_of_service';
            var b = el('button', 'wb-pop-item wb-unit-item' + (i === 0 && !isOos ? ' wb-hl' : ''));
            b.type = 'button';
            b.disabled = isOos;
            var top = el('div', 'wb-unit-item-top');
            top.appendChild(el('strong', '', u.number));
            if (u.common_name) top.appendChild(el('span', '', ' · ' + u.common_name));
            if (isOos) top.appendChild(el('span', 'wb-oos', 'OOS'));
            b.appendChild(top);
            if (u.ymm) b.appendChild(el('div', 'wb-unit-item-sub', u.ymm));
            b.addEventListener('click', function () { tagOut(u); });
            results.appendChild(b);
          });
          if (!data.units.length) results.appendChild(el('div', 'wb-side-empty', 'No unit matches.'));
        }).catch(function () {});
      }, 150);
    });
    input.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') closePicker();
      if (e.key === 'Enter') {
        e.preventDefault();
        var first = results.querySelector('.wb-unit-item:not(:disabled)');
        if (first) first.click();
      }
    });
    input.focus();
  }
  if (tagBtn) tagBtn.addEventListener('click', openPicker);

  // ================= Shop notes ===================================================

  var shopList = document.getElementById('wb-shop-list');
  var shopCount = document.getElementById('wb-shop-count');
  var forTags = [];
  var users = [];

  var EXPIRY = [
    ['Never', function () { return null; }],
    ['Today', function () { return D.iso(new Date()); }],
    ['Tomorrow', function () { return D.iso(D.addDays(new Date(), 1)); }],
    ['1 week', function () { return D.iso(D.addDays(new Date(), 7)); }]
  ];

  function noteUrl(id) { return URLS.shopNotes + '/' + id; }

  function countNotes() {
    var n = shopList.querySelectorAll('.wb-shop-note:not(.wb-shop-new)').length;
    shopCount.textContent = n ? n : '';
  }

  var liveNotes = [];   // the notes drawn now, for the live-update busy check
  function noteObj(data) {
    var n = { id: data ? data.id : null, data: data || { struck: [] }, pending: {}, timer: null,
              chain: Promise.resolve(), failed: false, el: null, editing: false };
    liveNotes.push(n);
    return n;
  }

  function lines(n) { return String(n.data.body || '').split('\n').filter(function (l) { return l.trim(); }); }

  function buildNote(n, isNew) {
    var box = el('div', 'wb-shop-note' + (isNew ? ' wb-shop-new' : ''));
    var head = el('div', 'wb-shop-head');
    var view = el('div', 'wb-shop-view');
    var t = el('textarea', 'wb-textarea wb-shop-body');
    t.rows = isNew ? 2 : 1;
    t.value = n.data.body || '';
    t.readOnly = !canEdit;
    t.placeholder = isNew ? 'New shop note… (more lines make a checklist)' : '';
    t.setAttribute('aria-label', isNew ? 'New shop note' : 'Shop note');
    var opts = el('div', 'wb-shop-opts');
    var done = el('button', 'wb-shop-done', 'Complete');
    done.type = 'button';
    done.hidden = !canEdit;
    var sketchBox = el('div', 'wb-note-sketch');

    box.appendChild(head);
    box.appendChild(sketchBox);
    box.appendChild(view);
    box.appendChild(t);
    box.appendChild(opts);
    n.el = box; n.t = t; n.head = head; n.view = view; n.opts = opts; n.doneBtn = done; n.sketchBox = sketchBox;
    drawHead(n);
    drawSketch(n);
    drawView(n);
    drawOpts(n);

    view.addEventListener('click', function (e) {
      var tick = e.target.closest('.wb-tick');
      if (tick) { toggleStrike(n, tick.dataset.line); return; }
      if (e.target.closest('a')) return;
      if (canEdit) startEdit(n);
    });
    t.addEventListener('input', function () {
      autosize(t);
      n.data.body = t.value;
      if (box.classList.contains('wb-shop-new') && t.value.trim()) {
        // One character makes it real: stamped now, a fresh box goes on top.
        box.classList.remove('wb-shop-new');
        n.data.created_by = n.data.created_by || 'You';
        n.data.created_at = n.data.created_at || new Date().toISOString().slice(0, 19).replace('T', ' ');
        n.editing = true;
        drawHead(n);
        drawOpts(n);
        countNotes();
      }
      change(n, { body: t.value }, WB.TYPE_DELAY);
    });
    t.addEventListener('blur', function () {
      setTimeout(function () {
        if (box.contains(document.activeElement)) return;   // moved to a For/Expires button
        stopEdit(n);
      }, 0);
    });
    box.addEventListener('focusout', function () {
      setTimeout(function () {
        if (!box.contains(document.activeElement) && document.activeElement !== t) stopEdit(n);
      }, 0);
    });
    setTimeout(function () { autosize(t); }, 0);
    return box;
  }

  function startEdit(n) {
    n.editing = true;
    n.el.classList.add('wb-editing');
    drawView(n);
    drawOpts(n);
    n.t.focus();
    autosize(n.t);
  }

  function stopEdit(n) {
    if (!n.editing) return;
    n.editing = false;
    n.el.classList.remove('wb-editing');
    if (!n.t.value.trim() && !n.data.sketch) {
      // Emptied and left: it goes, with an Undo if it had been saved.
      if (n.id) { removeNote(n, 'Note removed'); return; }
      n.pending = {};
      n.el.remove();
      WB.enqueue(n, function () {   // a first save may still have been on its way
        if (n.id) return WB.withRetry(n, function () { return WB.api('POST', noteUrl(n.id) + '/done'); });
      });
      countNotes();
      ensureNew();
      return;
    }
    flush(n);
    drawView(n);
    drawOpts(n);
    ensureNew();
  }

  function drawHead(n) {
    n.head.textContent = '';
    if (!n.data.created_at) return;
    n.head.appendChild(el('strong', '', n.data.created_by || '?'));
    n.head.appendChild(el('span', '', ' · ' + D.stamp(n.data.created_at)));
    if (n.data.for_tag) n.head.appendChild(el('span', 'wb-shop-for', 'For ' + n.data.for_tag));
    if (n.data.expires_on) {
      var f = D.friendly(n.data.expires_on, D.startOfDay(new Date()));
      n.head.appendChild(el('span', 'wb-muted', ' · until ' + (f ? f.text : n.data.expires_on)));
    }
  }

  function drawView(n) {
    var isNew = n.el.classList.contains('wb-shop-new');
    var editing = isNew || n.editing || (!String(n.data.body || '').trim() && !n.data.sketch);
    n.t.hidden = !editing;
    n.view.hidden = editing;
    n.view.textContent = '';
    n.t.placeholder = isNew ? 'New shop note… (more lines make a checklist)' : (n.data.sketch ? 'Caption (optional)' : '');
    if (editing) { autosize(n.t); return; }
    var ls = lines(n), struck = n.data.struck || [];
    if (!ls.length) {
      // Just a drawing: offer a caption.
      if (canEdit) n.view.appendChild(el('span', 'wb-sk-caption', '+ caption'));
      return;
    }
    if (ls.length === 1) {
      n.view.appendChild(el('div', 'wb-desc-one', ls[0]));
      return;
    }
    n.view.appendChild(el('div', 'wb-shop-title', ls[0]));
    ls.slice(1).forEach(function (line) {
      var key = lineKey(line), isDone = struck.indexOf(key) >= 0;
      var item = el('div', 'wb-item' + (isDone ? ' wb-struck' : ''));
      var tick = el('button', 'wb-tick', isDone ? '✓' : '');
      tick.type = 'button';
      tick.dataset.line = key;
      tick.disabled = !canEdit;
      tick.setAttribute('aria-label', (isDone ? 'Un-strike: ' : 'Strike off: ') + line);
      item.appendChild(tick);
      item.appendChild(el('span', 'wb-item-text', line));
      n.view.appendChild(item);
    });
  }

  // For / Expires / Done: shown while writing, and Done always.
  function drawOpts(n) {
    var o = n.opts;
    o.textContent = '';
    var isNew = n.el.classList.contains('wb-shop-new');
    if (isNew || !canEdit) { o.hidden = true; return; }
    o.hidden = false;
    if (n.editing) {
      var forRow = el('div', 'wb-shop-chips');
      forRow.appendChild(el('span', 'wb-shop-label', 'For'));
      var choices = forTags.concat(users.map(function (u) { return u.username; }));
      var chosen = n.data.for_tag || '';
      choices.forEach(function (c) {
        var b = el('button', 'wb-shop-chip' + (chosen.toLowerCase() === c.toLowerCase() ? ' on' : ''), c);
        b.type = 'button';
        b.addEventListener('mousedown', function (e) { e.preventDefault(); });   // keep typing focus
        b.addEventListener('click', function () {
          var v = chosen.toLowerCase() === c.toLowerCase() ? null : c;
          n.data.for_tag = v;
          change(n, { for_tag: v });
          drawHead(n); drawOpts(n);
        });
        forRow.appendChild(b);
      });
      o.appendChild(forRow);

      var expRow = el('div', 'wb-shop-chips');
      expRow.appendChild(el('span', 'wb-shop-label', 'Keep'));
      var cur = n.data.expires_on || null;
      EXPIRY.forEach(function (x) {
        var v = x[1]();
        var b = el('button', 'wb-shop-chip' + (cur === v ? ' on' : ''), x[0] === 'Never' ? 'Until done' : 'Until ' + x[0].toLowerCase());
        b.type = 'button';
        b.addEventListener('mousedown', function (e) { e.preventDefault(); });
        b.addEventListener('click', function () {
          n.data.expires_on = v;
          change(n, { expires_on: v });
          drawHead(n); drawOpts(n);
        });
        expRow.appendChild(b);
      });
      o.appendChild(expRow);
    }
    var bar = el('div', 'wb-shop-bar');
    var ls = lines(n), struck = n.data.struck || [];
    if (ls.length > 1) {
      var doneCount = ls.slice(1).filter(function (l) { return struck.indexOf(lineKey(l)) >= 0; }).length;
      bar.appendChild(el('span', 'wb-progress', doneCount + ' of ' + (ls.length - 1) + ' done'));
    }
    bar.appendChild(n.doneBtn);
    o.appendChild(bar);
  }

  function toggleStrike(n, key) {
    if (!canEdit || !n.id) return;
    var struck = (n.data.struck || []).slice(), i = struck.indexOf(key);
    if (i >= 0) struck.splice(i, 1); else struck.push(key);
    n.data.struck = struck;
    change(n, { struck: struck });
    drawView(n);
    drawOpts(n);
  }

  // ---- saving: one note at a time, in order, retried if the Wi-Fi drops ----

  function change(n, fields, delay) {
    Object.assign(n.pending, fields);
    clearTimeout(n.timer);
    if (delay) n.timer = setTimeout(function () { flush(n); }, delay);
    else flush(n);
  }

  function flush(n) {
    clearTimeout(n.timer);
    n.timer = null;
    if (!Object.keys(n.pending).length) return n.chain;
    return WB.enqueue(n, function () {
      var patch = n.pending;
      if (!Object.keys(patch).length) return;
      if (!n.id && !String(patch.body || '').trim() && !patch.sketch) return;   // nothing written or drawn yet
      n.pending = {};
      return WB.withRetry(n, function () {
        return n.id ? WB.api('PATCH', noteUrl(n.id), patch) : WB.api('POST', URLS.shopNotes, patch);
      }).then(function (data) {
        n.id = data.note.id;
        var body = n.data.body;
        n.data = data.note;
        if (n.editing) n.data.body = body;   // don't fight the person typing
        drawHead(n);
        if (!n.editing) { drawView(n); drawOpts(n); }
      });
    });
  }

  // Two taps: "Complete" then "Complete?", then it's gone with an Undo.
  function armDone(n) {
    if (n.el.classList.contains('wb-confirm')) { finish(n); return; }
    n.el.classList.add('wb-confirm');
    n.doneBtn.textContent = 'Complete?';
    clearTimeout(n.confirmTimer);
    n.confirmTimer = setTimeout(function () { disarmDone(n); }, 4000);
  }
  function disarmDone(n) {
    clearTimeout(n.confirmTimer);
    n.el.classList.remove('wb-confirm');
    n.doneBtn.textContent = 'Complete';
  }

  function finish(n) {
    disarmDone(n);
    var title = lines(n)[0] || (n.data.sketch ? 'sketch' : 'note');
    removeNote(n, 'Completed: ' + (title.length > 40 ? title.slice(0, 38) + '…' : title));
  }

  function removeNote(n, text) {
    var next = n.el.nextSibling;
    n.el.remove();
    countNotes();
    ensureNew();
    flush(n);
    WB.enqueue(n, function () {
      if (!n.id) return;
      return WB.withRetry(n, function () { return WB.api('POST', noteUrl(n.id) + '/done'); });
    });
    WB.showToast(text, 'Undo', function () {
      WB.enqueue(n, function () {
        if (!n.id) return;
        return WB.withRetry(n, function () { return WB.api('POST', noteUrl(n.id) + '/undone'); })
          .then(function (data) {
            var body = String(n.data.body || '');
            n.data = data.note;
            if (!data.note.body.trim() && body.trim()) {
              // It was emptied before it went: put the words back too.
              n.data.body = body;
              return WB.api('PATCH', noteUrl(n.id), { body: body });
            }
          }).then(function () {
            n.t.value = n.data.body;
            drawSketch(n);
            n.editing = false;
            n.el.classList.remove('wb-editing');
            shopList.insertBefore(n.el, next && next.parentNode === shopList ? next : null);
            drawHead(n); drawView(n); drawOpts(n);
            countNotes();
          });
      });
    });
  }

  function wireDone(n) {
    n.doneBtn.addEventListener('click', function () { armDone(n); });
    n.doneBtn.addEventListener('blur', function () { disarmDone(n); });
  }

  function ensureNew() {
    if (!canEdit || shopList.querySelector('.wb-shop-new')) return;
    var n = noteObj(null);
    shopList.insertBefore(buildNote(n, true), shopList.firstChild);
    wireDone(n);
  }

  // ---- sketches: a shop note can be (or include) a hand-drawn diagram ----

  function drawSketch(n) {
    n.sketchBox.textContent = '';
    if (!n.data.sketch) return;
    n.sketchBox.appendChild(WBSketch.thumb(n.data.sketch, function () { openSketch(n); },
      { label: canEdit ? 'Open sketch to view or add to it' : 'Open sketch', maxW: 320, maxH: 260 }));
  }

  function openSketch(n) {
    WBSketch.open({
      sketch: n.data.sketch,
      readOnly: !canEdit,
      onChange: function (sk) {
        n.data.sketch = sk;
        if (sk && !n.el.parentNode) {
          // First line drawn: it's a note now, newest at the top.
          n.data.created_by = n.data.created_by || 'You';
          n.data.created_at = n.data.created_at || new Date().toISOString().slice(0, 19).replace('T', ' ');
          var fresh = shopList.querySelector('.wb-shop-new');
          shopList.insertBefore(n.el, fresh ? fresh.nextSibling : shopList.firstChild);
          wireDone(n);
          drawHead(n); drawOpts(n);
          countNotes();
        }
        drawSketch(n);
        drawView(n);
        change(n, { sketch: sk });
      },
      onClose: function (sk) {
        if (!sk && !String(n.data.body || '').trim()) {
          if (n.id) removeNote(n, 'Sketch removed');
          else if (n.el.parentNode) { n.el.remove(); countNotes(); }
        }
      },
      onDelete: function () {
        if (n.id || Object.keys(n.pending).length) removeNote(n, 'Sketch removed');
        else if (n.el.parentNode) { n.el.remove(); countNotes(); }
      }
    });
  }

  var shopSketchBtn = null;
  if (canEdit) {
    shopSketchBtn = el('button', 'wb-sk-add wb-shop-sketch', '✎ Sketch');
    shopSketchBtn.type = 'button';
    shopSketchBtn.title = 'Draw a quick diagram as a shop note';
    shopSketchBtn.addEventListener('click', function () {
      var n = noteObj(null);
      buildNote(n, false);
      openSketch(n);
    });
    shopList.parentNode.insertBefore(shopSketchBtn, shopList);
  }

  function drawShop(notes) {
    shopList.textContent = '';
    liveNotes = [];
    notes.forEach(function (data) {
      var n = noteObj(data);
      shopList.appendChild(buildNote(n, false));
      wireDone(n);
    });
    ensureNew();
    if (!notes.length && !canEdit) shopList.appendChild(el('div', 'wb-side-empty', 'No shop notes.'));
    countNotes();
  }

  // Save every open note too if the phone locks or the page is left.
  document.addEventListener('visibilitychange', function () {
    if (!document.hidden) return;
    shopList.querySelectorAll('textarea').forEach(function (t) { t.blur(); });
  });

  // ================= start ==========================================================

  // Phones: the panels start folded so the jobs come first.
  if (window.matchMedia('(max-width: 760px)').matches) {
    document.querySelectorAll('.wb-side-panel').forEach(function (d) { d.open = false; });
  }

  // ================= Snow equipment =============================================
  // Winter only (data.snow is null while it's switched off). Each group
  // (Trucks, Machines) has its own ticks; one row per unit showing what's on
  // it right now. A tap saves at once. The last, bolder box on each row is
  // "Winter ops ready": the dump trucks keep their belly plows on all
  // winter, so the gear ticks alone don't say a truck is ready. The box
  // after it, "Broken" (a red X), is for a unit that isn't ready and can't
  // be made ready. Neither box = not ready yet, but could be. Ready and
  // Broken can't both be on: ticking one clears the other.

  var snowPanel = document.getElementById('wb-snow');
  var snowList = document.getElementById('wb-snow-list');
  var snowCount = document.getElementById('wb-snow-count');
  var snowSaver = { chain: Promise.resolve(), failed: false, el: snowPanel };
  var snowPending = 0;
  var lastSnow = null;

  function snowWho(u) {
    if (!u.updated_by) return '';
    var m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/.exec(u.updated_at || '');
    var when = m ? new Date(Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5])) : null;
    return 'Last changed by ' + u.updated_by + (when ? ', ' + when.toLocaleString([], { weekday: 'short', hour: 'numeric', minute: '2-digit' }) : '');
  }

  function drawSnow(snow) {
    snowPanel.hidden = !snow;
    lastSnow = snow;
    if (!snow) return;
    var groups = snow.groups || [];
    var labels = { ready: snow.ready_label || 'Winter ops ready', broken: snow.broken_label || 'Broken' };
    snowList.textContent = '';
    if (!groups.length) snowList.appendChild(el('div', 'wb-side-empty', 'No units on the list yet.'));
    groups.forEach(function (grp) {
      var box = el('div', 'wb-snow-group');
      box.style.setProperty('--cols', grp.gear.length);
      var head = el('div', 'wb-snow-row wb-snow-head');
      head.appendChild(el('span', 'wb-snow-gtitle', grp.title));
      grp.gear.forEach(function (g) { head.appendChild(el('span', 'wb-snow-col', g.label)); });
      head.appendChild(el('span', 'wb-snow-col wb-snow-col-ready', labels.ready));
      head.appendChild(el('span', 'wb-snow-col wb-snow-col-broken', labels.broken));
      box.appendChild(head);
      grp.units.forEach(function (u) {
        box.appendChild(snowRow(u, grp, labels));
      });
      snowList.appendChild(box);
    });
    drawCount();
  }

  // Header count: how many units are marked Winter ops ready, and broken.
  function drawCount() {
    if (!lastSnow) return;
    var total = 0, ready = 0, broken = 0;
    (lastSnow.groups || []).forEach(function (grp) {
      grp.units.forEach(function (u) { total++; if (u.ready) ready++; if (u.broken) broken++; });
    });
    snowCount.textContent = total ? ready + '/' + total + ' ready' + (broken ? ' · ' + broken + ' broken' : '') : '';
    snowCount.title = ready + ' of ' + total + ' units marked ' + (lastSnow.ready_label || 'Winter ops ready').toLowerCase()
      + (broken ? ', ' + broken + ' broken' : '');
  }

  function snowRow(u, grp, labels) {
    var row = el('div', 'wb-snow-row');
    row.title = snowWho(u);
    var name = el('a', 'wb-snow-unit');
    name.href = unitUrl(u.id);
    name.appendChild(el('strong', '', u.number));
    if (u.status === 'out_of_service') name.appendChild(el('span', 'wb-snow-flag oos', 'OOS'));
    else if (u.open_jobs) name.appendChild(el('span', 'wb-snow-flag', u.open_jobs === 1 ? '1 job' : u.open_jobs + ' jobs'));
    if (u.common_name) name.appendChild(el('span', 'wb-snow-name', u.common_name));
    row.appendChild(name);
    grp.gear.forEach(function (g) {
      var on = u.gear.indexOf(g.key) >= 0;
      var b = el('button', 'wb-snow-tick', '');
      b.type = 'button';
      b.setAttribute('aria-label', u.number + ' ' + g.label);
      b.disabled = !canEdit;
      showTick(b, on);
      b.addEventListener('click', function () { setGear(u, g.key, u.gear.indexOf(g.key) < 0, b); });
      row.appendChild(b);
    });
    var r = el('button', 'wb-snow-tick wb-snow-ready', '');
    r.type = 'button';
    r.setAttribute('aria-label', u.number + ' ' + labels.ready);
    r.title = labels.ready;
    r.disabled = !canEdit;
    showTick(r, !!u.ready);
    var x = el('button', 'wb-snow-tick wb-snow-broken', '');
    x.type = 'button';
    x.setAttribute('aria-label', u.number + ' ' + labels.broken);
    x.title = labels.broken + ': not ready, and can\'t be made ready';
    x.disabled = !canEdit;
    showTick(x, !!u.broken, '✕');
    function drawFlags() {
      showTick(r, !!u.ready);
      showTick(x, !!u.broken, '✕');
      row.classList.toggle('is-ready', !!u.ready);
      row.classList.toggle('is-broken', !!u.broken);
      drawCount();
    }
    r.addEventListener('click', function () { setFlag(u, 'ready', !u.ready, drawFlags); });
    x.addEventListener('click', function () { setFlag(u, 'broken', !u.broken, drawFlags); });
    row.appendChild(r);
    row.appendChild(x);
    row.classList.toggle('is-ready', !!u.ready);
    row.classList.toggle('is-broken', !!u.broken);
    return row;
  }

  // Ready or Broken. Turning one on turns the other off, here and on the server.
  function setFlag(u, flag, on, redraw) {
    var before = { ready: !!u.ready, broken: !!u.broken };
    u[flag] = on;
    if (on) u[flag === 'ready' ? 'broken' : 'ready'] = false;
    redraw();   // show it at once; the save follows
    var body = {};
    body[flag] = on;
    snowPending++;
    WB.enqueue(snowSaver, function () {
      return WB.withRetry(snowSaver, function () { return WB.api('PATCH', URLS.snow + '/' + u.id, body); })
        .then(function (data) {
          if (data.unit) {
            u.ready = !!data.unit.ready; u.broken = !!data.unit.broken;
            u.updated_by = data.unit.updated_by; u.updated_at = data.unit.updated_at;
            redraw();
          }
        })
        .catch(function () { u.ready = before.ready; u.broken = before.broken; redraw(); })
        .then(function () { snowPending--; });
    });
  }

  function showTick(b, on, mark) {
    b.classList.toggle('on', on);
    b.textContent = on ? (mark || '✓') : '';
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
  }

  function setGear(u, key, on, b) {
    function apply(state) {
      var i = u.gear.indexOf(key);
      if (state && i < 0) u.gear.push(key);
      if (!state && i >= 0) u.gear.splice(i, 1);
      showTick(b, state);
    }
    apply(on);   // show it at once; the save follows
    snowPending++;
    WB.enqueue(snowSaver, function () {
      return WB.withRetry(snowSaver, function () { return WB.api('PATCH', URLS.snow + '/' + u.id, { gear: key, on: on }); })
        .then(function (data) { if (data.unit) { u.updated_by = data.unit.updated_by; u.updated_at = data.unit.updated_at; } })
        .catch(function () { apply(!on); })
        .then(function () { snowPending--; });
    });
  }

  // Live updates (board.js): wait while a note is being written or the
  // tag-out search is open; otherwise redraw both panels from the server.
  WB.addBusyCheck(function () {
    if (picker || WBSketch.isOpen() || snowPending) return true;
    var a = document.activeElement;
    if (a && shopList.contains(a) && a.tagName === 'TEXTAREA') return true;
    // Mid-edit, a Done armed, or a save not yet sent.
    return !!shopList.querySelector('.wb-editing, .wb-confirm') || pendingShop();
  });
  function pendingShop() { return liveNotes.some(function (n) { return n.timer || Object.keys(n.pending).length; }); }
  WB.hooks.onRefresh = function (data) {
    users = data.users || users;
    drawOos(data.oos || []);
    drawSnow(data.snow);
    drawShop(data.shop_notes || []);
  };

  WB.hooks.onLoad = function (data) {
    forTags = data.shop_for || [];
    users = data.users || [];
    drawOos(data.oos || []);
    drawSnow(data.snow);
    drawShop(data.shop_notes || []);
  };
  // "Down 3 days" ticks over at midnight.
  setInterval(function () { drawOos(oosUnits); }, 600000);
})();
