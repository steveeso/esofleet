/* Rapid meter entry (the Meters page): unit, Tab, reading, Enter, repeat.

   Every unit is already in the page, so the match shows as you type. On
   Enter the fields clear straight away, before the server answers, so the
   first digits of the next unit are never lost. If the server refuses or
   questions the reading, the entry is put back to be fixed or confirmed. */
(function () {
  var form = document.getElementById('meter-entry');
  var unitInput = document.getElementById('meter-unit');
  var readingInput = document.getElementById('meter-reading');
  var dateInput = document.getElementById('meter-date');
  var dateHint = document.getElementById('meter-date-hint');
  var typeLabel = document.getElementById('meter-type');
  var saveButton = document.getElementById('meter-save');
  var matchBox = document.getElementById('meter-match');
  var statusBox = document.getElementById('meter-status');
  var savedPanel = document.getElementById('meter-saved');
  var savedRows = document.getElementById('meter-saved-rows');
  var units = JSON.parse(document.getElementById('meter-units').textContent);

  var saving = false;
  var questioned = null;    // the exact entry the server asked about
  var dateTouched = false;

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  }

  function number(n) { return n.toLocaleString('en-CA'); }

  function setStatus(kind, text) {
    statusBox.className = 'meter-entry-status' + (kind ? ' is-' + kind : '');
    statusBox.textContent = text;
  }

  /* ---- Date: yesterday by this device's clock, until someone changes it ---- */

  function isoDay(offset) {
    var d = new Date();
    d.setDate(d.getDate() + offset);
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
  }

  function refreshDate() {
    if (!dateTouched) dateInput.value = isoDay(-1);
    var value = dateInput.value;
    var parts = value.split('-');
    dateHint.textContent = !value ? '' : value === isoDay(-1) ? 'Yesterday' : value === isoDay(0) ? 'Today' :
      new Date(+parts[0], parts[1] - 1, +parts[2]).toLocaleDateString('en-CA', { weekday: 'long' });
  }

  dateInput.addEventListener('input', function () { dateTouched = true; refreshDate(); });
  // A tab left open since another day still starts on yesterday.
  window.addEventListener('focus', refreshDate);

  /* ---- Finding the unit ---- */

  function bare(s) { return s.toLowerCase().replace(/^0+(?=.)/, ''); }

  // Only a whole unit number (leading zeros optional) or a whole common name
  // counts as a match, so a half-typed number can't land on the wrong unit.
  function findUnit(typed) {
    var text = typed.trim().toLowerCase();
    if (!text) return null;
    var tests = [
      function (u) { return u.unit.toLowerCase() === text; },
      function (u) { return bare(u.unit) === bare(text); },
      function (u) { return u.common_name.toLowerCase() === text; }
    ];
    for (var i = 0; i < tests.length; i++) {
      var found = units.filter(tests[i]);
      if (found.length) return found.length === 1 ? found[0] : null;
    }
    return null;
  }

  function suggestions(typed) {
    var text = typed.trim().toLowerCase();
    if (!text) return [];
    return units.filter(function (u) {
      return u.unit.toLowerCase().indexOf(text) === 0 || bare(u.unit).indexOf(bare(text)) === 0 ||
        (/[a-z]/.test(text) && (u.common_name + ' ' + u.name).toLowerCase().indexOf(text) !== -1);
    }).slice(0, 8);
  }

  function label(u) { return u.common_name ? u.common_name + ', ' + u.name : u.name; }

  function showMatch() {
    var unit = findUnit(unitInput.value);
    matchBox.textContent = '';
    typeLabel.textContent = unit ? '(' + unit.meter_type + ')' : '';
    if (unit) {
      matchBox.appendChild(el('strong', '', unit.unit));
      matchBox.appendChild(el('span', '', label(unit) + (unit.retired ? ' (retired)' : '')));
      matchBox.appendChild(el('span', 'meter-entry-last', unit.last
        ? 'Last: ' + number(unit.last) + ' ' + unit.meter_type + ' on ' + unit.last_date.slice(0, 10)
        : 'No reading yet'));
      return;
    }
    if (!unitInput.value.trim()) return;
    var options = suggestions(unitInput.value);
    if (!options.length) {
      matchBox.appendChild(el('span', 'meter-entry-none', 'No unit ' + unitInput.value.trim()));
      return;
    }
    options.forEach(function (u) {
      var button = el('button', 'btn btn-sm', u.unit + ' ' + label(u));
      button.type = 'button';
      button.tabIndex = -1;   // Tab from the unit always goes to the reading
      button.addEventListener('click', function () {
        unitInput.value = u.unit;
        showMatch();
        readingInput.focus();
      });
      matchBox.appendChild(button);
    });
  }

  /* ---- Saving ---- */

  function entryKey(entry) { return [entry.unit.id, entry.reading, entry.date].join('|'); }

  function clearQuestion() {
    questioned = null;
    saveButton.textContent = 'Save';
  }

  function edited() {
    if (questioned) { clearQuestion(); setStatus('', ''); }
  }

  function send(url, body) {
    return fetch(url, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {})
    }).then(function (res) {
      return res.json().catch(function () { throw new Error('unexpected reply'); });
    });
  }

  function putBack(entry, field) {
    unitInput.value = entry.unit.unit;
    readingInput.value = entry.reading;
    dateInput.value = entry.date;
    refreshDate();
    showMatch();
    var input = { unit: unitInput, date: dateInput }[field] || readingInput;
    input.focus();
    if (input.select) input.select();
  }

  function keepFresh(unit) {
    units = units.map(function (u) { return u.id === unit.id ? unit : u; });
    showMatch();
  }

  function addRow(result) {
    var unit = result.unit;
    var row = el('tr');
    var unitCell = el('td');
    var link = el('a', '', unit.unit);
    link.href = unit.url;
    unitCell.appendChild(link);
    unitCell.appendChild(document.createTextNode(' ' + label(unit)));
    row.appendChild(unitCell);
    row.appendChild(el('td', 'mono', number(result.reading) + ' ' + unit.meter_type));
    var change = result.previous ? result.reading - result.previous : null;
    row.appendChild(el('td', 'mono', change === null ? 'First reading' : (change > 0 ? '+' : '') + number(change)));
    row.appendChild(el('td', 'mono', result.recorded_at));
    var actions = el('td');
    if (form.dataset.canUndo) {
      var undo = el('button', 'btn btn-sm', 'Undo');
      undo.type = 'button';
      undo.addEventListener('click', function () {
        undo.disabled = true;
        send(form.dataset.saveUrl + result.id + '/undo').then(function (reply) {
          if (!reply.ok) throw new Error(reply.error);
          row.remove();
          savedPanel.hidden = !savedRows.children.length;
          keepFresh(reply.unit);
          setStatus('', 'Removed ' + number(result.reading) + ' from unit ' + unit.unit + '.');
          unitInput.focus();
        }).catch(function () {
          undo.disabled = false;
          setStatus('error', "Couldn't undo that. Remove it from the unit's meter history instead.");
        });
      });
      actions.appendChild(undo);
    }
    row.appendChild(actions);
    savedRows.insertBefore(row, savedRows.firstChild);
    savedPanel.hidden = false;
  }

  function saved(result) {
    keepFresh(result.unit);
    addRow(result);
    var text = 'Saved unit ' + result.unit.unit + ': ' + number(result.reading) + ' ' + result.unit.meter_type + '.';
    // An older reading goes in the history without replacing a newer one.
    if (result.unit.last_date.slice(0, 10) > result.recorded_at) {
      text += ' Its current meter stays at ' + number(result.unit.last) + ' from ' + result.unit.last_date.slice(0, 10) + '.';
    }
    setStatus('ok', text);
  }

  function submit() {
    if (saving) {
      setStatus('', 'Still saving the last one. Press Enter again in a moment.');
      return;
    }
    var unit = findUnit(unitInput.value);
    if (!unit) {
      setStatus('error', unitInput.value.trim()
        ? 'Unit ' + unitInput.value.trim() + " isn't in EsoFleet. Check the number."
        : 'Type a unit number first.');
      unitInput.focus();
      unitInput.select();
      return;
    }
    if (!readingInput.value.trim()) {
      readingInput.focus();
      return;
    }

    var entry = { unit: unit, reading: readingInput.value.trim(), date: dateInput.value };
    var confirmed = questioned === entryKey(entry);
    clearQuestion();
    saving = true;
    setStatus('', 'Saving unit ' + unit.unit + '…');
    unitInput.value = '';
    readingInput.value = '';
    showMatch();
    unitInput.focus();

    send(form.dataset.saveUrl, {
      equipment_id: unit.id, reading: entry.reading, recorded_at: entry.date, confirm: confirmed
    }).then(function (result) {
      saving = false;
      if (result.ok) {
        saved(result);
      } else if (result.warnings) {
        putBack(entry, result.field);
        questioned = entryKey(entry);
        saveButton.textContent = 'Save anyway';
        setStatus('warn', 'Not saved yet. ' + result.warnings.join(' ') + ' Fix it, or press Enter again to save it anyway.');
      } else {
        putBack(entry, result.field);
        setStatus('error', 'Not saved. ' + result.error);
      }
    }).catch(function () {
      saving = false;
      putBack(entry);
      setStatus('error', "Not saved: couldn't reach EsoFleet. Press Enter to try again.");
    });
  }

  unitInput.addEventListener('input', function () { edited(); showMatch(); });
  readingInput.addEventListener('input', edited);
  dateInput.addEventListener('input', edited);

  form.addEventListener('submit', function (e) { e.preventDefault(); submit(); });
  form.addEventListener('keydown', function (e) {
    // Holding Enter down must not answer the "save it anyway?" question.
    if (e.key === 'Enter' && e.repeat) e.preventDefault();
  });

  refreshDate();
  showMatch();
})();
