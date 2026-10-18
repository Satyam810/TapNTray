// /lab/a: stickers drift away from the cursor (each by its own depth) and open on tap.
(function () {
  "use strict";
  var pile = document.querySelector(".stickers");
  if (!pile) return;
  var stickers = Array.prototype.slice.call(pile.querySelectorAll(".sticker"));

  function close(except) {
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
      close(s);
      s.classList.toggle("open", open);
      btn.setAttribute("aria-expanded", String(open));
    });
  });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") close(null); });
  document.addEventListener("click", function (e) { if (!e.target.closest(".sticker")) close(null); });

  var motion = !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var fine = window.matchMedia("(pointer: fine)").matches;
  if (!motion || !fine) return;
  var raf = 0;
  window.addEventListener("pointermove", function (e) {
    if (raf) return;
    raf = requestAnimationFrame(function () {
      raf = 0;
      // -1..1 from the centre of the screen, away from the cursor
      var x = (e.clientX / window.innerWidth - 0.5) * -2;
      var y = (e.clientY / window.innerHeight - 0.5) * -2;
      pile.style.setProperty("--mx", x.toFixed(3));
      pile.style.setProperty("--my", y.toFixed(3));
    });
  }, { passive: true });
})();
