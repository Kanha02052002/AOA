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
  for (const sky of $$("[data-stars]")) {
    const [count, least, more] = sky.dataset.stars.split(" ").map(Number);
    const deep = sky.closest(".hero, .valley") ? 62 : 100;  // Hills cover the rest.
    for (let i = 0; i < count * clamp(innerWidth / 1440, 0.4); i++) {
      sky.append(svg("circle", { cx: `${random() * 100}%`, cy: `${random() * deep}%`, r: least + random() * more, opacity: 0.15 + random() * 0.45 }));
    }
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

  // After a change of theme the land comes up into place, and the sky down.
  const sway = (node) => (node.matches(".pitch") ? 0 : node.matches(".stars, .clouds, .moon") ? -240 : 240);
  const hero = $(".hero"), halo = $(".halo"), layers = $$("[data-drift]").map((node) => ({ node, drift: Number(node.dataset.drift), words: node.matches(".pitch"), sway: sway(node) }));
  const scenes = $$("[data-scene]").map((node) => ({ node, layers: $$("[data-depth]", node).map((each) => [each, Number(each.dataset.depth), sway(each)]) }));
  const dawn = $(".horizon .sun"), turning = $(".turning");
  const steps = $$(".steps li"), marks = steps.map((step) => Number(step.dataset.at));
  const figure = $(".figure"), until = $(".until"), sun = $(".arc-sun"), lid = $(".lid"), lamp = $(".base i"), says = $(".says");
  const text = (node, value) => { if (node.textContent !== value) node.textContent = value; };
  let size = {}, shown = scrollY, frame = 0;
  let changed = -1e4, unsettled = 0;  // When the theme changed, and 1 to 0 as the layers settle.
  let aim = 0, lean = 0;  // The pointer, -1 at the left edge to 1 at the right.

  function measure() {
    // Offsets from the layout, so an animation in progress does not count.
    const top = (node) => node.getBoundingClientRect().top + scrollY;
    const wide = innerWidth > 860;
    size = {
      wide, width: hero.clientWidth, height: hero.clientHeight,
      line: innerHeight * (wide ? 0.44 : 0.74),  // Where a step counts as being read.
      steps: steps.map((step) => top(step) + 48),
      screen: innerHeight, end: document.documentElement.scrollHeight - innerHeight,
    };
    for (const scene of scenes) Object.assign(scene, { top: top(scene.node), height: scene.node.offsetHeight });
    draw(shown);
  }

  function draw(y) {
    const { width, height, wide } = size;
    if (y < height * 1.1) {
      const past = still.matches ? 0 : clamp(y / height);
      // Near things move with the page and lean with the pointer; far ones lag.
      for (const { node, drift, words, sway } of layers) node.style.transform = `translate3d(${words ? 0 : lean * (drift - 0.6) * 28}px, ${(past * height + unsettled * sway) * drift}px, 0)`;
      // It rises over the hills, and climbs as you scroll.
      const at = wide ? 0.2 + past * 0.3 : 0.32 + past * 0.18;
      const [sx, sy] = wide ? onArc(at, width * 0.86, height * 0.98, Math.min(width * 0.3, height * 0.8)) : onArc(at, width * 0.9, height * 0.98, height * 0.36);
      halo.style.transform = `translate3d(${sx - lean * 4}px, ${sy + past * height * 0.35 + unsettled * 150}px, 0)`;
    }

    // Other scenes: a layer lags by its distance from the middle of the screen.
    for (const { layers: inside, top, height: tall } of scenes) {
      if (y + size.screen < top || y > top + tall) continue;
      const off = still.matches ? 0 : y + size.screen / 2 - top - tall / 2;
      for (const [node, depth, sway] of inside) node.style.transform = `translate3d(0, ${(off + unsettled * sway) * depth}px, 0)`;
    }
    const toEnd = still.matches ? 0 : size.end - y;
    if (toEnd < 400) dawn.style.transform = `translate3d(0, ${toEnd * 0.2 + unsettled * 48}px, 0)`;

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
    turning.style.transform = `translate3d(${still.matches ? 0 : 40 - at * 80}px, 0, 0)`;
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
    lean = Math.abs(aim - lean) < 0.002 ? aim : lean + (aim - lean) * 0.08;
    unsettled = (1 - clamp((performance.now() - changed - 180) / 1200)) ** 3;
    draw(shown);
    frame = shown === scrollY && lean === aim && !unsettled ? 0 : requestAnimationFrame(follow);
  }
  addEventListener("scroll", () => { frame ||= requestAnimationFrame(follow); }, { passive: true });
  if (matchMedia("(hover: hover) and (pointer: fine)").matches) {
    hero.addEventListener("pointermove", (event) => {
      if (still.matches) return;
      aim = (event.clientX / innerWidth) * 2 - 1;
      frame ||= requestAnimationFrame(follow);
    }, { passive: true });
  }
  addEventListener("resize", measure);
  addEventListener("load", measure);
  document.fonts?.ready.then(measure);
  measure();

  // Light or dark: the system's, until the visitor picks one.
  const root = document.documentElement, theme = $(".theme"), light = matchMedia("(prefers-color-scheme: light)");
  function wear(name) {
    root.dataset.theme = name;
    theme.title = theme.ariaLabel = name === "light" ? "Use the dark theme" : "Use the light theme";
    $("meta[name=theme-color]").content = getComputedStyle(root).getPropertyValue("--sky").trim();
  }
  const kept = () => { try { return localStorage.theme; } catch {} };
  theme.hidden = false;
  theme.addEventListener("click", () => {
    const next = root.dataset.theme === "light" ? "dark" : "light";
    try { localStorage.theme = next; } catch {}
    if (still.matches) return wear(next);
    const change = () => {
      wear(next);
      changed = performance.now();
      unsettled = 1;
      draw(shown);
      frame ||= requestAnimationFrame(follow);
    };
    if (!document.startViewTransition) return change();
    // The new theme spreads from the button, like light from a lamp.
    const box = theme.getBoundingClientRect(), x = box.left + box.width / 2, y = box.top + box.height / 2;
    const reach = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
    document.startViewTransition(change).ready.then(() => {
      root.animate(
        { clipPath: [`circle(0 at ${x}px ${y}px)`, `circle(${reach}px at ${x}px ${y}px)`] },
        { duration: 600, easing: "cubic-bezier(0.4, 0, 0.2, 1)", pseudoElement: "::view-transition-new(root)" },
      );
    }).catch(() => {});  // Clicked again: the next one takes over.
  });
  light.addEventListener("change", () => { if (!kept()) wear(light.matches ? "light" : "dark"); });
  wear(root.dataset.theme);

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
