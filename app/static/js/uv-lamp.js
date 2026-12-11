// UV lamp on the verification result: the pointer (or a finger) becomes a violet light that
// reveals a hidden security layer over the diploma, like a banknote under UV light. The layer
// (.uv-layer, built by the server from the TAR on the blockchain) shows the TAR, its checksum,
// version and KAA accreditation, and a red "≠ blockchain: <value>" next to every field of the
// shown diploma that differs from what was registered.
(function () {
  const root = document.querySelector(".dc");
  const layer = root && root.querySelector(".uv-layer");
  if (!layer) return;
  const face = root.querySelector(".dc-front");
  const card = root.querySelector(".dc-card");
  const toggle = root.querySelector(".uv-toggle");
  const fullBtn = root.querySelector(".uv-full");
  const hint = root.querySelector(".uv-hint");
  const OFF = "-999px";
  let frame = 0;
  let pending = null;

  // ---------- the light follows the pointer ----------
  // Layout coordinates inside the front face: the layer and the labels tilt with the card,
  // so only the pointer has to be mapped into the face.
  function moveLight(clientX, clientY) {
    pending = { clientX, clientY };
    if (frame) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      const r = face.getBoundingClientRect();
      const x = (pending.clientX - r.left) * (face.offsetWidth / r.width);
      const y = (pending.clientY - r.top) * (face.offsetHeight / r.height);
      face.style.setProperty("--uv-x", x.toFixed(1) + "px");
      face.style.setProperty("--uv-y", y.toFixed(1) + "px");
    });
  }
  function hideLight() {
    face.style.setProperty("--uv-x", OFF);
    face.style.setProperty("--uv-y", OFF);
  }
  hideLight();

  face.addEventListener("pointermove", (e) => { if (isOn()) moveLight(e.clientX, e.clientY); });
  face.addEventListener("pointerdown", (e) => {          // a finger: start where it touches
    if (!isOn()) return;
    if (e.pointerType === "touch") e.preventDefault();
    moveLight(e.clientX, e.clientY);
  });
  face.addEventListener("pointerleave", () => { if (isOn()) hideLight(); });

  // ---------- red labels next to the fields that differ ----------
  // offsetLeft/offsetTop are layout positions, not screen positions, so the labels stay next
  // to their field at any card size and while the 3D card is tilted.
  function offsetIn(el, ancestor) {
    let x = 0, y = 0;
    for (let n = el; n && n !== ancestor; n = n.offsetParent) { x += n.offsetLeft; y += n.offsetTop; }
    return { x, y };
  }
  function placeLabels() {
    const W = face.offsetWidth;
    const placed = [];                                   // boxes already used, to avoid overlaps
    const overlaps = (b) => placed.some((o) => b.left < o.left + o.w + 3 && o.left < b.left + b.w + 3 &&
                                               b.top < o.top + o.h + 2 && o.top < b.top + b.h + 2);
    // top to bottom, so a label pushed down does not jump over the next field's label
    const items = [...layer.querySelectorAll(".uv-miss")].map((label) => {
      const field = face.querySelector(`[data-field="${label.dataset.for}"]`);
      return { label, field, p: field ? offsetIn(field, face) : null };
    }).sort((a, b) => (a.p ? a.p.y : -1) - (b.p ? b.p.y : -1) || (a.p ? a.p.x : 0) - (b.p ? b.p.x : 0));
    let spare = 0;                                       // labels whose field is not shown
    items.forEach(({ label, field, p }) => {
      const w = label.offsetWidth, h = label.offsetHeight;
      let left, top;
      if (!field) {
        left = 8; top = 8 + spare++ * (h + 3);
      } else {
        left = p.x + field.offsetWidth + 6;
        top = p.y + (field.offsetHeight - h) / 2;
        if (left + w > W - 6) {                          // no room on the right: under the field
          left = Math.max(6, Math.min(p.x, W - w - 6));
          top = p.y + field.offsetHeight + 2;
        }
      }
      const box = { left, top, w, h };
      for (let i = 0; i < 12 && overlaps(box); i++) box.top += h + 3;   // move down until free
      placed.push(box);
      label.style.left = box.left + "px";
      label.style.top = box.top + "px";
    });
  }

  // ---------- on / off ----------
  const isOn = () => root.classList.contains("uv-on");
  function setOn(on) {
    if (on && card.classList.contains("is-flipped")) card.click();   // the layer is on the front
    root.classList.toggle("uv-on", on);
    toggle.setAttribute("aria-pressed", String(on));
    toggle.textContent = on ? "Turn off UV light" : "🔦 Check with UV light";
    fullBtn.hidden = hint.hidden = !on;
    if (on) placeLabels();
    else { hideLight(); setFull(false); }
  }
  function setFull(full) {
    root.classList.toggle("uv-full-on", full);
    fullBtn.setAttribute("aria-pressed", String(full));
    fullBtn.textContent = full ? "Use the light again" : "Show the whole UV layer";
  }

  toggle.addEventListener("click", () => setOn(!isOn()));
  fullBtn.addEventListener("click", () => setFull(!root.classList.contains("uv-full-on")));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && isOn()) setOn(false); });
  window.addEventListener("resize", () => { if (isOn()) placeLabels(); });
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(placeLabels);
  placeLabels();
})();
