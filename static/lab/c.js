// /lab/c: order tokens travel the roads to the shops; a shop lights up "ready" when one arrives.
// Scrolling flies the map into Tealogy café (Block 34) while its example order runs to Ready.
(function () {
  "use strict";
  var svg = document.querySelector(".map");
  if (!svg) return;
  var NS = "http://www.w3.org/2000/svg";
  var motion = !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var routes = Array.prototype.slice.call(svg.querySelectorAll(".routes path"));
  var shops = Array.prototype.slice.call(svg.querySelectorAll(".shop"));
  var layer = svg.querySelector(".tokens");
  var order = document.querySelector(".order");
  var steps = order ? Array.prototype.slice.call(order.querySelectorAll(".o-steps li")) : [];

  if (!motion) {
    shops.forEach(function (s, i) { if (i % 3 === 0) s.classList.add("ready"); });
    steps.forEach(function (li) { li.classList.add("done"); });
    if (order) order.classList.add("is-ready");
    return;
  }

  /* ── tokens ── */
  var lengths = routes.map(function (r) { return r.getTotalLength(); });
  var live = [];
  function spawn(i) {
    var g = document.createElementNS(NS, "g");
    var halo = document.createElementNS(NS, "circle");
    halo.setAttribute("r", "14");
    halo.setAttribute("class", "halo");
    var dot = document.createElementNS(NS, "circle");
    dot.setAttribute("r", "6");
    g.appendChild(halo);
    g.appendChild(dot);
    layer.appendChild(g);
    live.push({ g: g, route: i, start: performance.now(), dur: lengths[i] * 9 + 1200 });
  }
  function arrive(i) {
    var shop = shops[+routes[i].dataset.shop];
    if (!shop) return;
    shop.classList.add("ready");
    clearTimeout(shop.t);
    shop.t = setTimeout(function () { shop.classList.remove("ready"); }, 2600);
  }
  routes.forEach(function (r, i) {
    var next = function () { if (!document.hidden) spawn(i); setTimeout(next, 3800 + Math.random() * 4200); };
    setTimeout(next, 300 + i * 650);
  });
  function frame(now) {
    for (var k = live.length - 1; k >= 0; k--) {
      var t = live[k];
      var p = Math.min(1, (now - t.start) / t.dur);
      var e = p < .5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2;   // ease in-out: speed up, slow down at the counter
      var pt = routes[t.route].getPointAtLength(lengths[t.route] * e);
      t.g.setAttribute("transform", "translate(" + pt.x.toFixed(1) + " " + pt.y.toFixed(1) + ")");
      if (p >= 1) { arrive(t.route); t.g.remove(); live.splice(k, 1); }
    }
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);

  /* ── scroll: fly into Tealogy café; the order card runs Ordered → Ready ── */
  var stage = document.querySelector(".stage");
  var copy = document.querySelector(".copy");
  var target = shops[0];
  var tx = 1245, ty = 420;
  function base() {
    // phones are tall: start on a narrower slice of the campus around the centre
    var r = svg.getBoundingClientRect();
    var aspect = r.width / r.height;
    if (aspect >= 1.6) return [0, 0, 1600, 1000];
    var h = 1000, w = Math.max(560, h * aspect);
    var cx = aspect < 1 ? 1180 : 900;   // on phones, centre on the block where most shops are
    return [Math.min(1600 - w, Math.max(0, cx - w / 2)), 0, w, h];
  }
  var ticking = false;
  function update() {
    ticking = false;
    var r = stage.getBoundingClientRect();
    var p = Math.min(1, Math.max(0, -r.top / (r.height - window.innerHeight)));
    var zoom = Math.min(1, p / 0.6);
    zoom = zoom * zoom * (3 - 2 * zoom);            // smoothstep
    var b = base();
    var w = b[2] / (1 + zoom * 1.4), h = b[3] / (1 + zoom * 1.4);
    var x = b[0] + (tx - w / 2 - b[0]) * zoom, y = b[1] + (ty - h / 2 - b[1]) * zoom;
    svg.setAttribute("viewBox", [x, y, w, h].map(function (n) { return n.toFixed(1); }).join(" "));
    copy.style.opacity = String(Math.max(0, 1 - p * 3));
    copy.style.transform = "translateY(" + (-p * 60).toFixed(1) + "px)";
    if (order) {
      var q = Math.min(1, Math.max(0, (p - 0.45) / 0.45));
      order.style.opacity = String(Math.min(1, q * 3));
      order.style.transform = "translateY(" + ((1 - Math.min(1, q * 3)) * 24).toFixed(1) + "px)";
      var done = Math.min(4, Math.floor(q * 4.4));
      steps.forEach(function (li, i) { li.classList.toggle("done", i < done); });
      order.classList.toggle("is-ready", done >= 4);
      target.classList.toggle("ready", done >= 4);
    }
  }
  window.addEventListener("scroll", function () { if (!ticking) { ticking = true; requestAnimationFrame(update); } }, { passive: true });
  window.addEventListener("resize", update);
  update();
})();
