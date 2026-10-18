// The public website's behaviour, no libraries. Every page is complete without this file; with
// prefers-reduced-motion it only wires up taps, search and cards, nothing moves.
(function () {
  "use strict";
  var root = document.documentElement;
  var motion = root.classList.contains("motion");
  var finePointer = window.matchMedia("(pointer: fine) and (hover: hover)").matches;
  var narrow = window.matchMedia("(max-width: 699px)");
  var NS = "http://www.w3.org/2000/svg";

  function onEscape(fn) { document.addEventListener("keydown", function (e) { if (e.key === "Escape") fn(); }); }

  /* ── Hero stickers: tap to see the dish; on desktop they drift away from the cursor ── */
  var stickers = Array.prototype.slice.call(document.querySelectorAll(".sticker"));
  function closeStickers(except) {
    stickers.forEach(function (s) {
      if (s === except) return;
      s.classList.remove("open");
      s.querySelector("button").setAttribute("aria-expanded", "false");
    });
  }
  stickers.forEach(function (s) {
    var btn = s.querySelector("button");
    btn.addEventListener("click", function () {
      var open = !s.classList.contains("open");
      closeStickers(s);
      s.classList.toggle("open", open);
      btn.setAttribute("aria-expanded", String(open));
    });
  });
  document.addEventListener("click", function (e) { if (!e.target.closest(".sticker")) closeStickers(null); });
  onEscape(function () { closeStickers(null); });
  var pile = document.querySelector(".hero-stickers");
  if (pile && motion && finePointer) {
    var raf = 0;
    window.addEventListener("pointermove", function (e) {
      if (raf) return;
      raf = requestAnimationFrame(function () {
        raf = 0;
        pile.style.setProperty("--mx", ((e.clientX / window.innerWidth - 0.5) * -2).toFixed(3));
        pile.style.setProperty("--my", ((e.clientY / window.innerHeight - 0.5) * -2).toFixed(3));
      });
    }, { passive: true });
  }

  /* ── How it works: the chat types itself in the first time it comes into view ── */
  var chat = document.querySelector(".chat");
  if (chat && motion) {
    var msgs = Array.prototype.slice.call(chat.querySelectorAll(".msg"));
    var typing = chat.querySelector(".typing");
    var steps = Array.prototype.slice.call(document.querySelectorAll(".step"));
    chat.classList.add("play");
    var play = function () {
      var i = 0;
      var next = function () {
        if (i >= msgs.length) { typing.classList.remove("on"); return; }
        var m = msgs[i];
        var bot = m.classList.contains("msg-bot");
        typing.classList.toggle("on", bot);
        chat.appendChild(typing);                       // the dots always sit under the last message
        setTimeout(function () {
          typing.classList.remove("on");
          m.classList.add("on");
          steps.forEach(function (s) { s.classList.toggle("is-on", s.dataset.step === m.dataset.step); });
          i++;
          setTimeout(next, bot ? 650 : 350);
        }, bot ? 700 : 450);
      };
      next();
    };
    var seen = new IntersectionObserver(function (entries) {
      if (!entries[0].isIntersecting) return;
      seen.disconnect();
      play();
    }, { threshold: 0.35 });
    seen.observe(chat);
  }

  /* ── What's cooking: hover (desktop) or tap (phones) a dish to see price, shop and a sticker ── */
  var card = document.querySelector(".dish-card");
  if (card) {
    var icons = card.querySelectorAll(".ico");
    var current = null;
    var open = function (btn) {
      if (current && current !== btn) close();
      current = btn;
      btn.classList.add("on");
      btn.closest(".row").classList.add("paused");
      card.querySelector(".dish-name").textContent = btn.dataset.name;
      card.querySelector(".dish-price").textContent = btn.dataset.price;
      card.querySelector(".dish-shop").textContent = btn.dataset.shop + " · " + btn.dataset.area;
      icons.forEach(function (ic) { ic.classList.toggle("on", ic.classList.contains("ico-" + btn.dataset.kind)); });
      card.hidden = false;
      if (!narrow.matches) {
        var r = btn.getBoundingClientRect();
        var host = card.offsetParent.getBoundingClientRect();
        var left = Math.min(Math.max(12, r.left), window.innerWidth - card.offsetWidth - 12);
        card.style.left = left - host.left + "px";
        card.style.top = r.bottom - host.top + 10 + "px";
      }
    };
    var close = function () {
      if (!current) return;
      current.classList.remove("on");
      current.closest(".row").classList.remove("paused");
      current = null;
      card.hidden = true;
    };
    document.querySelectorAll(".dish").forEach(function (btn) {
      btn.addEventListener("mouseenter", function () { if (!narrow.matches) open(btn); });
      btn.addEventListener("mouseleave", function () { if (!narrow.matches) close(); });
      // keyboard on wide screens; on phones a tap toggles the card (focus would fire on the same tap)
      btn.addEventListener("focus", function () { if (!narrow.matches) open(btn); });
      btn.addEventListener("blur", function () { if (!narrow.matches) close(); });
      btn.addEventListener("click", function () { if (current === btn && narrow.matches) close(); else open(btn); });
    });
    document.addEventListener("click", function (e) { if (!e.target.closest(".dish, .dish-card")) close(); });
    onEscape(close);
  }

  /* ── Find your counter: pins open on tap; order tokens run the roads and pins pop "Ready!" ── */
  var map = document.querySelector(".map-inner");
  if (map) {
    var pins = Array.prototype.slice.call(map.querySelectorAll(".pin"));
    var closePins = function (except) {
      pins.forEach(function (p) {
        if (p === except) return;
        p.classList.remove("open");
        p.querySelector(".pin-btn").setAttribute("aria-expanded", "false");
        p.querySelector(".pin-pop").hidden = true;
      });
    };
    pins.forEach(function (p) {
      var btn = p.querySelector(".pin-btn");
      btn.addEventListener("click", function () {
        var open = !p.classList.contains("open");
        closePins(p);
        p.classList.toggle("open", open);
        btn.setAttribute("aria-expanded", String(open));
        p.querySelector(".pin-pop").hidden = !open;
      });
    });
    document.addEventListener("click", function (e) { if (!e.target.closest(".pin")) closePins(null); });
    onEscape(function () { closePins(null); });

    // phones see part of the map: start it on the middle of campus
    var scroller = document.querySelector(".map-scroll");
    if (scroller.scrollWidth > scroller.clientWidth) scroller.scrollLeft = (scroller.scrollWidth - scroller.clientWidth) * 0.55;

    if (motion) {
      var routes = Array.prototype.slice.call(map.querySelectorAll(".m-routes path"));
      var layer = map.querySelector(".m-tokens");
      var lengths = routes.map(function (r) { return r.getTotalLength(); });
      var byPlace = {};
      pins.forEach(function (p) { byPlace[p.dataset.place] = p; });
      var live = [];
      var onScreen = false;
      new IntersectionObserver(function (e) { onScreen = e[0].isIntersecting; }).observe(map);
      var spawn = function (i) {
        var dot = document.createElementNS(NS, "circle");
        dot.setAttribute("r", "11");
        layer.appendChild(dot);
        live.push({ dot: dot, route: i, start: performance.now(), dur: lengths[i] * 5 + 900 });
      };
      var arrive = function (i) {
        var pin = byPlace[routes[i].dataset.to];
        if (!pin) return;
        pin.classList.add("ready");
        clearTimeout(pin.t);
        pin.t = setTimeout(function () { pin.classList.remove("ready"); }, 1800);
      };
      routes.forEach(function (r, i) {
        var next = function () { if (onScreen && !document.hidden) spawn(i); setTimeout(next, 3200 + Math.random() * 3600); };
        setTimeout(next, 400 + i * 700);
      });
      var frame = function (now) {
        for (var k = live.length - 1; k >= 0; k--) {
          var t = live[k];
          var p = Math.min(1, (now - t.start) / t.dur);
          var e = p < 0.5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2;
          var pt = routes[t.route].getPointAtLength(lengths[t.route] * e);
          t.dot.setAttribute("cx", pt.x.toFixed(1));
          t.dot.setAttribute("cy", pt.y.toFixed(1));
          if (p >= 1) { arrive(t.route); t.dot.remove(); live.splice(k, 1); }
        }
        requestAnimationFrame(frame);
      };
      requestAnimationFrame(frame);
    }
  }

  /* ── /shops: filter by shop or area as you type ── */
  var tools = document.querySelector(".shop-tools");
  if (tools) {
    tools.hidden = false;
    var input = tools.querySelector("input");
    var countEl = tools.querySelector(".search-count");
    var areas = Array.prototype.slice.call(document.querySelectorAll(".shop-list .area"));
    var none = document.querySelector(".search-empty");
    input.addEventListener("input", function () {
      var q = input.value.trim().toLowerCase();
      var total = 0;
      areas.forEach(function (area) {
        var n = 0;
        area.querySelectorAll("li").forEach(function (li) {
          var hit = !q || li.dataset.search.indexOf(q) !== -1;
          li.hidden = !hit;
          if (hit) n++;
        });
        area.hidden = n === 0;
        total += n;
      });
      none.hidden = total !== 0;
      countEl.textContent = q ? total + (total === 1 ? " shop" : " shops") : "";
    });
  }
})();
