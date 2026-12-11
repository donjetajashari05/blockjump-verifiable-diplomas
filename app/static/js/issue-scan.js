// Issue page: scan the paper diploma (photo or scan), read its text (OCR, Albanian + English)
// and fill in the form. Paper diplomas have no QR code, so the details are recognised from
// the printed text; the staff member checks them before issuing. The image itself is sent
// with the form and kept with the diploma record.
(function () {
  const form = document.getElementById("issue-form");
  const status = document.getElementById("scan-status");
  const card = document.getElementById("scan");
  const drop = document.getElementById("scan-drop");
  const preview = document.getElementById("scan-preview");
  const empty = document.getElementById("scan-empty");
  const video = document.getElementById("scan-video");
  const progress = document.getElementById("scan-progress");
  const fileInput = document.getElementById("scan-file");
  const upload = document.getElementById("scan-upload");
  const camBtn = document.getElementById("scan-camera");
  const captureBtn = document.getElementById("scan-capture");
  const cancelBtn = document.getElementById("scan-cancel");
  let stream = null;
  let worker = null;

  function say(text, kind) {
    status.textContent = text;
    card.classList.toggle("scan--ok", kind === "ok");
    card.classList.toggle("scan--bad", kind === "bad");
  }
  function setProgress(p) {
    progress.hidden = p === null;
    if (p !== null) progress.firstElementChild.style.width = Math.round(p * 100) + "%";
  }

  // ---------- reading the diploma text ----------

  const SMALL = new Set(["i", "e", "të", "dhe", "së", "of", "and", "the", "for", "në"]);
  function titleCase(s) {
    if (s !== s.toUpperCase()) return s;
    const words = s.split(/\s+/);
    if (words.length === 1 && words[0].length <= 4) return s;  // "UBT" stays an acronym
    return words.map((w, i) => {
      const l = w.toLowerCase();
      return i > 0 && SMALL.has(l) ? l : l.charAt(0).toUpperCase() + l.slice(1);
    }).join(" ");
  }
  // OCR often reads a capital I as "|": fix it between words, then tidy up
  const clean = (s) => s.replace(/(^|\s)\|(?=\s)/g, "$1I").replace(/[|_~*]+/g, " ").replace(/\s{2,}/g, " ").trim();

  // ---------- the graduate's name ----------
  // Words that are never part of a person's name on a diploma.
  const NOT_NAME = /universitet|university|fakultet|faculty|kolegj|college|diplom|program|niveli|nota|data|rektor|dekan|republik|kosov|ministri|bachelor|master|doktor|jepet|certif|shkenc|inxhinier|ekonomi|juridik|mjeksi|\bubt\b|\bnr\b/i;
  const LABEL = /(?:emri\s+(?:dhe|e)\s+mbiemri|emri\s+mbiemri|mbiemri\s+(?:dhe|e)\s+emri|i\s+diplomuari|e\s+diplomuara|studentit|studentes|studenti|studentja|full\s+name|student|name|emri)\s*[:\-]\s*(.+)/i;
  const MARKER = /(?:^|\s)(?:[ile1|]\s?jepet|lëshohet\s+për|certif(?:y|ies)\s+that|awarded\s+to|is\s+awarded)\b[\s:,-]*/i;

  // "arta krasniqi." -> "Arta Krasniqi" when it looks like 2-4 words of letters
  function asName(l) {
    if (!l) return null;
    const s = l.replace(/[^\p{L}' .-]/gu, " ").replace(/\s{2,}/g, " ").replace(/^[\s.'-]+|[\s.'-]+$/g, "");
    const words = s.split(" ").filter(Boolean);
    if (words.length < 2 || words.length > 4 || words.some((w) => w.replace(/[.'-]/g, "").length < 2)) return null;
    if (NOT_NAME.test(s)) return null;
    return s === s.toLowerCase() || s === s.toUpperCase()
      ? words.map((w) => w.charAt(0).toUpperCase() + w.slice(1).toLowerCase()).join(" ")
      : s;
  }

  function findName(lines, sized) {
    // 1. "Emri dhe mbiemri: Arta Krasniqi", "Studenti: ..."
    for (const l of lines) {
      const m = l.match(LABEL);
      if (m && asName(m[1])) return asName(m[1]);
    }
    // 2. "I jepet Arta Krasniqi" on one line, or the name on one of the next lines
    const at = lines.findIndex((l) => MARKER.test(l));
    if (at >= 0) {
      const rest = asName(lines[at].split(MARKER).pop());
      if (rest) return rest;
      for (const l of lines.slice(at + 1, at + 4)) if (asName(l)) return asName(l);
    }
    // 3. the line after the "DIPLOMË" title
    const title = lines.findIndex((l) => /^diplom/i.test(l));
    if (title >= 0) for (const l of lines.slice(title + 1, title + 4)) if (asName(l)) return asName(l);
    // 4. the name is usually the biggest text on the diploma
    const biggest = sized.filter((x) => asName(x.text)).sort((a, b) => b.h - a.h)[0];
    return biggest ? asName(biggest.text) : null;
  }

  // every recognised line with its height in pixels (Tesseract layout output)
  function linesWithSize(data) {
    const out = [];
    const add = (l) => l && l.text && l.bbox && out.push({ text: clean(l.text), h: l.bbox.y1 - l.bbox.y0 });
    (data.blocks || []).forEach((b) => (b.paragraphs || []).forEach((p) => (p.lines || []).forEach(add)));
    if (!out.length) (data.lines || []).forEach(add);
    return out;
  }

  function parse(text, sized = []) {
    const lines = text.split(/\r?\n/).map(clean).filter((l) => l.length > 1);
    const all = lines.join("\n");
    const out = {};
    const after = (re) => { const m = all.match(re); return m ? clean(m[1]) : null; };

    // diploma number: "Nr. UP-FIEK-2025-00123" or any CODE-CODE-1234 pattern
    out.diplomaNumber = after(/\b(?:nr|no|numri|number)\b\.?\s*[:#]?\s*([A-Z0-9]{2,}(?:[-\/][A-Z0-9]+)+)/i)
      || (all.match(/\b[A-Z]{2,}(?:-[A-Z0-9]+){2,}\b/) || [])[0] || null;

    // institution and faculty: lines that name them
    const inst = lines.find((l) => /universitet|university|kolegj|college|\bUBT\b|akademi/i.test(l) && !/fakultet|faculty/i.test(l));
    if (inst) out.institution = titleCase(inst);
    out.holder = findName(lines, sized);

    const under = inst ? lines[lines.indexOf(inst) + 1] : null;
    const fac = lines.find((l) => /fakultet|faculty/i.test(l))
      // otherwise the line under the institution, unless it is the title, a "label: value" line
      // or the graduate's name
      || (under && !/diplom|jepet|:/i.test(under) && asName(under) !== out.holder ? under : null);
    if (fac) out.faculty = titleCase(fac);

    out.program = after(/(?:programit|programi|drejtimi|study programme|programme|program)\s*[:\-]?\s*([^\n]+)/i);

    const deg = all.match(/\b(bachelor|baçelor|master|doktor(?:aturë|atë)?|ph\.?\s?d)\b/i);
    if (deg) {
      const d = deg[1].toLowerCase();
      out.degree = d.startsWith("ba") ? "Bachelor" : d.startsWith("ma") ? "Master" : "PhD";
    }

    const g = after(/(?:nota(?:\s+mesatare)?|average grade|grade|gpa)\s*[:\-]?\s*(\d{1,2}[.,]\d{1,2}|10)\b/i);
    if (g) out.grade = g.replace(",", ".");

    let m = all.match(/\b(\d{4})-(\d{2})-(\d{2})\b/);
    if (m) out.graduationDate = `${m[1]}-${m[2]}-${m[3]}`;
    else if ((m = all.match(/\b(\d{1,2})[.\/](\d{1,2})[.\/](\d{4})\b/))) {
      out.graduationDate = `${m[3]}-${m[2].padStart(2, "0")}-${m[1].padStart(2, "0")}`;
    }
    Object.keys(out).forEach((k) => { if (!out[k]) delete out[k]; });
    return out;
  }

  function fill(found) {
    form.querySelectorAll(".autofilled").forEach((el) => el.classList.remove("autofilled"));
    Object.entries(found).forEach(([name, value]) => {
      // The institution field is fixed by the sign-in: what the scan reads goes to
      // paperInstitution, and issue-accreditation.js checks that it is the same institution.
      const el = name === "institution" && form.elements.paperInstitution
        ? form.elements.paperInstitution : form.elements[name];
      if (!el) return;
      el.value = value;
      el.classList.add("autofilled");
    });
    if (window.onIssueFormFilled) window.onIssueFormFilled();  // institution card + pre-checks
    return Object.keys(found).length;
  }

  async function read(canvas) {
    if (!window.Tesseract) {
      say("✕ Reading needs an internet connection. Fill in the form by hand.", "bad");
      return;
    }
    say("Reading the diploma… the first time this takes a few seconds.");
    setProgress(0);
    try {
      if (!worker) {
        worker = await Tesseract.createWorker(["sqi", "eng"], 1, {
          logger: (m) => { if (m.status === "recognizing text") setProgress(m.progress); },
        });
      }
      const recognize = async (c) => {
        const { data } = await worker.recognize(c, {}, { text: true, blocks: true });
        return parse(data.text, linesWithSize(data));
      };
      const found = await recognize(canvas);
      // Very large text (the graduate's name) is often skipped at full size, and small text
      // is lost when shrunk: if anything is missing, read a smaller copy and fill the gaps.
      for (const size of [700, 500]) {
        if (Object.keys(found).length >= 8 || Math.max(canvas.width, canvas.height) <= size) continue;
        say("Reading the diploma again to find the missing details…");
        setProgress(0);
        const more = await recognize(shrink(canvas, size));
        for (const [k, v] of Object.entries(more)) {
          if (!found[k] && !(k === "faculty" && v === found.holder)) found[k] = v;
        }
      }
      const n = fill(found);
      if (n === 0) say("✕ No details could be read. Try a sharper, straight photo, or fill in the form by hand.", "bad");
      else if (n < 8) say(`✓ ${n} of 8 details filled in (highlighted). Complete the rest and check everything.`, "ok");
      else say("✓ All details filled in (highlighted). Check them before issuing.", "ok");
    } catch (e) {
      say("✕ The diploma could not be read. Fill in the form by hand.", "bad");
    } finally {
      setProgress(null);
    }
  }

  // ---------- image in: keep it, show it, read it ----------

  function keep(blob) {
    // attach the image to the form so it is saved with the diploma
    try {
      const dt = new DataTransfer();
      dt.items.add(new File([blob], "paper-diploma.jpg", { type: blob.type || "image/jpeg" }));
      upload.files = dt.files;
    } catch (e) { /* older browsers: the scan is just not kept */ }
  }

  function toCanvas(img) {
    // ~2000 px wide: big photos are shrunk, small ones enlarged so small print can be read
    const max = 2000;
    const k = max / Math.max(img.width || img.videoWidth, img.height || img.videoHeight);
    const c = document.createElement("canvas");
    c.width = Math.round((img.width || img.videoWidth) * k);
    c.height = Math.round((img.height || img.videoHeight) * k);
    c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
    return c;
  }

  function shrink(canvas, max) {
    const k = max / Math.max(canvas.width, canvas.height);
    const c = document.createElement("canvas");
    c.width = Math.round(canvas.width * k);
    c.height = Math.round(canvas.height * k);
    c.getContext("2d").drawImage(canvas, 0, 0, c.width, c.height);
    return c;
  }

  function show(src) {
    preview.src = src;
    preview.hidden = false;
    empty.hidden = true;
    video.hidden = true;
  }

  function useFile(file) {
    if (!file || !file.type.startsWith("image/")) { say("✕ Choose a photo or scanned image of the diploma.", "bad"); return; }
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => { show(url); keep(file); read(toCanvas(img)); };
    img.onerror = () => say("✕ This image could not be opened.", "bad");
    img.src = url;
  }

  fileInput.addEventListener("change", () => { useFile(fileInput.files[0]); fileInput.value = ""; });
  ["dragover", "dragenter"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((t) => drop.addEventListener(t, () => drop.classList.remove("over")));
  drop.addEventListener("drop", (e) => { e.preventDefault(); useFile(e.dataTransfer.files[0]); });

  // ---------- camera ----------

  function cameraMode(on) {
    video.hidden = !on;
    captureBtn.hidden = cancelBtn.hidden = !on;
    camBtn.hidden = on;
    if (on) { preview.hidden = true; empty.hidden = true; }
    else if (preview.hidden) empty.hidden = false;
  }
  function stopCamera() {
    if (stream) stream.getTracks().forEach((t) => t.stop());
    stream = null;
    cameraMode(false);
  }

  camBtn.addEventListener("click", async () => {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      say("✕ The camera is not available here. Use \"Upload scan\" instead.", "bad");
      return;
    }
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment", width: { ideal: 1920 } } });
    } catch (e) {
      say("✕ The camera could not be opened. Allow camera access, or use \"Upload scan\".", "bad");
      return;
    }
    video.srcObject = stream;
    cameraMode(true);
    await video.play();
    say("Hold the whole diploma in front of the camera, then press Capture.");
  });

  captureBtn.addEventListener("click", () => {
    const c = toCanvas(video);
    stopCamera();
    show(c.toDataURL("image/jpeg", 0.9));
    c.toBlob((b) => b && keep(b), "image/jpeg", 0.9);
    read(c);
  });
  cancelBtn.addEventListener("click", () => { stopCamera(); say("Camera closed."); });

  // edited fields are no longer "read from the scan"
  form.addEventListener("input", (e) => e.target.classList.remove("autofilled"));
})();
