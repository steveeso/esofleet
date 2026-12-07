/* Live search for the pages whose search runs on the server (Equipment,
   Suppliers, Finished jobs): typing re-runs the search a moment after you
   pause, with no Enter or Search button needed.

   Mark the <form data-live-search> that holds an <input name="q">, and mark
   each part of the page that depends on the results with
   data-live-region="some-name" (same name in the page and in the server's
   reply). After every search those regions are swapped for the fresh ones
   and a "live-search:updated" event fires on document, so a page can
   re-attach anything it had bound to elements inside a region.

   The server does the searching -- the same query as pressing Enter -- so
   results are identical to a full page load (including fields that aren't
   shown on screen, like tags). Anything unexpected (signed out, server
   error) falls back to an ordinary form submit. Without JavaScript the
   form still works the old way. */
(function () {
  var DELAY = 200;

  document.querySelectorAll('form[data-live-search]').forEach(function (form) {
    var input = form.querySelector('input[name="q"]');
    if (!input) return;

    // Typing does the searching now; keep the button only for no-JS browsers.
    var submit = form.querySelector('button[type="submit"]');
    if (submit) submit.style.display = 'none';   // not `hidden`: .btn's display would override it

    var timer = null;
    var latest = 0;
    var inFlight = null;

    function targetUrl() {
      // Start from the current address so things the form doesn't carry
      // (the Equipment table's sort column/direction) are kept.
      var url = new URL(window.location.href);
      Array.prototype.forEach.call(form.elements, function (el) {
        if (!el.name || el.type === 'submit' || el.type === 'button') return;
        if (el.value) url.searchParams.set(el.name, el.value);
        else url.searchParams.delete(el.name);
      });
      return url;
    }

    function refresh() {
      var url = targetUrl();
      var mine = ++latest;
      if (inFlight) inFlight.abort();
      inFlight = new AbortController();

      fetch(url.href, { credentials: 'same-origin', signal: inFlight.signal })
        .then(function (res) {
          // A redirect elsewhere means the session ended; let a real
          // submit take the user to the login page.
          if (!res.ok || new URL(res.url).pathname !== url.pathname) throw new Error('unexpected reply');
          return res.text();
        })
        .then(function (html) {
          if (mine !== latest) return;   // a newer keystroke already took over
          var doc = new DOMParser().parseFromString(html, 'text/html');
          document.querySelectorAll('[data-live-region]').forEach(function (old) {
            var fresh = doc.querySelector('[data-live-region="' + old.getAttribute('data-live-region') + '"]');
            if (fresh) old.replaceWith(fresh);
          });
          window.history.replaceState(null, '', url.pathname + url.search + url.hash);
          document.dispatchEvent(new CustomEvent('live-search:updated'));
        })
        .catch(function (err) {
          if (err && err.name === 'AbortError') return;
          form.submit();
        });
    }

    input.addEventListener('input', function () {
      clearTimeout(timer);
      timer = setTimeout(refresh, DELAY);
    });

    // Enter: search right now (no page reload) instead of waiting out the pause.
    form.addEventListener('submit', function (e) {
      e.preventDefault();
      clearTimeout(timer);
      refresh();
    });
  });
})();
