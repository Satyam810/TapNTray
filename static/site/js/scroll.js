// Scroll effects below the hero, loaded by home.js: the queue that dissolves, the How it works
// token that follows the steps, and the kitchen rail that only runs on screen.
export function init({ motion, setStage }) {
  /* How it works: the step in the middle of the screen drives the sticky token and phone */
  const howStage = document.querySelector(".how-stage");
  const steps = [...document.querySelectorAll(".how-step")];
  if (howStage && steps.length) {
    if (motion) howStage.classList.add("seq");
    setStage(howStage, steps[0].dataset.stage);
    steps[0].classList.add("is-on");
    const io = new IntersectionObserver((entries) => {
      entries.forEach((e) => {
        if (!e.isIntersecting) return;
        steps.forEach((s) => s.classList.toggle("is-on", s === e.target));
        setStage(howStage, e.target.dataset.stage);
      });
    }, { rootMargin: "-45% 0px -45% 0px" });
    steps.forEach((s) => io.observe(s));
  }

  if (!motion) return;

  /* Kitchen rail: animate only while it's on screen */
  const rail = document.querySelector(".rail");
  if (rail) {
    new IntersectionObserver(([e]) => rail.classList.toggle("is-on", e.isIntersecting)).observe(rail);
  }

  /* The queue: --p goes 0 → 1 while the section crosses the screen; the board counts up to your #12 */
  const queue = document.querySelector(".queue");
  const scene = queue && queue.querySelector(".queue-scene");
  const board = queue && queue.querySelector(".q-board-no");
  if (queue) {
    let ticking = false;
    let onScreen = false;
    const update = () => {
      ticking = false;
      // 0 while the drawing's middle is low on the screen, 1 once it reaches the top quarter
      const r = scene.getBoundingClientRect();
      const vh = window.innerHeight;
      const p = Math.min(1, Math.max(0, (vh * 0.85 - (r.top + r.height / 2)) / (vh * 0.6)));
      queue.style.setProperty("--p", p.toFixed(3));
      if (board) board.textContent = `#${String(4 + Math.round(p * 8)).padStart(3, "0")}`;
    };
    const onScroll = () => {
      if (onScreen && !ticking) {
        ticking = true;
        requestAnimationFrame(update);
      }
    };
    new IntersectionObserver(([e]) => { onScreen = e.isIntersecting; onScroll(); }).observe(queue);
    window.addEventListener("scroll", onScroll, { passive: true });
    update();
  }
}
