// Runs before first paint (in <head>): marks that JavaScript and motion are on, and plays the
// short intro only on a browser's first visit. Everything is readable without this file.
(function () {
  var root = document.documentElement;
  root.classList.remove("no-js");
  root.classList.add("js");
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  root.classList.add("motion");
  try {
    if (!localStorage.getItem("tnt-intro")) {
      localStorage.setItem("tnt-intro", "1");
      root.classList.add("intro-on");
    }
  } catch (e) { /* storage blocked: no intro */ }
})();
