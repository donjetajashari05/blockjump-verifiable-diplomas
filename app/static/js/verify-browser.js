// The result page checks the fingerprint on the device that opened it: the browser
// canonicalises the diploma (JCS), hashes it (SHA-256) and reads the checksums straight
// from the TAR smart contract, without trusting our server. "Try to fake it" changes the
// grade locally and shows the fingerprint no longer matching; nothing is sent anywhere.

// jcs() and sha256Hex() come from fingerprint.js, loaded before this file.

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
