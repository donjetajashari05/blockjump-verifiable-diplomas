// The 3D diploma card (_diploma_card.html): tilts towards the pointer or with the phone,
// a hologram band and the seal's tint follow the tilt, and click / tap / Enter / Space flips it.
// Without this script the card is flat (CSS), and the back opens with a link.
(function () {
  const MAX_Y = 14;  // degrees, left-right
  const MAX_X = 10;  // degrees, up-down
  const reduced = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  const clamp = (v, max) => Math.max(-max, Math.min(max, v));

  function init(root) {
    const card = root.querySelector(".dc-card");
    if (!card) return;
    root.classList.add("dc--3d");
    const hint = root.querySelector(".dc-hint");
    const tiltBtn = root.querySelector(".dc-tilt");
    const coarse = window.matchMedia && matchMedia("(pointer: coarse)").matches;
    if (hint && coarse) hint.textContent = "Tap the diploma to see the back";

    let tilt = { x: 0, y: 0 };
    let frame = 0;
    let rect = null;
    let flipped = false;

    // one style write per frame, only CSS custom properties (no layout reads here)
    function apply() {
      frame = 0;
      const t = tilt.y / MAX_Y;                     // -1 .. 1
      card.style.setProperty("--rx", tilt.x.toFixed(2) + "deg");
      card.style.setProperty("--ry", tilt.y.toFixed(2) + "deg");
      card.style.setProperty("--shine-x", (t * 70).toFixed(1) + "%");
      card.style.setProperty("--shine-o", (0.25 + Math.abs(t) * 0.6 + Math.abs(tilt.x / MAX_X) * 0.2).toFixed(2));
      card.style.setProperty("--hue", (40 + t * 120 + (tilt.x / MAX_X) * 60).toFixed(0));
    }
    function setTilt(x, y) {
      if (reduced) return;
      tilt = { x: clamp(x, MAX_X), y: clamp(y, MAX_Y) };
      if (!frame) frame = requestAnimationFrame(apply);
    }

    // ---------- pointer ----------
    if (!reduced) {
      card.addEventListener("pointerenter", (e) => {
        if (e.pointerType === "touch") return;
        rect = card.getBoundingClientRect();         // read once, not on every move
        card.classList.remove("is-resetting");
      });
      card.addEventListener("pointermove", (e) => {
        if (e.pointerType === "touch") return;
        if (!rect) rect = card.getBoundingClientRect();
        const px = (e.clientX - rect.left) / rect.width - 0.5;   // -0.5 .. 0.5
        const py = (e.clientY - rect.top) / rect.height - 0.5;
        const dir = flipped ? -1 : 1;                             // the back faces the other way
        setTilt(-py * 2 * MAX_X, px * 2 * MAX_Y * dir);
      });
      card.addEventListener("pointerleave", () => {
        rect = null;
        card.classList.add("is-resetting");          // smooth snap back
        setTilt(0, 0);
      });
      window.addEventListener("resize", () => { rect = null; });
    }

    // ---------- flip ----------
    function flip() {
      flipped = !flipped;
      if (!reduced) {
        card.classList.add("is-flipping");
        setTimeout(() => card.classList.remove("is-flipping"), 520);
      }
      card.classList.toggle("is-flipped", flipped);
      card.setAttribute("aria-pressed", String(flipped));
      card.setAttribute("aria-label", flipped ? card.dataset.labelBack : card.dataset.labelFront);
    }
    card.addEventListener("click", (e) => {
      if (e.target.closest("a")) return;
      if (root.classList.contains("uv-on")) return;   // the UV lamp is in use: no flipping
      flip();
    });
    card.addEventListener("keydown", (e) => {
      if ((e.key === "Enter" || e.key === " ") && !root.classList.contains("uv-on")) { e.preventDefault(); flip(); }
    });

    // ---------- phone tilt ----------
    if (reduced || !("DeviceOrientationEvent" in window)) return;
    let base = null;                                  // the way the phone is held at first = flat
    function onOrientation(e) {
      if (e.beta === null || e.gamma === null) return;
      if (base === null) base = e.beta;
      const dir = flipped ? -1 : 1;
      setTilt(-(e.beta - base) * 0.5, e.gamma * 0.5 * dir);
    }
    function listen() { window.addEventListener("deviceorientation", onOrientation); }
    const needsPermission = typeof DeviceOrientationEvent.requestPermission === "function";
    if (!needsPermission) {
      listen();                                       // Android / desktop: no prompt needed
    } else if (tiltBtn && coarse) {
      tiltBtn.hidden = false;                         // iOS 13+: ask only after a tap
      tiltBtn.addEventListener("click", () => {
        DeviceOrientationEvent.requestPermission()
          .then((answer) => { if (answer === "granted") listen(); })
          .catch(() => {})                            // denied or unavailable: ignore
          .finally(() => { tiltBtn.hidden = true; });
      });
    }
  }

  document.querySelectorAll(".dc").forEach(init);
})();
