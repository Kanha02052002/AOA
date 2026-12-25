"use strict";
// The demo's own controls. Without this file the browser's stay in place.
(() => {
  const player = document.querySelector(".player"), video = player.querySelector("video");
  const make = (html) => { const box = document.createElement("template"); box.innerHTML = html; return box.content; };
  const icon = (name, paths) => `<svg class="i-${name}" viewBox="0 0 24 24" aria-hidden="true">${paths}</svg>`;
  const PLAY = icon("play", '<path class="solid" d="M8 5.5v13l10.5-6.5Z"/>');
  const SPEAKER = '<path d="M4 9.5v5h3.5L12 18.500V5.500L7.500 9.500Z"/>';

  video.controls = false;
  player.classList.add("ready");
  player.append(make(`
    <button class="cover" type="button" tabindex="-1" aria-hidden="true"><span>${PLAY}</span></button>
    <p class="caption" hidden></p>
    <div class="controls">
      <button type="button" data-do="play">${PLAY}${icon("pause", '<path class="solid" d="M7 5.500h3.500v13H7ZM13.500 5.500H17v13h-3.500Z"/>')}</button>
      <input class="seek" type="range" min="0" max="100" step="0.1" value="0" aria-label="Position">
      <span class="clock"></span>
      <button type="button" data-do="captions" aria-label="Captions" title="Captions (C)">${icon("cc", '<rect x="3" y="5.500" width="18" height="13" rx="3"/><path d="M10.500 10.500a2 2 0 1 0 0 3M17 10.500a2 2 0 1 0 0 3"/>')}</button>
      <button type="button" data-do="mute">${icon("loud", SPEAKER + '<path d="M15.500 9.500a3.500 3.500 0 0 1 0 5M18 7a7 7 0 0 1 0 10"/>')}${icon("muted", SPEAKER + '<path d="m16 10 4 4m0-4-4 4"/>')}</button>
      <input class="volume" type="range" min="0" max="1" step="0.05" value="1" aria-label="Volume">
      <button type="button" data-do="full">${icon("full", '<path d="M4 9V5h4M20 9V5h-4M4 15v4h4M20 15v4h-4"/>')}</button>
    </div>`));

  const find = (query) => player.querySelector(query);
  const seek = find(".seek"), volume = find(".volume"), clock = find(".clock"), caption = find(".caption"), cover = find(".cover");
  const button = (name) => find(`[data-do="${name}"]`);
  const track = video.textTracks[0];
  track.mode = "disabled";
  let captions = false, frame = 0, rest = 0;

  const time = (seconds) => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;
  const length = () => video.duration || Number(player.dataset.length);
  const fill = (range) => range.style.setProperty("--at", `${(range.value / range.max) * 100}%`);
  const name = (node, label, key) => { node.ariaLabel = label; node.title = `${label} (${key})`; };

  function position() {
    seek.max = length();
    seek.value = video.currentTime;
    seek.ariaValueText = `${time(video.currentTime)} of ${time(length())}`;
    fill(seek);
    const text = `${time(video.currentTime)} / ${time(length())}`;
    if (clock.textContent !== text) clock.textContent = text;
  }
  function run() {
    position();
    frame = video.paused ? 0 : requestAnimationFrame(run);
  }
  function state() {
    player.classList.toggle("playing", !video.paused);
    name(button("play"), video.paused ? "Play" : "Pause", "K");
    frame ||= requestAnimationFrame(run);
    wake();
  }
  function sound() {
    const quiet = video.muted || video.volume === 0;
    player.classList.toggle("quiet", quiet);
    name(button("mute"), quiet ? "Unmute" : "Mute", "M");
    volume.value = quiet ? 0 : video.volume;
    fill(volume);
  }
  function say() {
    const cue = captions && track.activeCues?.[0];
    caption.hidden = !cue;
    if (cue) caption.textContent = cue.text;
  }
  // In full screen the controls step aside while nobody moves.
  function wake() {
    clearTimeout(rest);
    player.classList.remove("idle");
    if (document.fullscreenElement === player && !video.paused) rest = setTimeout(() => player.classList.add("idle"), 2500);
  }

  const actions = {
    play: () => (video.paused ? video.play().catch(() => {}) : video.pause()),
    mute: () => {
      if (video.volume === 0) video.volume = 1, video.muted = false;
      else video.muted = !video.muted;
    },
    captions: () => {
      captions = !captions;
      track.mode = captions ? "hidden" : "disabled";  // Loaded, and drawn by us.
      button("captions").ariaPressed = captions;
      say();
    },
    full: () => {
      if (document.fullscreenElement) document.exitFullscreen();
      else if (player.requestFullscreen) player.requestFullscreen().catch(() => {});
      else video.webkitEnterFullscreen?.();  // iPhones only do the video itself.
    },
  };
  for (const each of player.querySelectorAll("[data-do]")) each.addEventListener("click", actions[each.dataset.do]);
  cover.addEventListener("click", actions.play);
  seek.addEventListener("input", () => { video.currentTime = seek.value; position(); });
  volume.addEventListener("input", () => { video.volume = volume.value; video.muted = false; });
  player.addEventListener("keydown", (event) => {
    if (event.ctrlKey || event.altKey || event.metaKey) return;
    const act = { k: "play", m: "mute", c: "captions", f: "full" }[event.key.toLowerCase()];
    const jump = event.target.type !== "range" && { ArrowLeft: -5, ArrowRight: 5 }[event.key];
    if (act) actions[act]();
    else if (jump) video.currentTime = Math.min(Math.max(video.currentTime + jump, 0), length());
    else return;
    event.preventDefault();
    wake();
  });
  player.addEventListener("pointermove", wake);
  document.addEventListener("fullscreenchange", () => {
    name(button("full"), document.fullscreenElement === player ? "Exit full screen" : "Full screen", "F");
    wake();
  });
  for (const event of ["play", "pause", "ended"]) video.addEventListener(event, state);
  for (const event of ["loadedmetadata", "seeked", "timeupdate"]) video.addEventListener(event, position);
  video.addEventListener("volumechange", sound);
  video.addEventListener("waiting", () => player.classList.add("waiting"));
  for (const event of ["playing", "canplay"]) video.addEventListener(event, () => player.classList.remove("waiting"));
  video.addEventListener("error", () => { video.controls = true; player.classList.remove("ready"); }, true);
  track.addEventListener("cuechange", say);

  name(button("full"), "Full screen", "F");
  button("captions").ariaPressed = false;
  name(button("play"), "Play", "K");
  sound();
  position();
})();
