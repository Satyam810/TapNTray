// Tap N Tray website v5: the few things CSS can't do. No motion here (that is CSS keyframes).
// - the mobile menu closes with Escape or a tap outside, and the page behind it doesn't scroll
// - phones: the "Order on WhatsApp" bar shows once the hero is gone and hides near the footer
// - /how-it-works: the FAQ opens one answer at a time
// - /shops: search, area and "Open now only" filters over the cards the server rendered
// - /for-shops: the lead form posts with fetch and shows the thank-you state in place
// - /shop-login: posts to the existing staff login and opens the dashboard
(function () {
  "use strict";
  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };
  var root = document.documentElement;
  root.classList.add("js");

  // ── Menu ──
  var menu = $("[data-menu]");
  if (menu) {
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && menu.open) { menu.open = false; $("summary", menu).focus(); }
    });
    document.addEventListener("click", function (e) {
      if (menu.open && !menu.contains(e.target)) menu.open = false;
    });
    menu.addEventListener("toggle", function () { root.classList.toggle("menu-lock", menu.open); });
  }

  // ── Sticky WhatsApp bar (phones) ──
  var bar = $("[data-sticky-wa]");
  var hero = $(".hero");
  var foot = $(".foot");
  if (bar && hero && foot && "IntersectionObserver" in window) {
    var past = false, nearFoot = false;
    var update = function () {
      bar.classList.toggle("is-on", past && !nearFoot);
      root.classList.toggle("has-sticky-wa", past);
    };
    new IntersectionObserver(function (entries) {
      var e = entries[0];
      past = !e.isIntersecting && e.boundingClientRect.top < 0;
      update();
    }).observe(hero);
    new IntersectionObserver(function (entries) {
      nearFoot = entries[0].isIntersecting;
      update();
    }, { rootMargin: "0px 0px 120px 0px" }).observe(foot);
  }

  // ── FAQ: one answer open at a time ──
  var faq = $("[data-faq]");
  if (faq) {
    var items = $$(".qa", faq);
    var setOpen = function (item, open) {
      item.classList.toggle("is-open", open);
      $(".qa-btn", item).setAttribute("aria-expanded", String(open));
    };
    items.forEach(function (item) {
      $(".qa-btn", item).addEventListener("click", function () {
        var open = !item.classList.contains("is-open");
        items.forEach(function (other) { setOpen(other, other === item ? open : false); });
      });
    });
  }

  // ── Shop filters ──
  var filters = $("[data-filters]");
  if (filters) {
    var cards = $$("[data-shop]");
    var q = $("[data-q]", filters);
    var areaBtns = $$("[data-area]", filters);
    var openBtn = $("[data-open-only]", filters);
    var count = $("[data-count]");
    var none = $("[data-none]");
    var state = { q: "", area: "", openOnly: false };
    var apply = function () {
      var words = state.q.trim().toLowerCase();
      var shown = 0;
      cards.forEach(function (li) {
        var ok = (!state.area || li.getAttribute("data-area") === state.area) &&
          (!state.openOnly || li.getAttribute("data-open") === "1") &&
          (!words || li.getAttribute("data-text").indexOf(words) !== -1);
        li.hidden = !ok;
        if (ok) shown += 1;
      });
      count.textContent = shown + (shown === 1 ? " shop" : " shops");
      none.hidden = shown !== 0;
    };
    q.addEventListener("input", function () { state.q = q.value; apply(); });
    areaBtns.forEach(function (btn) {
      btn.addEventListener("click", function () {
        state.area = btn.getAttribute("data-area");
        areaBtns.forEach(function (b) { b.setAttribute("aria-pressed", String(b === btn)); });
        apply();
      });
    });
    openBtn.addEventListener("click", function () {
      state.openOnly = !state.openOnly;
      openBtn.setAttribute("aria-pressed", String(state.openOnly));
      apply();
    });
    filters.classList.add("is-ready");
  }

  // ── Lead form ──
  var lead = $("[data-lead]");
  if (lead && window.fetch) {
    var sent = $("[data-sent]");
    var formError = $("[data-form-error]", lead);
    var submit = $("[data-submit]", lead);
    var PHONE = /^(?:\+?91)?[6-9]\d{9}$/;
    var LABELS = { name: "your name", shop_name: "the shop's name", area: "where the shop is" };
    var showErrors = function (errors) {
      ["name", "shop_name", "phone", "area"].forEach(function (key) {
        var input = lead.elements[key];
        var msg = errors[key] || "";
        $('[data-error="' + key + '"]', lead).textContent = msg;
        if (msg) input.setAttribute("aria-invalid", "true"); else input.removeAttribute("aria-invalid");
      });
      formError.textContent = errors.form || "";
      formError.hidden = !errors.form;
      var first = ["name", "shop_name", "phone", "area"].filter(function (k) { return errors[k]; })[0];
      if (first) lead.elements[first].focus();
    };
    var check = function () {
      var errors = {};
      Object.keys(LABELS).forEach(function (k) { if (!lead.elements[k].value.trim()) errors[k] = "Enter " + LABELS[k] + "."; });
      if (!PHONE.test(lead.elements.phone.value.replace(/[\s-]/g, ""))) errors.phone = "Enter a 10-digit Indian mobile number.";
      return errors;
    };
    lead.addEventListener("submit", function (e) {
      e.preventDefault();
      var errors = check();
      if (Object.keys(errors).length) { showErrors(errors); return; }
      showErrors({});
      submit.disabled = true;
      var name = lead.elements.name.value.trim();
      var shop = lead.elements.shop_name.value.trim();
      var phone = lead.elements.phone.value.trim();
      fetch(lead.action, {
        method: "POST",
        headers: { "Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded" },
        body: new URLSearchParams(new FormData(lead)).toString(),
        credentials: "same-origin"
      }).then(function (resp) {
        return resp.json().then(function (data) { return { status: resp.status, data: data }; });
      }).then(function (res) {
        if (res.data && res.data.ok) {
          $("[data-sent-title]", sent).textContent = "Thanks, " + (name.split(/\s+/)[0] || "there") + "!";
          $("[data-sent-text]", sent).textContent = "We'll call " + phone + " within a day to set up " + shop + ".";
          lead.reset();
          lead.hidden = true;
          sent.hidden = false;
          $("[data-sent-title]", sent).focus();
        } else {
          showErrors((res.data && res.data.errors) || { form: "Something went wrong. Try again." });
        }
      }).catch(function () {
        showErrors({ form: "Couldn't send. Check your connection and try again." });
      }).then(function () { submit.disabled = false; });
    });
    var again = $("[data-again]");
    if (again) again.addEventListener("click", function (e) {
      e.preventDefault();
      sent.hidden = true;
      lead.hidden = false;
      lead.elements.name.focus();
    });
  }

  // ── Shop login ──
  var login = $("[data-login]");
  if (login) {
    var TOKEN_KEY = "tapntray_token";     // where the dashboard reads it (static/dashboard/api.js)
    var DASHBOARD = "/dashboard.html";
    var err = $("[data-login-error]", login);
    var wait = $("[data-login-wait]");
    var btn = $("[data-login-submit]", login);
    var pass = login.elements.password;
    var show = $("[data-show]", login);
    var fail = function (msg, field) {
      err.textContent = msg;
      err.hidden = false;
      login.hidden = false;
      wait.hidden = true;
      btn.disabled = false;
      (field || login.elements.username).focus();
    };
    // phones: keep the Log in button above the on-screen keyboard (on focus, and again once the
    // keyboard has resized the visible area)
    var keepButtonVisible = function () { btn.scrollIntoView({ block: "nearest" }); };
    [login.elements.username, pass].forEach(function (input) {
      input.addEventListener("focus", function () { window.setTimeout(keepButtonVisible, 300); });
    });
    if (window.visualViewport) {
      window.visualViewport.addEventListener("resize", function () {
        if (login.contains(document.activeElement)) keepButtonVisible();
      });
    }
    show.addEventListener("click", function () {
      var visible = pass.type === "password";
      pass.type = visible ? "text" : "password";
      show.textContent = visible ? "Hide" : "Show";
      show.setAttribute("aria-pressed", String(visible));
    });
    login.addEventListener("submit", function (e) {
      e.preventDefault();
      var user = login.elements.username.value.trim();
      if (!user || !pass.value) {
        fail("Enter your username and password.", user ? pass : null);
        return;
      }
      err.hidden = true;
      btn.disabled = true;
      fetch("/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json", "Accept": "application/json" },
        body: JSON.stringify({ username: user, password: pass.value }),
        credentials: "same-origin"
      }).then(function (resp) {
        if (resp.ok) return resp.json();
        if (resp.status === 401) throw new Error("That username and password don't match.");
        if (resp.status === 429) throw new Error("Too many tries. Wait 15 minutes and try again.");
        throw new Error("Couldn't log in right now. Try again in a minute.");
      }).then(function (data) {
        try { localStorage.setItem(TOKEN_KEY, data.access_token); } catch (x) {
          throw new Error("This browser blocks saving the login. Turn off private mode and try again.");
        }
        login.hidden = true;
        wait.hidden = false;
        window.location.assign(DASHBOARD);
      }).catch(function (x) {
        pass.value = "";
        fail(x && x.message && x.name === "Error" ? x.message : "Couldn't reach Tap N Tray. Check your connection.", pass);
      });
    });
  }
})();
