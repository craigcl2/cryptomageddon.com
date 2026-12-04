(function () {
  "use strict";
  var DAY = 86400000;

  // Keep the day counts current between rebuilds.
  var clocks = document.querySelectorAll("[data-countdown]");
  for (var i = 0; i < clocks.length; i++) {
    var target = Date.parse(clocks[i].getAttribute("data-countdown"));
    if (!isNaN(target)) {
      clocks[i].textContent = Math.max(0, Math.ceil((target - Date.now()) / DAY)).toLocaleString("en-US");
    }
  }

  // Show the last update in the reader's own time zone.
  var stamps = document.querySelectorAll("time[data-local]");
  for (var j = 0; j < stamps.length; j++) {
    var d = new Date(stamps[j].getAttribute("datetime"));
    if (!isNaN(d)) {
      stamps[j].textContent = d.toLocaleString(undefined, {
        month: "long", day: "numeric", hour: "numeric", minute: "2-digit"
      });
    }
  }

  // The one animation: the title decrypts from hex once on load.
  var el = document.querySelector("[data-scramble]");
  var reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (!el || reduce) return;

  var plain = el.textContent;
  var hex = "0123456789ABCDEF";
  var steps = 34;

  function run() {
    el.style.width = el.getBoundingClientRect().width + "px";
    el.style.overflow = "hidden";
    var frame = 0;
    var timer = setInterval(function () {
      var out = "";
      for (var k = 0; k < plain.length; k++) {
        var revealAt = 8 + Math.floor((k / plain.length) * (steps - 8));
        out += frame >= revealAt ? plain.charAt(k) : hex.charAt((Math.random() * 16) | 0);
      }
      el.textContent = out;
      if (++frame > steps) {
        clearInterval(timer);
        el.textContent = plain;
        el.style.width = "";
        el.style.overflow = "";
      }
    }, 40);
  }

  if (document.fonts && document.fonts.ready) {
    document.fonts.ready.then(run, run);
  } else {
    run();
  }
})();
