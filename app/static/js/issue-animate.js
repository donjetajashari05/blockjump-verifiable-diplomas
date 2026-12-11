// Issue page: show the registration step by step instead of a blank wait.
// The browser builds the exact JSON the server registers (see build_diploma() and validate()
// in app/main.py), canonicalises it (JCS) and hashes it (SHA-256) BEFORE sending. The form
// is then posted in JSON mode; when the Registry answers, the contract address and block are
// shown, and the browser's fingerprint is compared with the checksum the Registry stored.
// Without JavaScript the form posts the classic way. jcs() and sha256Hex(): fingerprint.js.
(function () {
  const form = document.getElementById("issue-form");
  if (!form || !window.fetch) return;
  const btn = document.getElementById("issue-btn");
  const FIELDS = ["diplomaNumber", "holder", "institution", "faculty",
                  "program", "degree", "graduationDate", "grade"];
  const reduced = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  const STEP_MS = 400;
  const wait = (ms) => new Promise((r) => setTimeout(r, reduced ? 0 : ms));

  const STEPS = [
    ["Diploma data", "The details that will be registered"],
    ["Canonicalised (JCS)", "One exact way of writing the data (RFC 8785)"],
    ["SHA-256 fingerprint", "Computed in this browser, before sending"],
    ["Smart contract", "Deployed on the blockchain for this diploma"],
    ["Block", "The block that holds the registration"],
  ];

  // Same values the server registers: trimmed fields, grade with a decimal point.
  function payload() {
    const d = { type: "Diploma" };
    FIELDS.forEach((f) => {
      let v = String(form.elements[f].value || "").trim();
      if (f === "grade") v = v.replaceAll(",", ".");
      d[f] = v;
    });
    d.status = "valid";
    // the server adds the link to the institution's KAA accreditation (main.build_diploma)
    const acc = window.accreditationFor ? window.accreditationFor(d.institution) : null;
    if (acc) d.accreditation = acc;
    return d;
  }

  // ---------- panel ----------
  let panel = null;
  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  };

  function buildPanel() {
    panel = el("div", "chain-overlay");
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-modal", "true");
    panel.setAttribute("aria-label", "Registering the diploma on the blockchain");
    const card = el("div", "chain-card");
    card.append(el("h2", "", "Registering on the blockchain"),
                el("p", "card__sub", "Each step shows the real value. Please keep this page open."));
    const list = el("ol", "chain-steps");
    STEPS.forEach(([title, sub], i) => {
      const li = el("li", "chain-step");
      const icon = el("span", "chain-step__icon", String(i + 1));
      const body = el("div", "chain-step__body");
      body.append(el("strong", "", title), el("span", "chain-step__sub", sub), el("code", "chain-step__value", ""));
      li.append(icon, body);
      list.append(li);
    });
    const final = el("p", "chain-final");
    final.setAttribute("aria-live", "polite");
    card.append(list, final);
    panel.append(card);
    document.body.append(panel);
  }

  const stepEl = (i) => panel.querySelectorAll(".chain-step")[i];

  function setState(i, state) {
    const li = stepEl(i);
    li.classList.remove("is-running", "is-done", "is-failed");
    if (state) li.classList.add("is-" + state);
    li.querySelector(".chain-step__icon").textContent =
      state === "done" ? "✓" : state === "failed" ? "✕" : state === "running" ? "" : String(i + 1);
  }

  async function type(i, text) {
    const code = stepEl(i).querySelector(".chain-step__value");
    if (reduced) { code.textContent = text; return; }
    const chunks = 20;
    for (let k = 1; k <= chunks; k++) {
      code.textContent = text.slice(0, Math.ceil((text.length * k) / chunks));
      await new Promise((r) => setTimeout(r, STEP_MS / chunks));
    }
  }

  async function runStep(i, text) {
    setState(i, "running");
    await type(i, text);
    setState(i, "done");
  }

  function final(text, ok) {
    const p = panel.querySelector(".chain-final");
    p.textContent = text;
    p.className = "chain-final " + (ok ? "chain-final--ok" : "chain-final--bad");
  }

  function closePanel() {
    if (panel) panel.remove();
    panel = null;
  }

  // ---------- errors in the page's flash style ----------
  function showErrors(errors) {
    const main = document.querySelector("main");
    main.querySelectorAll(".flash").forEach((f) => f.remove());
    errors.slice().reverse().forEach((msg) => main.prepend(el("div", "flash error", msg)));
    window.scrollTo({ top: 0, behavior: reduced ? "auto" : "smooth" });
  }

  function unlock() {
    btn.disabled = false;
    btn.textContent = "Issue diploma";
  }

  const truncate = (s, n) => (s.length > n ? s.slice(0, n) + "…" : s);

  // ---------- submit ----------
  form.addEventListener("submit", async (e) => {
    if (e.defaultPrevented) return;          // invalid form, or a registration already running
    e.preventDefault();
    btn.disabled = true;                     // the Registry takes one registration at a time
    btn.textContent = "Issuing…";

    const data = payload();
    const canonical = jcs(data);
    const hash = await sha256Hex(canonical);

    // send now; steps 1-3 animate while the Registry works
    const url = form.getAttribute("action") || window.location.pathname;
    const request = fetch(url, {
      method: "POST",
      body: new FormData(form),
      headers: { Accept: "application/json" },
    }).then(async (r) => {
      let body = null;
      try { body = await r.json(); } catch (err) { /* not JSON: handled below */ }
      return body || { ok: false, errors: [`The server answered with an error (${r.status}). Try again.`] };
    }).catch(() => ({ ok: false, errors: ["The server could not be reached. Check that the app is running."] }));

    buildPanel();
    await runStep(0, `${data.holder} · ${data.diplomaNumber} · grade ${data.grade}`);
    await wait(120);
    await runStep(1, truncate(canonical, 80));
    await wait(120);
    await runStep(2, hash);
    await wait(120);
    setState(3, "running");
    stepEl(3).querySelector(".chain-step__value").textContent = "waiting for the Registry…";

    const res = await request;
    if (!res.ok) {
      closePanel();
      showErrors(res.errors || ["The diploma could not be issued."]);
      unlock();
      return;
    }

    const address = String(res.id).split(":").pop();
    await runStep(3, address);
    await wait(120);
    await runStep(4, res.block === null || res.block === undefined ? "—" : `#${res.block}`);

    if (String(res.checksum).toLowerCase() === hash) {
      final("✓ Registered on the blockchain – fingerprints match", true);
      await new Promise((r) => setTimeout(r, 1200));
      // the diploma page may take a moment: say so, and give a link in case it does not open
      const opening = el("p", "chain-opening", "Opening the diploma page… ");
      const link = el("a", "", "Open it now");
      link.href = res.redirect;
      opening.append(link);
      panel.querySelector(".chain-card").append(opening);
      window.location.href = res.redirect;
    } else {
      // Must never happen: the browser and the Registry hashed different bytes.
      setState(2, "failed");
      final(`✕ Fingerprints do not match. Browser: ${hash.slice(0, 16)}…  Registry: ${String(res.checksum).slice(0, 16)}…`, false);
      const link = el("a", "text-link", "Open the diploma page");
      link.href = res.redirect;
      panel.querySelector(".chain-card").append(link);
    }
  });
})();
