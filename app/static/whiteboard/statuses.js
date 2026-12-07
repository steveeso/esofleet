/* Whiteboard status admin. Live saving, no Save buttons; Remove has Undo. */
(function () {
  'use strict';
  var API = window.WS.api, PALETTE = window.WS.palette;
  var listEl = document.getElementById('ws-list');
  var addBtn = document.getElementById('ws-add');
  var popEl = document.getElementById('ws-pop');
  var toastEl = document.getElementById('wb-toast');
  var savingEl = document.getElementById('ws-saving');
  var statuses = [], rowsById = {}, inFlight = 0, toastTimer = null, popFor = null;

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  function call(method, url, body) {
    inFlight++; saving();
    return fetch(url, {
      method: method, credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'fetch' },
      body: body ? JSON.stringify(body) : undefined
    }).then(function (resp) {
      return resp.json().catch(function () { return {}; }).then(function (data) {
        inFlight--; saving();
        if (!resp.ok) { throw new Error(data.error || "That didn't save. Check the connection."); }
        return data;
      });
    }, function () {
      inFlight--; saving(true);
      throw new Error("No connection. That change didn't save.");
    });
  }
  function saving(bad) {
    if (bad) { savingEl.textContent = 'Not saved'; savingEl.className = 'wb-saving bad'; }
    else if (inFlight) { savingEl.textContent = 'Saving…'; savingEl.className = 'wb-saving'; }
    else { savingEl.textContent = 'Saved'; savingEl.className = 'wb-saving ok'; }
  }
  function fail(err) { showToast(err.message); load(); }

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
    toastTimer = setTimeout(function () { toastEl.hidden = true; }, actionLabel ? 8000 : 5000);
  }

  // ---------- drawing ------------------------------------------------------

  function plural(n, one, many) { return n + ' ' + (n === 1 ? one : many); }

  function makeRow(s) {
    var r = { id: s.id, el: el('li', 'ws-row') };
    var move = el('div', 'ws-move');
    r.up = el('button', 'ws-arrow', '▲'); r.up.type = 'button'; r.up.setAttribute('aria-label', 'Move up');
    r.down = el('button', 'ws-arrow', '▼'); r.down.type = 'button'; r.down.setAttribute('aria-label', 'Move down');
    move.appendChild(r.up); move.appendChild(r.down);

    r.swatch = el('button', 'ws-swatch'); r.swatch.type = 'button'; r.swatch.setAttribute('aria-label', 'Colour');
    r.name = el('input', 'ws-name'); r.name.type = 'text'; r.name.maxLength = 40; r.name.setAttribute('aria-label', 'Status name');

    var opts = el('div', 'ws-opts');
    var defLabel = el('label', 'ws-opt');
    r.def = el('input'); r.def.type = 'radio'; r.def.name = 'ws-default';
    defLabel.appendChild(r.def); defLabel.appendChild(document.createTextNode(' New jobs start here'));
    var etaLabel = el('label', 'ws-opt');
    r.eta = el('input'); r.eta.type = 'checkbox';
    etaLabel.appendChild(r.eta); etaLabel.appendChild(document.createTextNode(' Asks for a Parts ETA'));
    opts.appendChild(defLabel); opts.appendChild(etaLabel);

    var look = el('div', 'ws-look');
    r.chipBoard = el('span', 'ws-chip-board');
    r.chipTv = el('span', 'ws-chip-tv');
    look.appendChild(r.chipBoard); look.appendChild(r.chipTv);

    r.count = el('span', 'ws-count');
    r.remove = el('button', 'ws-remove', 'Remove'); r.remove.type = 'button';
    r.confirm = el('div', 'ws-confirm'); r.confirm.hidden = true;

    [move, r.swatch, r.name, look, opts, r.count, r.remove, r.confirm].forEach(function (c) { r.el.appendChild(c); });

    r.up.addEventListener('click', function () { moveBy(r.id, -1); });
    r.down.addEventListener('click', function () { moveBy(r.id, 1); });
    r.swatch.addEventListener('click', function () { openColours(r); });
    r.name.addEventListener('input', function () {
      clearTimeout(r.timer);
      drawChips(r, Object.assign({}, current(r.id), { name: r.name.value }));
      r.timer = setTimeout(function () { saveName(r); }, 800);
    });
    r.name.addEventListener('blur', function () { if (r.timer) saveName(r); });
    r.name.addEventListener('keydown', function (e) { if (e.key === 'Enter') r.name.blur(); });
    r.def.addEventListener('change', function () { if (r.def.checked) patch(r.id, { is_default: true }); });
    r.eta.addEventListener('change', function () { patch(r.id, { asks_parts_eta: r.eta.checked }); });
    r.remove.addEventListener('click', function () { startRemove(r); });
    return r;
  }

  function current(id) { return statuses.filter(function (s) { return s.id === id; })[0]; }

  function drawChips(r, s) {
    var name = s.name || '(no name)';
    r.swatch.style.setProperty('--chip', s.color);
    r.chipBoard.style.setProperty('--chip', s.color);
    r.chipTv.style.setProperty('--chip', s.color);
    r.chipBoard.textContent = name;
    r.chipTv.textContent = name;
    r.chipBoard.title = 'How it looks on the board';
    r.chipTv.title = 'How it looks on the TV';
  }

  function draw() {
    var seen = {}, focused = document.activeElement;
    var loading = listEl.querySelector('.ws-empty');
    if (loading) listEl.removeChild(loading);
    statuses.forEach(function (s, i) {
      var r = rowsById[s.id] || (rowsById[s.id] = makeRow(s));
      seen[s.id] = true;
      if (document.activeElement !== r.name && !r.timer) { r.name.value = s.name; r.name.classList.remove('ws-bad'); }
      r.def.checked = !!s.is_default;
      r.eta.checked = !!s.asks_parts_eta;
      r.up.disabled = i === 0;
      r.down.disabled = i === statuses.length - 1;
      r.count.textContent = plural(s.open_jobs, 'open job', 'open jobs');
      r.remove.disabled = statuses.length < 2;
      r.remove.title = statuses.length < 2 ? 'The board needs at least one status' : '';
      drawChips(r, document.activeElement === r.name ? Object.assign({}, s, { name: r.name.value }) : s);
      // Only move rows that are out of place: moving one takes the cursor
      // out of its name box mid-typing.
      if (listEl.children[i] !== r.el) listEl.insertBefore(r.el, listEl.children[i] || null);
    });
    Object.keys(rowsById).forEach(function (id) {
      if (!seen[id]) { if (rowsById[id].el.parentNode) listEl.removeChild(rowsById[id].el); delete rowsById[id]; }
    });
    if (focused && focused !== document.activeElement && listEl.contains(focused)) focused.focus();
  }

  function take(data) { statuses = data.statuses; draw(); return data; }
  function load() { return call('GET', API).then(take).catch(function (e) { showToast(e.message); }); }

  // ---------- changes ------------------------------------------------------

  function patch(id, body) {
    return call('PATCH', API + '/' + id, body).then(take).catch(fail);
  }

  function saveName(r) {
    clearTimeout(r.timer); r.timer = null;
    var s = current(r.id), v = r.name.value.trim();
    if (!s || v === s.name) return;
    if (!v) { r.name.classList.add('ws-bad'); showToast('A status needs a name.'); return; }
    call('PATCH', API + '/' + r.id, { name: v }).then(function (data) {
      r.name.classList.remove('ws-bad'); take(data);
    }).catch(function (e) { r.name.classList.add('ws-bad'); showToast(e.message); });
  }

  function moveBy(id, delta) {
    var ids = statuses.map(function (s) { return s.id; });
    var i = ids.indexOf(id), j = i + delta;
    if (i < 0 || j < 0 || j >= ids.length) return;
    ids.splice(i, 1); ids.splice(j, 0, id);
    // Show it straight away; the server's answer follows.
    statuses = ids.map(function (x) { return current(x); });
    draw();
    var btn = rowsById[id] && (delta < 0 ? rowsById[id].up : rowsById[id].down);
    if (btn && !btn.disabled) btn.focus();
    call('POST', API + '/order', { ids: ids }).then(take).catch(fail);
  }

  addBtn.addEventListener('click', function () {
    call('POST', API, {}).then(function (data) {
      take(data);
      var r = rowsById[data.created];
      if (r) { r.name.focus(); r.name.select(); r.el.scrollIntoView({ block: 'center' }); }
    }).catch(fail);
  });

  // ---------- colours ------------------------------------------------------

  function closePop() { popEl.hidden = true; popEl.textContent = ''; popFor = null; }
  function openColours(r) {
    if (popFor === r) { closePop(); return; }
    closePop();
    popFor = r;
    var s = current(r.id);
    var grid = el('div', 'ws-swatches');
    PALETTE.forEach(function (c) {
      var b = el('button', 'ws-swatch-pick'); b.type = 'button';
      b.style.setProperty('--chip', c);
      b.setAttribute('aria-label', c);
      if (s && s.color.toUpperCase() === c.toUpperCase()) b.classList.add('ws-picked');
      b.addEventListener('click', function () { closePop(); setColour(r, c); });
      grid.appendChild(b);
    });
    popEl.appendChild(grid);
    var custom = el('label', 'ws-custom', 'Other colour ');
    var input = el('input'); input.type = 'color'; input.value = s ? s.color : '#4B5563';
    input.addEventListener('change', function () { closePop(); setColour(r, input.value); });
    custom.appendChild(input);
    popEl.appendChild(custom);
    var rect = r.swatch.getBoundingClientRect();
    popEl.style.left = (rect.left + window.scrollX) + 'px';
    popEl.style.top = (rect.bottom + window.scrollY + 6) + 'px';
    popEl.hidden = false;
  }
  function setColour(r, c) {
    var s = current(r.id);
    if (s) { s.color = c; drawChips(r, s); }
    patch(r.id, { color: c });
  }
  document.addEventListener('pointerdown', function (e) {
    if (popFor && !popEl.contains(e.target) && e.target !== popFor.swatch) closePop();
  });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') closePop(); });

  // ---------- remove + undo --------------------------------------------------

  function startRemove(r) {
    var s = current(r.id);
    if (!s) return;
    var others = statuses.filter(function (o) { return o.id !== s.id; });
    var fallback = others.filter(function (o) { return o.is_default; })[0] || others[0];
    if (!s.open_jobs) { remove(s, fallback.id); return; }
    // Its jobs have to go somewhere: ask where (that's a choice, not an "are you sure").
    r.confirm.textContent = '';
    r.confirm.appendChild(document.createTextNode('Move its ' + plural(s.open_jobs, 'open job', 'open jobs') + ' to '));
    var pick = el('select');
    others.forEach(function (o) {
      var opt = el('option', '', o.name); opt.value = o.id;
      if (o === fallback) opt.selected = true;
      pick.appendChild(opt);
    });
    var go = el('button', 'ws-remove-go', 'Move and remove'); go.type = 'button';
    var cancel = el('button', 'ws-cancel', 'Keep it'); cancel.type = 'button';
    go.addEventListener('click', function () { r.confirm.hidden = true; remove(s, parseInt(pick.value, 10)); });
    cancel.addEventListener('click', function () { r.confirm.hidden = true; });
    r.confirm.appendChild(pick); r.confirm.appendChild(go); r.confirm.appendChild(cancel);
    r.confirm.hidden = false;
    pick.focus();
  }

  function remove(s, moveTo) {
    call('DELETE', API + '/' + s.id, { move_to: moveTo }).then(function (data) {
      take(data);
      var gone = data.removed, to = current(gone.move_to);
      var text = 'Removed "' + gone.status.name + '".' +
        (s.open_jobs ? ' Its ' + plural(s.open_jobs, 'job', 'jobs') + ' moved to ' + (to ? to.name : 'another status') + '.' : '');
      showToast(text, 'Undo', function () {
        call('POST', API + '/restore', gone).then(take).catch(fail);
      });
    }).catch(fail);
  }

  load();
})();
