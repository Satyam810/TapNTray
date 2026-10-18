// Runs as the first deferred script (from <head>): marks that JavaScript is on, and that motion is wanted
// (not with prefers-reduced-motion). Every page is complete without this file.
(function () {
  var root = document.documentElement;
  root.classList.remove("no-js");
  root.classList.add("js");
  if (!window.matchMedia("(prefers-reduced-motion: reduce)").matches) root.classList.add("motion");
})();
