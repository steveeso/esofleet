/*
 * Shared search matching for every client-side filter box.
 *
 * Part numbers get written with and without separators depending on the
 * vendor ("BD103-SS" vs "BD103SS", "930 M" vs "930M"), so a search should
 * treat those as the same thing. Stored values are left exactly as typed
 * (dashes are kept for readability) -- only the *comparison* ignores
 * separators: anything that isn't a letter or digit is dropped from both
 * the query and the text before comparing ("folding").
 *
 * data-search attributes join their fields with "|" so a folded query can
 * never match across two fields (unit numbers "12" and "34" must not match
 * a search for "1234").
 */
(function() {
  var KEEP = /[\p{L}\p{N}]/u;

  function fold(text) {
    return String(text || '').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '');
  }

  function foldedSegments(haystack) {
    return String(haystack || '').split('|').map(fold);
  }

  // Cache folded segments per haystack string -- rows are re-tested on every
  // keystroke but their text rarely changes.
  var cache = Object.create(null);

  function matches(haystack, query) {
    haystack = String(haystack || '').toLowerCase();
    query = String(query || '').trim().toLowerCase();
    if (!query) return true;
    if (haystack.indexOf(query) !== -1) return true;
    var q = fold(query);
    if (!q) return false;
    var segments = cache[haystack] || (cache[haystack] = foldedSegments(haystack));
    for (var i = 0; i < segments.length; i++) {
      if (segments[i].indexOf(q) !== -1) return true;
    }
    return false;
  }

  // [start, end) ranges in `original` matched by `query`, either literally
  // or ignoring separators. A folded match maps back to the original text so
  // "BD103SS" highlights all of "BD103-SS", dash included.
  function matchRanges(original, query) {
    var ranges = [];
    var lower = original.toLowerCase();
    query = String(query || '').trim().toLowerCase();
    if (!query) return ranges;

    var idx = lower.indexOf(query);
    while (idx !== -1) {
      ranges.push([idx, idx + query.length]);
      idx = lower.indexOf(query, idx + query.length);
    }

    var q = fold(query);
    if (!q) return ranges;
    var folded = '';
    var map = [];  // map[i] = index in `original` of folded[i]
    for (var i = 0; i < original.length; i++) {
      var ch = original.charAt(i);
      if (KEEP.test(ch)) {
        var lc = ch.toLowerCase();
        for (var k = 0; k < lc.length; k++) { folded += lc.charAt(k); map.push(i); }
      }
    }
    idx = folded.indexOf(q);
    while (idx !== -1) {
      ranges.push([map[idx], map[idx + q.length - 1] + 1]);
      idx = folded.indexOf(q, idx + q.length);
    }
    return ranges;
  }

  // Wrap matches in <mark>. `queries` is a string or an array of strings;
  // overlapping ranges are merged so nothing gets nested <mark>s.
  function highlight(el, queries) {
    if (el.dataset.original === undefined) {
      el.dataset.original = el.textContent;
    }
    var original = el.dataset.original;
    if (!Array.isArray(queries)) queries = [queries];
    var ranges = [];
    queries.filter(Boolean).forEach(function(query) {
      ranges = ranges.concat(matchRanges(original, query));
    });
    if (!ranges.length) {
      el.textContent = original;
      return;
    }
    ranges.sort(function(a, b) { return a[0] - b[0]; });
    var merged = [ranges[0]];
    ranges.slice(1).forEach(function(r) {
      var last = merged[merged.length - 1];
      if (r[0] <= last[1]) {
        last[1] = Math.max(last[1], r[1]);
      } else {
        merged.push(r);
      }
    });
    el.textContent = '';
    var pos = 0;
    merged.forEach(function(r) {
      el.appendChild(document.createTextNode(original.slice(pos, r[0])));
      var mark = document.createElement('mark');
      mark.textContent = original.slice(r[0], r[1]);
      el.appendChild(mark);
      pos = r[1];
    });
    el.appendChild(document.createTextNode(original.slice(pos)));
  }

  window.EsoSearch = { fold: fold, matches: matches, highlight: highlight };

  /*
   * Near-duplicate part number warning. Any <input data-part-check="URL">
   * asks the server (catalog.part_number_check) whether what's being typed
   * is already in the catalog once dashes/spaces are ignored, and shows an
   * amber heads-up under the field. It never blocks saving.
   */
  function setupPartCheck(input) {
    var timer = null;
    var lastKey = null;
    var box = document.createElement('div');
    box.className = 'dup-warning';
    box.hidden = true;
    var field = input.closest('.field');
    if (field) {
      field.appendChild(box);
    } else {
      var form = input.closest('form') || input;
      form.parentNode.insertBefore(box, form.nextSibling);
    }
    var initialKey = fold(input.value);

    function render(data) {
      box.textContent = '';
      if (!data.matches.length) { box.hidden = true; return; }
      var intro = document.createElement('div');
      intro.textContent = 'Looks like a part number already in the catalog (ignoring dashes/spaces):';
      box.appendChild(intro);
      var list = document.createElement('ul');
      data.matches.forEach(function(m) {
        var li = document.createElement('li');
        if (m.same_item) {
          li.textContent = m.text;
        } else {
          var a = document.createElement('a');
          a.href = m.url;
          a.target = '_blank';
          a.rel = 'noopener';
          a.textContent = m.text;
          li.appendChild(a);
        }
        list.appendChild(li);
      });
      if (data.more) {
        var li = document.createElement('li');
        li.textContent = '…and ' + data.more + ' more';
        list.appendChild(li);
      }
      box.appendChild(list);
      box.hidden = false;
    }

    function check() {
      var key = fold(input.value);
      // Unchanged from what was loaded (editing an existing value): nothing
      // new is being introduced, so don't nag about it.
      if (!key || key === initialKey) { lastKey = key; box.hidden = true; return; }
      if (key === lastKey) return;
      lastKey = key;
      var url = new URL(input.dataset.partCheck, window.location.href);
      url.searchParams.set('value', input.value);
      fetch(url.toString(), { credentials: 'same-origin', headers: { 'Accept': 'application/json' } })
        .then(function(r) { return r.ok ? r.json() : null; })
        .then(function(data) {
          if (data && fold(input.value) === key) render(data);
        })
        .catch(function() { /* a failed check just means no warning */ });
    }

    input.addEventListener('input', function() {
      clearTimeout(timer);
      timer = setTimeout(check, 300);
    });
    input.addEventListener('blur', function() { clearTimeout(timer); check(); });
  }

  document.addEventListener('DOMContentLoaded', function() {
    document.querySelectorAll('input[data-part-check]').forEach(setupPartCheck);
  });
})();
