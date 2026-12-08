/* Whiteboard dates: read whatever someone types ("Thu", "tomorrow",
   "Dec 12", "next week", "12/10", "2026-12-12") and show dates the
   friendly way (Today / Thu / Mon Dec 14 / Tue Jan 5, 2027 / Dec 1 (6 days ago)).
   Stored dates are always ISO (YYYY-MM-DD). Ambiguous numeric dates (12/10)
   are read as month/day; the inline preview makes a wrong guess obvious.
   Everything works in the device's local date, never UTC. */
(function (root) {
  'use strict';

  var MONTHS = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'];
  var MONTH_NAMES = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  var DAY_NAMES = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  var WEEKDAYS = {
    sun: 0, sunday: 0, mon: 1, monday: 1, tue: 2, tues: 2, tuesday: 2,
    wed: 3, weds: 3, wednesday: 3, thu: 4, thur: 4, thurs: 4, thursday: 4,
    fri: 5, friday: 5, sat: 6, saturday: 6
  };

  function startOfDay(d) { return new Date(d.getFullYear(), d.getMonth(), d.getDate()); }
  function addDays(d, n) { return new Date(d.getFullYear(), d.getMonth(), d.getDate() + n); }
  function pad(n) { return (n < 10 ? '0' : '') + n; }
  function iso(d) { return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()); }

  function fromIso(s) {
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s || '');
    if (!m) return null;
    var d = new Date(+m[1], +m[2] - 1, +m[3]);
    return d.getMonth() === +m[2] - 1 ? d : null;
  }

  function daysBetween(a, b) {
    // Whole calendar days from a to b, immune to daylight-saving shifts.
    return Math.round((Date.UTC(b.getFullYear(), b.getMonth(), b.getDate()) -
                       Date.UTC(a.getFullYear(), a.getMonth(), a.getDate())) / 86400000);
  }

  function make(year, month, day) {
    if (month < 0 || month > 11 || day < 1 || day > 31) return null;
    var d = new Date(year, month, day);
    return d.getMonth() === month ? d : null;   // rejects Feb 30 etc.
  }

  var FULL_MONTHS = 'january february march april may june july august september october november december'.split(' ');
  function monthIndex(word) {
    if (word === 'sept') return 8;
    if (word.length < 3) return -1;
    for (var i = 0; i < 12; i++) if (FULL_MONTHS[i].indexOf(word) === 0) return i;
    return -1;
  }

  // A date with no year: this year, unless that's more than a month ago
  // (typing "Jan 5" in December means next January).
  function guessYear(today, month, day) {
    var d = make(today.getFullYear(), month, day);
    if (d && daysBetween(d, today) > 31) d = make(today.getFullYear() + 1, month, day);
    return d;
  }

  function fullYear(y) { return y < 100 ? 2000 + y : y; }

  /* text -> Date, or null if it can't be read. */
  function parse(text, today) {
    today = startOfDay(today || new Date());
    var s = String(text || '').trim().toLowerCase().replace(/[.,]/g, ' ').replace(/\s+/g, ' ');
    if (!s) return null;
    var m;

    if (s === 'today' || s === 'tod' || s === 'now') return today;
    if (s === 'tomorrow' || s === 'tom' || s === 'tmrw' || s === 'tmr') return addDays(today, 1);
    if (s === 'yesterday') return addDays(today, -1);
    if (s === 'next week' || s === 'nw') return addDays(today, 7);
    if (s === 'next month') {
      var nm = new Date(today.getFullYear(), today.getMonth() + 1, today.getDate());
      return nm.getDate() === today.getDate() ? nm : new Date(today.getFullYear(), today.getMonth() + 2, 0);
    }

    // "+3", "3 days", "in 3 days", "+2w", "2 weeks"
    if ((m = /^(?:in )?\+?(\d{1,3}) ?(d|day|days|w|wk|wks|week|weeks)?$/.exec(s)) && (m[2] || s.charAt(0) === '+' || s.indexOf('in ') === 0)) {
      var n = +m[1];
      return addDays(today, /^w/.test(m[2] || '') ? n * 7 : n);
    }

    // Weekday, optionally "next": the next one after today.
    if ((m = /^(?:next |this )?([a-z]+)$/.exec(s)) && WEEKDAYS.hasOwnProperty(m[1])) {
      var ahead = (WEEKDAYS[m[1]] - today.getDay() + 7) % 7;
      return addDays(today, ahead === 0 ? 7 : ahead);
    }

    // 2026-12-12
    if ((m = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(s))) return make(+m[1], +m[2] - 1, +m[3]);

    // 12/10, 12/10/26, 12-10-2026: month/day unless that's impossible.
    if ((m = /^(\d{1,2})[\/\-](\d{1,2})(?:[\/\-](\d{2}|\d{4}))?$/.exec(s))) {
      var a = +m[1], b = +m[2], month, day;
      if (a > 12 && b <= 12) { month = b; day = a; } else { month = a; day = b; }
      return m[3] ? make(fullYear(+m[3]), month - 1, day) : guessYear(today, month - 1, day);
    }

    // "dec 12", "december 12 2027", "12 dec", "12 december 2027", optional weekday in front
    var words = s.split(' ');
    if (words.length && WEEKDAYS.hasOwnProperty(words[0]) && words.length > 1) words.shift();
    var mi, dd, yy;
    if (words.length >= 2 && (mi = monthIndex(words[0])) >= 0 && /^\d{1,2}(st|nd|rd|th)?$/.test(words[1])) {
      dd = parseInt(words[1], 10); yy = words[2];
    } else if (words.length >= 2 && /^\d{1,2}(st|nd|rd|th)?$/.test(words[0]) && (mi = monthIndex(words[1])) >= 0) {
      dd = parseInt(words[0], 10); yy = words[2];
    } else {
      return null;
    }
    if (words.length > 3) return null;
    if (yy !== undefined) return /^\d{2}$|^\d{4}$/.test(yy) ? make(fullYear(+yy), mi, dd) : null;
    return guessYear(today, mi, dd);
  }

  /* "Thu Dec 10", plus ", 2027" when it isn't this year. */
  function longLabel(d, today) {
    today = startOfDay(today || new Date());
    var s = DAY_NAMES[d.getDay()] + ' ' + MONTH_NAMES[d.getMonth()] + ' ' + d.getDate();
    return d.getFullYear() === today.getFullYear() ? s : s + ', ' + d.getFullYear();
  }

  /* The Parts ETA label: always the actual date, e.g. "Parts ETA: Thu Dec 10",
     or "Parts ETA: Fri Dec 4 (3 days ago)". Typed text that isn't a date
     shows as typed. */
  function etaLabel(isoString, text, today) {
    var d = fromIso(isoString);
    if (!d) return 'Parts ETA: ' + text;
    var f = friendly(isoString, today);
    return 'Parts ETA: ' + longLabel(d, today) + (f.overdue ? ' (' + f.ago + ')' : '');
  }

  /* How a stored date shows on the board: {text, overdue}. Past dates show
     the actual date and how long ago: {text: "Dec 1 (6 days ago)",
     date: "Dec 1", ago: "6 days ago", overdue: true}. */
  function friendly(isoString, today) {
    today = startOfDay(today || new Date());
    var d = fromIso(isoString);
    if (!d) return null;
    var diff = daysBetween(today, d);
    if (diff < 0) {
      var date = MONTH_NAMES[d.getMonth()] + ' ' + d.getDate() +
                 (d.getFullYear() === today.getFullYear() ? '' : ', ' + d.getFullYear());
      var ago = diff === -1 ? 'yesterday' : -diff + ' days ago';
      return { text: date + ' (' + ago + ')', date: date, ago: ago, overdue: true };
    }
    if (diff === 0) return { text: 'Today', overdue: false };
    if (diff === 1) return { text: 'Tomorrow', overdue: false };
    if (diff <= 6) return { text: DAY_NAMES[d.getDay()], overdue: false };
    return { text: longLabel(d, today), overdue: false };
  }

  /* The inline preview while typing: "→ Thu Dec 10 · 2026-12-10". */
  function preview(text, today) {
    if (!String(text || '').trim()) return '';
    var d = parse(text, today);
    return d ? '→ ' + longLabel(d, today) + ' · ' + iso(d) : "Can't read that as a date. It'll be kept as typed, but can't show as late.";
  }

  /* A server timestamp ("2026-12-07 15:40:00", UTC) the friendly way, in
     local time: "7:40am", "Yesterday 7:40am", "Mon 7:40am", "Dec 14 7:40am",
     "Dec 14, 2025". */
  function stamp(utc, now) {
    var m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/.exec(utc || '');
    if (!m) return '';
    var d = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]));
    now = now || new Date();
    var h = d.getHours(), time = (h % 12 || 12) + ':' + pad(d.getMinutes()) + (h < 12 ? 'am' : 'pm');
    var ago = daysBetween(d, now);
    if (ago === 0) return time;
    if (ago === 1) return 'Yesterday ' + time;
    if (ago > 1 && ago <= 6) return DAY_NAMES[d.getDay()] + ' ' + time;
    if (d.getFullYear() === now.getFullYear()) return MONTH_NAMES[d.getMonth()] + ' ' + d.getDate() + ' ' + time;
    return MONTH_NAMES[d.getMonth()] + ' ' + d.getDate() + ', ' + d.getFullYear();
  }

  /* How long a job has been on the board, from when it was added (a UTC
     "YYYY-MM-DD HH:MM:SS"): {days: 5, date: "Dec 3", short: "5d",
     text: "5 days open"}. null when there's no time yet (a brand-new row). */
  function opened(utc, now) {
    var m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/.exec(utc || '');
    if (!m) return null;
    var d = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]));
    now = now || new Date();
    var days = Math.max(0, daysBetween(d, now));
    var date = MONTH_NAMES[d.getMonth()] + ' ' + d.getDate() + (d.getFullYear() === now.getFullYear() ? '' : ', ' + d.getFullYear());
    return {
      days: days, date: date, short: days ? days + 'd' : 'new',
      text: days === 0 ? 'Added today' : days + (days === 1 ? ' day' : ' days') + ' open'
    };
  }

  root.WBDates = { stamp: stamp, opened: opened, parse: parse, iso: iso, fromIso: fromIso, friendly: friendly, preview: preview,
                   longLabel: longLabel, etaLabel: etaLabel, addDays: addDays, startOfDay: startOfDay, daysBetween: daysBetween };
})(typeof window !== 'undefined' ? window : this);
