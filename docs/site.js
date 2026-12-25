"use strict";
// Everything that moves follows one eased scroll position, and only through
// transforms. Nothing runs while the page is still.
(() => {
  const $ = (query, from = document) => from.querySelector(query);
  const $$ = (query, from = document) => [...from.querySelectorAll(query)];
  const clamp = (value, low = 0, high = 1) => Math.min(Math.max(value, low), high);
  const still = matchMedia("(prefers-reduced-motion: reduce)");
  const svg = (name, attributes) => {
    const node = document.createElementNS("http://www.w3.org/2000/svg", name);
    for (const key in attributes) node.setAttribute(key, attributes[key]);
    return node;
  };
  document.documentElement.classList.add("js");

  // Stars, the same on every visit.
  let seed = 7;
  const random = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  const stars = $(".stars");
  for (let i = 0; i < 70; i++) {
    stars.append(svg("circle", { cx: `${random() * 100}%`, cy: `${random() * 62}%`, r: 0.5 + random() * 0.8, opacity: 0.15 + random() * 0.45 }));
  }

  // The dial, as in the app.
  const DOTS = 49, RADIUS = 140, X = 166, Y = 160;
  const onArc = (at, x = X, y = Y, radius = RADIUS) => [x - radius * Math.cos(Math.PI * at), y - radius * Math.sin(Math.PI * at)];
  const dots = Array.from({ length: DOTS }, (_, index) => {
    const [cx, cy] = onArc(index / (DOTS - 1));
    const dot = svg("circle", { cx, cy, r: 2 });
    $(".dots").append(dot);
    return dot;
  });

  const hero = $(".hero"), halo = $(".halo"), layers = $$("[data-drift]");
  const steps = $$(".steps li"), marks = steps.map((step) => Number(step.dataset.at));
  const figure = $(".figure"), until = $(".until"), sun = $(".arc-sun"), lid = $(".lid"), lamp = $(".base i"), says = $(".says");
  const text = (node, value) => { if (node.textContent !== value) node.textContent = value; };
  let size = {}, shown = scrollY, frame = 0;

  function measure() {
    // Offsets from the layout, so an animation in progress does not count.
    const top = (node) => node.getBoundingClientRect().top + scrollY;
    const wide = innerWidth > 860;
    size = {
      wide, width: hero.clientWidth, height: hero.clientHeight,
      line: innerHeight * (wide ? 0.44 : 0.74),  // Where a step counts as being read.
      steps: steps.map((step) => top(step) + 48),
    };
    draw(shown);
  }

  function draw(y) {
    const { width, height, wide } = size;
    if (y < height * 1.1) {
      const past = still.matches ? 0 : clamp(y / height);
      for (const layer of layers) layer.style.transform = `translate3d(0, ${past * height * layer.dataset.drift}px, 0)`;
      // It rises over the hills, and climbs as you scroll.
      const at = wide ? 0.2 + past * 0.3 : 0.32 + past * 0.18;
      const [sx, sy] = wide ? onArc(at, width * 0.86, height * 0.98, Math.min(width * 0.3, height * 0.8)) : onArc(at, width * 0.9, height * 0.98, height * 0.36);
      halo.style.transform = `translate3d(${sx}px, ${sy + past * height * 0.35}px, 0)`;
    }

    // Between two steps, time passes in proportion.
    const read = y + size.line;
    let now = 0;
    while (now < steps.length - 1 && read >= size.steps[now + 1]) now++;
    const next = Math.min(now + 1, steps.length - 1);
    const part = next === now ? 0 : clamp((read - size.steps[now]) / (size.steps[next] - size.steps[now]));
    const at = marks[now] + (marks[next] - marks[now]) * part;
    // A step lights up a little before it reaches the line.
    const lit = next !== now && size.steps[next] - read < 160 ? next : now;
    steps.forEach((step, index) => step.classList.toggle("now", index === lit));

    const [sx, sy] = onArc(at);
    sun.style.transform = `translate(${sx}px, ${sy}px)`;
    dots.forEach((dot, index) => {
      const spot = index / (DOTS - 1);
      dot.classList.toggle("lit", spot > at);
      dot.style.opacity = Math.abs(spot - at) < 0.045 ? 0 : 1;
    });
    const left = Math.round(14400 * (1 - at));
    const two = (value) => String(value).padStart(2, "0");
    const hours = Math.floor(left / 3600), minutes = Math.floor(left / 60) % 60;
    text(figure, (hours ? `${hours}:${two(minutes)}` : two(minutes)) + `:${two(left % 60)}`);
    const over = left === 0;
    text(until, over ? "Session ended" : "Awake until 01:00");

    const closed = clamp((at - 0.06) / 0.12);
    lid.style.transform = `rotate(${-112 * (1 - closed * closed * (3 - 2 * closed))}deg)`;
    lamp.style.opacity = over ? 0.15 : 1;
    text(says, over ? "Asleep, all put back" : closed === 1 ? "Awake, lid closed" : "Awake, lid open");
  }

  function follow() {
    const gap = scrollY - shown;
    shown = still.matches || Math.abs(gap) < 0.4 ? scrollY : shown + gap * 0.16;
    draw(shown);
    frame = shown === scrollY ? 0 : requestAnimationFrame(follow);
  }
  addEventListener("scroll", () => { frame ||= requestAnimationFrame(follow); }, { passive: true });
  addEventListener("resize", measure);
  addEventListener("load", measure);
  document.fonts?.ready.then(measure);
  measure();

  // Download: the visitor's own system first.
  const tabs = $$("[role=tab]");
  function pick(tab, focus) {
    for (const each of tabs) {
      const on = each === tab;
      each.setAttribute("aria-selected", on);
      each.tabIndex = on ? 0 : -1;
      document.getElementById(each.getAttribute("aria-controls")).hidden = !on;
    }
    if (focus) tab.focus();
  }
  for (const tab of tabs) {
    tab.addEventListener("click", () => pick(tab));
    tab.addEventListener("keydown", (event) => {
      if (event.key === "ArrowLeft" || event.key === "ArrowRight") pick(tabs[1 - tabs.indexOf(tab)], true);
    });
  }
  pick(tabs[/Linux|X11/.test(navigator.userAgent) && !/Android/.test(navigator.userAgent) ? 1 : 0]);

  for (const button of $$(".command button")) {
    button.addEventListener("click", async () => {
      const code = button.previousElementSibling;
      try {
        await navigator.clipboard.writeText(code.textContent);
        button.textContent = "Copied";
      } catch {  // Not allowed: select it, for Ctrl+C.
        getSelection().selectAllChildren(code);
        button.textContent = "Selected";
      }
      setTimeout(() => { button.textContent = "Copy"; }, 2000);
    });
  }
})();
