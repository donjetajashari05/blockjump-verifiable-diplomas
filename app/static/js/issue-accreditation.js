// Issue page: show the issuing institution's KAA accreditation and pre-check the form
// (accreditation exists and matches the chain, valid today, program covered, number not issued).
// The accreditations come from the server (live from the Registry); the server checks all of
// this again on submit, so this is only for the person filling in the form.
(function () {
  const form = document.getElementById("issue-form");
  const dataEl = document.getElementById("accreditations-data");
  if (!form || !dataEl) return;
  const accs = JSON.parse(dataEl.textContent);
  const issued = new Set(JSON.parse(document.getElementById("issued-numbers").textContent)
    .map((n) => String(n).toLowerCase()));
  const card = document.getElementById("inst-card");
  const datalist = document.getElementById("accredited-programs");
  const ORDER = ["accredited", "not_yet_valid", "expired", "revoked", "tampered", "invalid", "error", "missing"];

  // like app/institutions.py _normalize(): no accents, no case
  const norm = (s) => String(s || "").normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase().trim();

  // like app/accounts.py name_key(): also no punctuation or small words, so a name read from a
  // scan ("Universiteti Prishtinës", "UBT") still matches the signed-in institution
  const SMALL = new Set(["i", "e", "te", "dhe", "se", "ne", "of", "the", "and", "for"]);
  const nameKey = (s) => norm(s).replace(/[^a-z0-9]+/g, " ").split(" ")
    .filter((w) => w && !SMALL.has(w)).sort().join(" ");
  const ownEl = document.getElementById("own-names");
  const ownNames = new Set(ownEl ? JSON.parse(ownEl.textContent) : []);

  function best(institution) {
    const key = norm(institution);
    if (!key) return null;
    const found = accs.filter((a) => a.norm === key);
    found.sort((a, b) => ORDER.indexOf(a.state) - ORDER.indexOf(b.state));
    return found[0] || null;
  }

  // The accreditation id the server will put in the diploma (used to hash the same JSON).
  window.accreditationFor = (institution) => {
    const a = best(institution);
    return a && a.state === "accredited" ? a.id : null;
  };

  const short = (id) => { const a = id.split(":").pop(); return `urn:tar:…:${a.slice(0, 6)}…${a.slice(-4)}`; };

  function setCheck(name, state) {
    const li = document.querySelector(`#prechecks [data-check="${name}"]`);
    li.className = state ? "is-" + state : "";
  }

  function update() {
    const institution = form.elements.institution.value;
    const program = form.elements.program.value;
    const number = form.elements.diplomaNumber.value.trim().toLowerCase();
    const a = best(institution);
    const $ = (id) => document.getElementById(id);
    const pill = $("inst-pill");

    datalist.replaceChildren(...((a && a.programs) || []).map((p) => Object.assign(document.createElement("option"), { value: p })));

    if (!institution.trim()) {
      card.dataset.state = "empty";
      $("inst-code").textContent = "?";
      $("inst-name").textContent = "Fill in or scan the institution";
      $("inst-detail").textContent = "Only institutions accredited by the KAA can issue diplomas.";
      pill.hidden = true;
    } else if (!a) {
      card.dataset.state = "bad";
      $("inst-code").textContent = "!";
      $("inst-name").textContent = institution.trim();
      $("inst-detail").textContent = "Not on the KAA list of accredited institutions: diplomas cannot be issued.";
      pill.hidden = false; pill.className = "pill pill--bad"; pill.textContent = "Not accredited";
    } else {
      const ok = a.state === "accredited";
      card.dataset.state = ok ? "ok" : "bad";
      $("inst-code").textContent = a.code || "?";
      $("inst-name").textContent = a.institution;
      const why = { revoked: `revoked on ${a.revokedAt || "—"}`, expired: `expired on ${a.validUntil}`,
                    not_yet_valid: `valid only from ${a.validFrom}`, missing: "missing on the blockchain",
                    tampered: "does not match the blockchain", invalid: "not a KAA record", error: "could not be checked" };
      $("inst-detail").textContent = `Accreditation ${short(a.id)} · ` +
        (ok ? `valid until ${a.validUntil}` : why[a.state] || a.state);
      pill.hidden = false;
      pill.className = "pill " + (ok ? "pill--kaa" : "pill--bad");
      pill.textContent = ok ? "Accredited by KAA" : "Cannot issue";
    }

    // The paper diploma must be from the signed-in institution (the server checks this too).
    const paper = form.elements.paperInstitution ? form.elements.paperInstitution.value.trim() : "";
    const foreign = paper && !ownNames.has(nameKey(paper));
    if (foreign) {
      card.dataset.state = "bad";
      $("inst-code").textContent = "!";
      $("inst-detail").textContent = `This diploma was issued by ${paper}. You are signed in as ` +
        `${institution} and can only issue your own institution's diplomas.`;
      pill.hidden = false; pill.className = "pill pill--bad"; pill.textContent = "Not your diploma";
    }
    const btn = document.getElementById("issue-btn");
    if (btn) {
      if (foreign) { btn.disabled = true; btn.dataset.blocked = "1"; }
      else if (btn.dataset.blocked) { btn.disabled = false; delete btn.dataset.blocked; }
    }
    setCheck("paper", !paper ? "" : foreign ? "fail" : "ok");

    setCheck("exists", !institution.trim() ? "" : a && a.fingerprint_ok && !["missing", "tampered", "invalid"].includes(a.state) ? "ok" : "fail");
    setCheck("valid", !a ? "" : a.state === "accredited" ? "ok" : "fail");
    const covered = a && program.trim() && a.programs.some((p) => norm(p) === norm(program));
    setCheck("program", !a || !program.trim() ? "" : covered ? "ok" : "fail");
    setCheck("number", !number ? "" : issued.has(number) ? "fail" : "ok");
    const help = document.getElementById("program-help");
    if (help) help.textContent = a && a.programs.length
      ? "Accredited programs: " + a.programs.join(", ")
      : "Only programs in the institution's accreditation";
  }

  window.onIssueFormFilled = update;
  form.addEventListener("input", update);
  form.addEventListener("change", update);
  update();
})();
