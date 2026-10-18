// /lab/b: the split-flap pickup board, and the dish card that opens on hover (desktop) or tap (phones).
(function () {
  "use strict";
  var motion = !window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ── Split-flap: each letter flips through a few random ones before it lands ── */
  var flap = document.querySelector(".flap");
  if (flap) {
    var messages = flap.dataset.messages.split("|");
    var width = Math.max.apply(null, messages.map(function (m) { return m.length; }));
    var CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789#";
    flap.textContent = "";
    var cells = [];
    for (var i = 0; i < width; i++) {
      var c = document.createElement("span");
      c.className = "cell";
      flap.appendChild(c);
      cells.push(c);
    }
    var show = function (text, animate) {
      text = text.padEnd(width, " ");
      cells.forEach(function (cell, k) {
        var target = text[k];
        if (!animate || cell.textContent === target) { cell.textContent = target; return; }
        var flips = 4 + Math.floor(Math.random() * 5);
        var n = 0;
        setTimeout(function tick() {
          cell.classList.remove("flip");
          void cell.offsetWidth;
          cell.classList.add("flip");
          cell.textContent = ++n >= flips ? target : CHARS[Math.floor(Math.random() * CHARS.length)];
          if (n < flips) setTimeout(tick, 70);
        }, k * 28);
      });
    };
    var m = 0;
    show(messages[0], false);
    if (motion) setInterval(function () { m = (m + 1) % messages.length; show(messages[m], true); }, 3600);
  }

  /* ── Dish card ── */
  var card = document.querySelector(".detail");
  if (!card) return;
  var icons = card.querySelectorAll(".ico");
  var current = null;
  var narrow = window.matchMedia("(max-width: 699px)");

  function open(btn) {
    if (current && current !== btn) close();
    current = btn;
    btn.classList.add("on");
    btn.closest(".row").classList.add("paused");
    card.querySelector(".detail-name").textContent = btn.dataset.name;
    card.querySelector(".detail-price").textContent = btn.dataset.price;
    card.querySelector(".detail-shop").textContent = btn.dataset.shop + " · " + btn.dataset.area;
    icons.forEach(function (ic) { ic.classList.toggle("on", ic.classList.contains("ico-" + btn.dataset.kind)); });
    card.hidden = false;
    if (!narrow.matches) {
      var r = btn.getBoundingClientRect();
      var left = Math.min(Math.max(12, r.left), window.innerWidth - card.offsetWidth - 12);
      card.style.left = left + window.scrollX + "px";
      card.style.top = r.bottom + window.scrollY + 8 + "px";
    }
  }
  function close() {
    if (!current) return;
    current.classList.remove("on");
    current.closest(".row").classList.remove("paused");
    current = null;
    card.hidden = true;
  }
  document.querySelectorAll(".dish").forEach(function (btn) {
    btn.addEventListener("mouseenter", function () { if (!narrow.matches) open(btn); });
    btn.addEventListener("mouseleave", function () { if (!narrow.matches) close(); });
    // keyboard on wide screens; on phones a tap toggles the card (focus would fire on the same tap)
    btn.addEventListener("focus", function () { if (!narrow.matches) open(btn); });
    btn.addEventListener("blur", function () { if (!narrow.matches) close(); });
    btn.addEventListener("click", function () { if (current === btn && narrow.matches) close(); else open(btn); });
  });
  document.addEventListener("click", function (e) { if (!e.target.closest(".dish, .detail")) close(); });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") close(); });
})();
