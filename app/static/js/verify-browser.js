// The result page checks the fingerprint on the device that opened it: the browser
// canonicalises the diploma (JCS), hashes it (SHA-256) and reads the checksums straight
// from the TAR smart contract, without trusting our server. "Try to fake it" changes the
// grade locally and shows the fingerprint no longer matching; nothing is sent anywhere.

// RFC 8785: keys sorted by UTF-16 code units, no whitespace; JSON.stringify already
// writes strings and numbers the way JCS requires.
function jcs(value) {
  if (Array.isArray(value)) return "[" + value.map(jcs).join(",") + "]";
  if (value !== null && typeof value === "object") {
    return "{" + Object.keys(value).sort()
      .map((k) => JSON.stringify(k) + ":" + jcs(value[k])).join(",") + "}";
  }
  return JSON.stringify(value);
}

// crypto.subtle only exists on https or localhost; a phone on http://<laptop IP> needs the fallback.
async function sha256Hex(text) {
  const bytes = new TextEncoder().encode(text);
  if (window.crypto && crypto.subtle) {
    const digest = await crypto.subtle.digest("SHA-256", bytes);
    return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
  }
  return sha256Fallback(bytes);
}

function sha256Fallback(bytes) {
  const K = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2];
  const H = [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19];
  const len = bytes.length;
  const padded = new Uint8Array(((len + 9 + 63) >> 6) << 6);
  padded.set(bytes);
  padded[len] = 0x80;
  const view = new DataView(padded.buffer);
  view.setUint32(padded.length - 4, len * 8);
  view.setUint32(padded.length - 8, Math.floor(len / 0x20000000));
  const rotr = (x, n) => (x >>> n) | (x << (32 - n));
  const w = new Uint32Array(64);
  for (let off = 0; off < padded.length; off += 64) {
    for (let i = 0; i < 16; i++) w[i] = view.getUint32(off + i * 4);
    for (let i = 16; i < 64; i++) {
      const s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >>> 3);
      const s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >>> 10);
      w[i] = (w[i - 16] + s0 + w[i - 7] + s1) >>> 0;
    }
    let [a, b, c, d, e, f, g, h] = H;
    for (let i = 0; i < 64; i++) {
      const t1 = (h + (rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25)) + ((e & f) ^ (~e & g)) + K[i] + w[i]) >>> 0;
      const t2 = ((rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22)) + ((a & b) ^ (a & c) ^ (b & c))) >>> 0;
      [h, g, f, e, d, c, b, a] = [g, f, e, (d + t1) >>> 0, c, b, a, (t1 + t2) >>> 0];
    }
    [a, b, c, d, e, f, g, h].forEach((v, i) => { H[i] = (H[i] + v) >>> 0; });
  }
  return H.map((v) => v.toString(16).padStart(8, "0")).join("");
}

async function ethCall(rpcUrl, to, data) {
  const resp = await fetch(rpcUrl, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "eth_call", params: [{ to, data }, "latest"] }),
  });
  const json = await resp.json();
  if (json.error || !json.result || json.result === "0x") throw new Error("could not read the smart contract");
  return json.result;
}

async function contractChecksums(rpcUrl, address) {
  const total = parseInt(await ethCall(rpcUrl, address, "0x0644f83a"), 16); // totalVersions()
  const sums = [];
  for (let v = 0; v < total; v++) {
    const arg = v.toString(16).padStart(64, "0");
    sums.push((await ethCall(rpcUrl, address, "0x4c9c2757" + arg)).slice(2).toLowerCase()); // getChecksum(v)
  }
  return sums;
}

// Default: the chain on the same host as this page, port 8545. From the laptop that is
// localhost; from a phone it is the laptop's Wi-Fi address.
function rpcUrl(card) {
  return card.dataset.rpc || location.protocol + "//" + location.hostname + ":8545";
}

// "8.7" -> "9.8", "9.5" -> "8.4": always a different, plausible grade.
function fakeGrade(grade) {
  const n = parseFloat(String(grade).replace(",", "."));
  if (Number.isNaN(n)) return String(grade) + "0";
  return (n < 9 ? n + 1.1 : n - 1.1).toFixed(1);
}

function init() {
  const card = document.getElementById("fingerprint");
  if (!card) return;
  const $ = (id) => document.getElementById(id);
  const original = JSON.parse($("diploma-data").textContent);
  let sums = JSON.parse($("chain-sums").textContent);
  let readByBrowser = false;
  const verdict = $("verdict");
  const verdictHtml = verdict.innerHTML;
  const verdictClass = verdict.className;

  async function show(diploma) {
    const hash = await sha256Hex(jcs(diploma));
    const index = sums.indexOf(hash);
    const shown = index >= 0 ? index : sums.length - 1;
    $("label-local").textContent = "Computed on this device";
    $("hash-local").textContent = hash;
    $("hash-local").classList.toggle("hashbox--ok", index >= 0);
    $("hash-local").classList.toggle("hashbox--bad", index < 0);
    $("label-chain").textContent = "Stored on-chain · getChecksum(" + shown + ")";
    $("hash-chain").textContent = sums[shown] || "—";
    $("fp-result").textContent = index >= 0 ? "✓ Fingerprints match" : "✕ Fingerprints do not match";
    $("fp-result").className = "fp-result " + (index >= 0 ? "fp-result--ok" : "fp-result--bad");
    $("fp-source").textContent = readByBrowser
      ? "Computed by this browser and compared with the smart contract, read directly from the blockchain."
      : "Computed by this browser. The blockchain could not be reached from this device, so the on-chain value read by the server is shown.";
  }

  (async () => {
    try {
      sums = await contractChecksums(rpcUrl(card), card.dataset.contract);
      readByBrowser = true;
    } catch (err) { /* keep the values the server read */ }
    await show(original);
  })();

  const fakeBtn = $("fake-btn");
  const resetBtn = $("reset-btn");
  if (!fakeBtn) return;
  const fake = fakeGrade(original.grade);
  fakeBtn.textContent = "Change grade " + original.grade + " → " + fake;

  fakeBtn.addEventListener("click", async () => {
    await show({ ...original, grade: fake });
    $("grade-value").textContent = fake;
    $("grade-value").classList.add("changed");
    verdict.className = "verdict verdict--tampered";
    verdict.querySelector(".verdict__icon").textContent = "✕";
    verdict.querySelector(".verdict__title").textContent = "Diploma has been altered";
    verdict.querySelector(".verdict__sub").textContent =
      "Demo: the grade was changed to " + fake + " on this page. The fingerprint no longer matches the blockchain.";
    fakeBtn.disabled = true;
    resetBtn.disabled = false;
  });

  resetBtn.addEventListener("click", async () => {
    await show(original);
    $("grade-value").textContent = original.grade;
    $("grade-value").classList.remove("changed");
    verdict.className = verdictClass;
    verdict.innerHTML = verdictHtml;
    fakeBtn.disabled = false;
    resetBtn.disabled = true;
  });
}

document.addEventListener("DOMContentLoaded", init);
