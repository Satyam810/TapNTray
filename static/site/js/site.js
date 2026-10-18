// The public website's behaviour. Everything that matters works at once without libraries; GSAP,
// ScrollTrigger and Lenis (static/site/vendor/) load after the page has loaded, only with motion on,
// and only on pages that use them, so they never hold up the first paint.
(function () {
  "use strict";
  var root = document.documentElement;
  var motion = root.classList.contains("motion");
  var finePointer = window.matchMedia("(pointer: fine) and (hover: hover)").matches;
  var VENDOR = "/site/vendor/";
  var LIBS = { lenis: "lenis-1.3.27.min.js", gsap: "gsap-3.15.0.min.js", st: "ScrollTrigger-3.15.0.min.js" };

  function load(file) {
    return new Promise(function (resolve, reject) {
      var s = document.createElement("script");
      s.src = VENDOR + file;
      s.onload = resolve;
      s.onerror = reject;
      document.head.appendChild(s);
    });
  }

  /* ── Header border once the page scrolls ── */
  var top = document.querySelector(".top");
  function onScroll() { if (top) top.classList.toggle("is-scrolled", window.scrollY > 8); }
  window.addEventListener("scroll", onScroll, { passive: true });
  onScroll();

  /* ── Hero: the order card moves Ordered → Paid → Cooking → Ready, again and again ── */
  var card = document.querySelector(".order-card");
  if (card && motion) {
    var status = card.querySelector(".oc-status-text");
    var states = [
      ["ordered", "Sent to " + card.querySelector(".oc-shop").textContent, 1600],
      ["paid", "Paid by UPI", 1600],
      ["cooking", "Cooking for your pickup time", 2200],
      ["ready", "Ready · show QR at the counter", 4200],
    ];
    var i = 0;
    var visible = true;
    var timer = 0;
    var step = function () {
      timer = 0;
      if (!visible || document.hidden) return;
      var s = states[i];
      card.dataset.state = s[0];
      status.textContent = s[1];
      i = (i + 1) % states.length;
      timer = setTimeout(step, s[2]);
    };
    new IntersectionObserver(function (entries) {
      visible = entries[0].isIntersecting;
      if (visible && !timer) step();
    }).observe(card);
    document.addEventListener("visibilitychange", function () { if (!document.hidden && visible && !timer) step(); });
  }

  /* ── Open right now: marquee speed follows how many shops it carries ── */
  var track = document.querySelector(".marquee-track");
  if (track && motion) {
    document.querySelector(".marquee").style.setProperty("--marquee-time", Math.max(30, track.children.length * 4) + "s");
  }

  /* ── Tiles and the shop board animate only while they are on screen ── */
  if (motion) {
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) { e.target.classList.toggle("is-in", e.isIntersecting); });
    }, { threshold: 0.25 });
    document.querySelectorAll(".tile, .board").forEach(function (el) { io.observe(el); });
  }

  /* ── How it works: which message is showing, and which step it belongs to ── */
  var how = document.querySelector(".how");
  var showMessage = function () {};
  if (how && motion) {
    var msgs = Array.prototype.slice.call(how.querySelectorAll(".msg"));
    var howSteps = Array.prototype.slice.call(how.querySelectorAll(".how-step"));
    var shown = -1;
    showMessage = function (n) {
      if (n === shown) return;
      shown = n;
      msgs.forEach(function (m, k) { m.classList.toggle("on", k <= n); });
      var active = msgs[Math.max(n, 0)].dataset.step;
      howSteps.forEach(function (s) { s.classList.toggle("is-on", s.dataset.step === active); });
    };
    showMessage(0);
    // until ScrollTrigger arrives (or if it never does), follow the scroll position directly
    var fallback = function () {
      var r = how.getBoundingClientRect();
      var p = Math.min(1, Math.max(0, -r.top / (r.height - window.innerHeight)));
      showMessage(Math.min(msgs.length - 1, Math.floor(p * (msgs.length + 0.6))));
    };
    window.addEventListener("scroll", fallback, { passive: true });
    how.fallback = fallback;
    how.msgCount = msgs.length;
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

  /* ── After load: smooth scrolling everywhere, GSAP where the page needs it ── */
  if (!motion) return;
  var needsGsap = !!(how || (card && finePointer));

  function startLenis(gsap, ScrollTrigger) {
    var lenis = new window.Lenis({ duration: 1.05, smoothWheel: true });
    if (gsap) {
      if (ScrollTrigger) lenis.on("scroll", ScrollTrigger.update);
      gsap.ticker.add(function (t) { lenis.raf(t * 1000); });
      gsap.ticker.lagSmoothing(0);
    } else {
      var raf = function (t) { lenis.raf(t); requestAnimationFrame(raf); };
      requestAnimationFrame(raf);
    }
    // in-page links (#join, #cse-block) glide too
    document.addEventListener("click", function (e) {
      var a = e.target.closest("a[href*='#']");
      if (!a) return;
      var url = new URL(a.href, location.href);
      if (url.pathname !== location.pathname || !url.hash) return;
      var target = document.getElementById(decodeURIComponent(url.hash.slice(1)));
      if (!target) return;
      e.preventDefault();
      lenis.scrollTo(target, { offset: -76 });
      history.replaceState(null, "", url.hash);
    });
  }

  function startGsap(gsap, ScrollTrigger) {
    gsap.registerPlugin(ScrollTrigger);
    if (how) {
      window.removeEventListener("scroll", how.fallback);
      ScrollTrigger.create({
        trigger: how, start: "top top", end: "bottom bottom",
        onUpdate: function (self) { showMessage(Math.min(how.msgCount - 1, Math.floor(self.progress * (how.msgCount + 0.6)))); },
      });
    }
    // the order card leans slightly towards the cursor (desktop only)
    if (card && finePointer) {
      var rx = gsap.quickTo(card, "rotationX", { duration: .6, ease: "power3" });
      var ry = gsap.quickTo(card, "rotationY", { duration: .6, ease: "power3" });
      var hero = document.querySelector(".hero");
      hero.addEventListener("pointermove", function (e) {
        var r = card.getBoundingClientRect();
        ry((e.clientX - (r.left + r.width / 2)) / window.innerWidth * 14);
        rx(-(e.clientY - (r.top + r.height / 2)) / window.innerHeight * 10);
      });
      hero.addEventListener("pointerleave", function () { rx(0); ry(0); });
    }
  }

  function boot() {
    var chain = load(LIBS.lenis);
    if (needsGsap) chain = chain.then(function () { return load(LIBS.gsap); }).then(function () { return load(LIBS.st); });
    chain.then(function () {
      if (needsGsap) startGsap(window.gsap, window.ScrollTrigger);
      startLenis(needsGsap ? window.gsap : null, needsGsap ? window.ScrollTrigger : null);
    }).catch(function () { /* no libraries: the page keeps working on native scroll */ });
  }
  if (document.readyState === "complete") boot();
  else window.addEventListener("load", boot);
})();
