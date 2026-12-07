/* Sketch pad for Whiteboard notes: quick hand-drawn diagrams.
   A sketch is kept as pen strokes (see app/sketch.py), so it's sharp at any
   size and can be opened again and added to.

   WBSketch.thumb(sketch, onOpen)  -> a small picture of it; tap to open
   WBSketch.open({sketch, readOnly, onChange, onClose, onDelete})
   WBSketch.render(canvas, sketch)  -> draw it into a canvas, fitted
   WBSketch.isOpen()               -> true while the pad is up (live updates wait) */
(function () {
  'use strict';

  var INKS = [
    ['#1B2430', 'Black'], ['#DC2626', 'Red'], ['#2563EB', 'Blue'], ['#059669', 'Green'], ['#D97706', 'Orange']
  ];
  var SIZES = [[4, 'Fine'], [9, 'Medium'], [18, 'Thick']];
  var ERASER = 40;
  var GRID = 50;            // graph-line spacing, in drawing units
  var SAVE_DELAY = 700;
  var current = null;       // the open pad, if any

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  function hasInk(sketch) {
    return !!(sketch && sketch.s && sketch.s.some(function (s) { return !s.e; }));
  }

  // ---------- drawing --------------------------------------------------------

  function strokePath(ctx, p, k) {
    ctx.beginPath();
    if (p.length <= 2) {   // a dot
      ctx.arc(p[0] * k, p[1] * k, ctx.lineWidth / 2, 0, Math.PI * 2);
      ctx.fillStyle = ctx.strokeStyle;
      ctx.fill();
      return;
    }
    ctx.moveTo(p[0] * k, p[1] * k);
    // Smooth: curve through the midpoints between recorded points.
    for (var i = 2; i < p.length - 2; i += 2) {
      var mx = (p[i] + p[i + 2]) / 2, my = (p[i + 1] + p[i + 3]) / 2;
      ctx.quadraticCurveTo(p[i] * k, p[i + 1] * k, mx * k, my * k);
    }
    ctx.lineTo(p[p.length - 2] * k, p[p.length - 1] * k);
    ctx.stroke();
  }

  function setPen(ctx, s, k, minW) {
    ctx.globalCompositeOperation = s.e ? 'destination-out' : 'source-over';
    ctx.strokeStyle = s.e ? '#000' : (s.c || '#1B2430');
    ctx.lineWidth = Math.max(minW || 1, s.z * k);
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
  }

  function drawAll(ctx, strokes, k, width, height, minW) {
    ctx.clearRect(0, 0, width, height);
    strokes.forEach(function (s) { setPen(ctx, s, k, minW); strokePath(ctx, s.p, k); });
    ctx.globalCompositeOperation = 'source-over';
  }

  /* Size a canvas to cssW x cssH (sharp on high-density screens) and draw. */
  function paint(canvas, sketch, cssW, cssH, minLine) {
    var dpr = window.devicePixelRatio || 1;
    canvas.style.width = cssW + 'px';
    canvas.style.height = cssH + 'px';
    canvas.width = Math.round(cssW * dpr);
    canvas.height = Math.round(cssH * dpr);
    var k = canvas.width / sketch.w;
    gridBackground(canvas, sketch, cssW / sketch.w);
    // minLine: thinnest line in CSS px, so small pictures stay readable (TV).
    drawAll(canvas.getContext('2d'), sketch.s || [], k, canvas.width, canvas.height, (minLine || 1) * dpr);
    return k;
  }

  function gridBackground(canvas, sketch, cssK) {
    canvas.classList.toggle('wb-sk-grid', !!sketch.g);
    var step = GRID * cssK;
    canvas.style.backgroundSize = sketch.g ? step + 'px ' + step + 'px' : '';
  }

  /* Draw a sketch into a canvas as wide as its container allows. */
  function render(canvas, sketch, maxW, maxH, minLine) {
    if (!sketch) return;
    var box = canvas.parentNode ? canvas.parentNode.clientWidth : 0;
    var w = Math.min(maxW || box || 320, box || maxW || 320);
    var h = w * sketch.h / sketch.w;
    if (maxH && h > maxH) { h = maxH; w = h * sketch.w / sketch.h; }
    paint(canvas, sketch, Math.max(40, Math.floor(w)), Math.max(30, Math.floor(h)), minLine);
  }

  /* A small picture of the sketch. Tapping it calls onOpen. */
  function thumb(sketch, onOpen, opts) {
    opts = opts || {};
    var b = el(onOpen ? 'button' : 'div', 'wb-sk-thumb');
    if (onOpen) {
      b.type = 'button';
      b.setAttribute('aria-label', opts.label || 'Open sketch');
      b.addEventListener('click', function (e) { e.stopPropagation(); onOpen(); });
    }
    var c = el('canvas', 'wb-sk-canvas');
    b.appendChild(c);
    var draw = function () { render(c, sketch, opts.maxW || 360, opts.maxH || 240, opts.minLine); };
    // Needs to be on the page to know its width.
    if (window.requestAnimationFrame) requestAnimationFrame(draw); else setTimeout(draw, 0);
    b.redraw = draw;
    return b;
  }

  // ---------- the pad -----------------------------------------------------------

  function open(opts) {
    if (current) current.close();
    var readOnly = !!opts.readOnly;
    var portrait = window.innerHeight > window.innerWidth;
    var sk = opts.sketch ? JSON.parse(JSON.stringify(opts.sketch))
                         : { w: portrait ? 900 : 1200, h: portrait ? 1200 : 900, g: 1, s: [] };
    sk.s = sk.s || [];
    var pen = { c: INKS[0][0], z: SIZES[0][0], e: false };
    var undo = [], redo = [];
    var saveTimer = null, dirty = false;
    var penSeen = false, active = null;   // pointer drawing now

    var root = el('div', 'wb-sk');
    root.setAttribute('role', 'dialog');
    root.setAttribute('aria-label', readOnly ? 'Sketch' : 'Sketch pad');
    var bar = el('div', 'wb-sk-bar');
    var stage = el('div', 'wb-sk-stage');
    var canvas = el('canvas', 'wb-sk-canvas wb-sk-pad');
    stage.appendChild(canvas);
    root.appendChild(bar);
    root.appendChild(stage);

    function button(label, cls, onClick, title) {
      var b = el('button', 'wb-sk-btn' + (cls ? ' ' + cls : ''), label);
      b.type = 'button';
      if (title) { b.title = title; b.setAttribute('aria-label', title); }
      b.addEventListener('click', onClick);
      return b;
    }

    var doneBtn = button(readOnly ? 'Close' : 'Done', 'wb-sk-done', function () { close(); });
    bar.appendChild(doneBtn);
    var inkBtns = [], sizeBtns = [], eraserBtn, undoBtn, redoBtn, gridBtn;
    if (!readOnly) {
      var inks = el('div', 'wb-sk-group');
      INKS.forEach(function (ink) {
        var b = button('', 'wb-sk-ink', function () { pen.c = ink[0]; pen.e = false; drawTools(); }, ink[1] + ' pen');
        b.style.setProperty('--ink', ink[0]);
        b.dataset.ink = ink[0];
        inkBtns.push(b); inks.appendChild(b);
      });
      bar.appendChild(inks);
      var sizes = el('div', 'wb-sk-group');
      SIZES.forEach(function (size) {
        var b = button('', 'wb-sk-size', function () { pen.z = size[0]; pen.e = false; drawTools(); }, size[1] + ' line');
        var dot = el('span', 'wb-sk-dot');
        dot.style.width = dot.style.height = Math.max(4, size[0] * 0.9) + 'px';
        b.appendChild(dot);
        b.dataset.size = size[0];
        sizeBtns.push(b); sizes.appendChild(b);
      });
      bar.appendChild(sizes);
      var tools = el('div', 'wb-sk-group');
      eraserBtn = button('Eraser', 'wb-sk-tool', function () { pen.e = !pen.e; drawTools(); });
      undoBtn = button('↶', 'wb-sk-tool', function () { step(undo, redo); }, 'Undo');
      redoBtn = button('↷', 'wb-sk-tool', function () { step(redo, undo); }, 'Redo');
      gridBtn = button('Grid', 'wb-sk-tool', function () { sk.g = sk.g ? 0 : 1; drawTools(); fit(); changed(); }, 'Graph lines on or off');
      var clearBtn = button('Clear', 'wb-sk-tool', function () {
        if (!sk.s.length) return;
        undo.push(sk.s.slice()); redo = [];
        sk.s = []; redrawAll(); drawTools(); changed();
      }, 'Clear the page (Undo brings it back)');
      [eraserBtn, undoBtn, redoBtn, gridBtn, clearBtn].forEach(function (b) { tools.appendChild(b); });
      bar.appendChild(tools);
      if (opts.onDelete) {
        bar.appendChild(button('Delete', 'wb-sk-delete', function () {
          flush();   // so Undo brings back the latest drawing
          teardown();
          opts.onDelete();
        }, 'Delete this sketch (you can Undo)'));
      }
    }

    function drawTools() {
      if (readOnly) return;
      inkBtns.forEach(function (b) { b.classList.toggle('on', !pen.e && b.dataset.ink === pen.c); });
      sizeBtns.forEach(function (b) {
        b.classList.toggle('on', !pen.e && +b.dataset.size === pen.z);
        b.querySelector('.wb-sk-dot').style.background = pen.c;
      });
      eraserBtn.classList.toggle('on', pen.e);
      undoBtn.disabled = !undo.length;
      redoBtn.disabled = !redo.length;
      gridBtn.classList.toggle('on', !!sk.g);
      canvas.classList.toggle('wb-sk-erasing', pen.e);
    }

    function step(from, to) {
      if (!from.length) return;
      to.push(sk.s.slice());
      sk.s = from.pop();
      redrawAll(); drawTools(); changed();
    }

    // ---- sizing ----
    var k = 1, ctx = canvas.getContext('2d');
    function fit() {
      var r = stage.getBoundingClientRect();
      var w = r.width - 16, h = r.height - 16;
      if (w * sk.h / sk.w > h) w = h * sk.w / sk.h;
      k = paint(canvas, sk, Math.floor(w), Math.floor(w * sk.h / sk.w));
    }
    function redrawAll() { drawAll(ctx, sk.s, k, canvas.width, canvas.height); }

    // ---- drawing ----
    function toLocal(e) {
      var r = canvas.getBoundingClientRect();
      return [Math.round((e.clientX - r.left) * sk.w / r.width), Math.round((e.clientY - r.top) * sk.h / r.height)];
    }
    canvas.addEventListener('pointerdown', function (e) {
      if (readOnly || active !== null) return;
      if (e.pointerType === 'pen') penSeen = true;
      else if (e.pointerType === 'touch' && penSeen) return;   // a resting hand while using a stylus
      if (e.button > 0) return;
      e.preventDefault();
      canvas.setPointerCapture(e.pointerId);
      active = { id: e.pointerId, stroke: pen.e ? { e: 1, z: ERASER, p: toLocal(e) } : { c: pen.c, z: pen.z, p: toLocal(e) } };
      undo.push(sk.s.slice()); redo = [];
      sk.s.push(active.stroke);
      setPen(ctx, active.stroke, k);
      strokePath(ctx, active.stroke.p, k);
    });
    canvas.addEventListener('pointermove', function (e) {
      if (!active || e.pointerId !== active.id) return;
      e.preventDefault();
      var events = e.getCoalescedEvents ? e.getCoalescedEvents() : [e];
      if (!events.length) events = [e];
      var p = active.stroke.p;
      events.forEach(function (ev) {
        var xy = toLocal(ev), lx = p[p.length - 2], ly = p[p.length - 1];
        if (Math.abs(xy[0] - lx) + Math.abs(xy[1] - ly) < 2) return;
        // Straight bits while drawing; smoothed when the line is finished.
        setPen(ctx, active.stroke, k);
        ctx.beginPath();
        ctx.moveTo(lx * k, ly * k);
        ctx.lineTo(xy[0] * k, xy[1] * k);
        ctx.stroke();
        p.push(xy[0], xy[1]);
      });
    });
    function endStroke(e) {
      if (!active || e.pointerId !== active.id) return;
      active = null;
      redrawAll(); drawTools(); changed();
    }
    canvas.addEventListener('pointerup', endStroke);
    canvas.addEventListener('pointercancel', endStroke);

    // ---- saving ----
    function snapshot() { return hasInk(sk) ? JSON.parse(JSON.stringify(sk)) : null; }
    function changed() {
      dirty = true;
      clearTimeout(saveTimer);
      saveTimer = setTimeout(flush, SAVE_DELAY);
    }
    function flush() {
      clearTimeout(saveTimer);
      if (!dirty) return;
      dirty = false;
      if (opts.onChange) opts.onChange(snapshot());
    }

    function onKey(e) {
      if (e.key === 'Escape') { e.preventDefault(); close(); return; }
      if (readOnly || !(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== 'z') return;
      e.preventDefault();
      if (e.shiftKey) step(redo, undo); else step(undo, redo);
    }
    function onResize() { fit(); }

    function teardown() {
      document.removeEventListener('keydown', onKey, true);
      window.removeEventListener('resize', onResize);
      document.documentElement.classList.remove('wb-sk-open');
      if (root.parentNode) root.parentNode.removeChild(root);
      current = null;
    }
    function close() {
      flush();
      teardown();
      if (opts.onClose) opts.onClose(snapshot());
    }

    document.body.appendChild(root);
    document.documentElement.classList.add('wb-sk-open');
    document.addEventListener('keydown', onKey, true);
    window.addEventListener('resize', onResize);
    fit();
    drawTools();
    doneBtn.focus();
    current = { close: close };
    return current;
  }

  window.WBSketch = {
    open: open, thumb: thumb, render: render, hasInk: hasInk,
    isOpen: function () { return !!current; }
  };
})();
