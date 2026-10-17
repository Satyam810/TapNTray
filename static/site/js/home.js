// Home page: the hero order (chat and token in sync), the bell, magnetic buttons, phone tilt and
// the cursor. Scroll effects below the fold load later from scroll.js.
const root = document.documentElement;
const motion = root.classList.contains("motion");
const finePointer = window.matchMedia("(pointer: fine) and (hover: hover)").matches;
const STAGES = ["start", "cart", "time", "paid", "ready"];

export function setStage(el, stage) {
  STAGES.forEach((s) => el.classList.toggle(`stage-${s}`, s === stage));
  el.dataset.stage = stage;
}

/* ── Bell: a synthesised counter bell, off until the visitor turns it on ── */
let audio = null;
let bellOn = false;
function ding() {
  if (!bellOn) return;
  audio = audio || new AudioContext();
  const now = audio.currentTime;
  [[2637, 0.18], [3951, 0.08], [1318, 0.05]].forEach(([freq, gain]) => {
    const osc = audio.createOscillator();
    const amp = audio.createGain();
    osc.frequency.value = freq;
    amp.gain.setValueAtTime(gain, now);
    amp.gain.exponentialRampToValueAtTime(0.0001, now + 1.6);
    osc.connect(amp).connect(audio.destination);
    osc.start(now);
    osc.stop(now + 1.7);
  });
}
const bell = document.querySelector(".bell-toggle");
if (bell && window.AudioContext) {
  bell.hidden = false;
  bell.addEventListener("click", () => {
    bellOn = !bellOn;
    bell.setAttribute("aria-pressed", String(bellOn));
    bell.querySelector(".bell-label").textContent = bellOn ? "Bell sound on" : "Bell sound off";
    if (bellOn) ding();
  });
}

/* ── Hero: play the order message by message; the token prints along ── */
const stage = document.querySelector(".hero-stage");
if (stage && motion) {
  const msgs = [...stage.querySelectorAll(".msg")];
  let i = 0;
  let timer = 0;
  let visible = true;

  const reset = () => {
    msgs.forEach((m) => m.classList.remove("on"));
    setStage(stage, "start");
    i = 0;
  };
  const delayAfter = (m) => {
    if (m.dataset.stage === "ready") return 5200;
    if (m.querySelector(".bubble-me")) return 520;
    return 700 + Math.min(m.textContent.trim().length, 120) * 5;
  };
  const tick = () => {
    if (!visible || document.hidden) { timer = 0; return; }
    if (i >= msgs.length) { reset(); timer = setTimeout(tick, 500); return; }
    const m = msgs[i++];
    m.classList.add("on");
    if (m.dataset.stage !== stage.dataset.stage) {
      setStage(stage, m.dataset.stage);
      if (m.dataset.stage === "ready") ding();
    }
    timer = setTimeout(tick, delayAfter(m));
  };
  stage.classList.add("seq");
  reset();
  const resume = () => { if (!timer && visible && !document.hidden) timer = setTimeout(tick, 300); };
  new IntersectionObserver(([e]) => { visible = e.isIntersecting; resume(); }).observe(stage);
  document.addEventListener("visibilitychange", resume);
  timer = setTimeout(tick, root.classList.contains("intro-on") ? 1300 : 700);
}

/* ── Desktop only: magnetic buttons, phone tilt, cursor ── */
if (motion && finePointer) {
  document.querySelectorAll(".magnetic").forEach((btn) => {
    btn.addEventListener("pointermove", (e) => {
      const r = btn.getBoundingClientRect();
      const x = (e.clientX - r.left - r.width / 2) * 0.28;
      const y = (e.clientY - r.top - r.height / 2) * 0.38;
      btn.style.transform = `translate(${x}px, ${y}px)`;
    });
    btn.addEventListener("pointerleave", () => {
      btn.style.transition = "transform .45s cubic-bezier(.3,1.6,.5,1)";
      btn.style.transform = "";
      setTimeout(() => { btn.style.transition = ""; }, 450);
    });
  });

  const hero = document.querySelector(".hero");
  const phone = stage && stage.querySelector(".phone");
  if (hero && phone) {
    hero.addEventListener("pointermove", (e) => {
      const r = hero.getBoundingClientRect();
      const px = (e.clientX - r.left) / r.width - 0.5;
      const py = (e.clientY - r.top) / r.height - 0.5;
      phone.style.setProperty("--ry", `${(-8 + px * 14).toFixed(2)}deg`);
      phone.style.setProperty("--rx", `${(4 - py * 10).toFixed(2)}deg`);
    });
    hero.addEventListener("pointerleave", () => {
      phone.style.removeProperty("--ry");
      phone.style.removeProperty("--rx");
    });
  }

  const cursor = document.createElement("div");
  cursor.className = "cursor";
  cursor.setAttribute("aria-hidden", "true");
  document.body.append(cursor);
  let cx = 0, cy = 0, tx = 0, ty = 0, raf = 0;
  const follow = () => {
    cx += (tx - cx) * 0.25;
    cy += (ty - cy) * 0.25;
    cursor.style.transform = `translate(${cx}px, ${cy}px)`;
    raf = Math.abs(tx - cx) + Math.abs(ty - cy) > 0.3 ? requestAnimationFrame(follow) : 0;
  };
  window.addEventListener("pointermove", (e) => {
    tx = e.clientX;
    ty = e.clientY;
    cursor.classList.add("is-on");
    cursor.classList.toggle("is-link", !!e.target.closest("a, button, summary, input, textarea"));
    if (!raf) raf = requestAnimationFrame(follow);
  }, { passive: true });
  document.addEventListener("pointerleave", () => cursor.classList.remove("is-on"));
}

/* ── Below the fold: load the scroll effects once the visitor scrolls (or the page is idle) ── */
let loaded = false;
const loadScroll = () => {
  if (loaded) return;
  loaded = true;
  import("./scroll.js?v=2").then((m) => m.init({ motion, setStage }));
};
window.addEventListener("scroll", loadScroll, { once: true, passive: true });
window.addEventListener("keydown", loadScroll, { once: true });
if ("requestIdleCallback" in window) requestIdleCallback(loadScroll, { timeout: 2500 });
else setTimeout(loadScroll, 2500);
