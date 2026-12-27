// Receipt review: type the total including VAT and pick the rate; this shows
// the amount excluding VAT and the VAT while you type. The server works the
// same amounts out again when the form is saved (ledgerax/receipts/forms.py).
(() => {
  const root = document.querySelector("[data-vat-lines]");
  const totalInput = document.getElementById("id_total");
  if (!root || !totalInput) return;
  const rates = JSON.parse(document.getElementById("rate-data").textContent);
  const deducts = root.dataset.deductsVat === "yes";
  const mismatch = root.querySelector("[data-mismatch]");
  const eur = new Intl.NumberFormat("nl-NL", { style: "currency", currency: "EUR" });
  const show = (cents) => eur.format(cents / 100);
  // Whole cents, so no rounding errors; null when empty.
  const cents = (input) => (input.value.trim() === "" || Number.isNaN(Number(input.value)) ? null : Math.round(Number(input.value) * 100));
  const lines = () => [...root.querySelectorAll("[data-line]")].map((el) => {
    const field = (name) => el.querySelector(`[name$="-${name}"]`);
    return { el, gross: field("gross"), vat: field("vat"), rate: field("tax_rate"), remove: field("DELETE") };
  });
  // part / whole of an amount, rounded half up like the server.
  const share = (amount, part, whole) => Math.sign(amount) * Math.floor((2 * Math.abs(amount) * part + whole) / (2 * whole));

  // Amount of each kept line: what was typed, or for the last empty one the rest.
  const amounts = (kept) => {
    const total = cents(totalInput);
    const out = kept.map((line) => cents(line.gross));
    const rest = out.lastIndexOf(null);
    if (rest >= 0 && total !== null) out[rest] = total - out.reduce((sum, a) => sum + (a ?? 0), 0);
    return { total, out, rest };
  };

  const splitText = (line, amount) => {
    const rate = rates[line.rate.value];
    if (amount === null || !rate) return { text: "", hasVat: false };
    const basis = Math.round(Number(rate.rate) * 100);
    if (rate.reverse) {
      const own = show(share(amount, basis, 10000));
      return {
        text: `No VAT on the receipt. You declare ${own} VAT yourself${deducts ? " and deduct it again" : "; it is part of your cost"}.`,
        hasVat: false,
      };
    }
    if (!basis) return { text: `No VAT: the cost is ${show(amount)}.`, hasVat: false };
    const vat = cents(line.vat) ?? share(amount, basis, 10000 + basis);
    const cost = deducts ? "" : `. You can't deduct the VAT, so the cost is ${show(amount)}`;
    return { text: `Excl. VAT ${show(amount - vat)} · VAT ${show(vat)}${cost}`, hasVat: true };
  };

  const render = () => {
    const all = lines();
    const kept = all.filter((line) => !line.remove?.checked);
    const { total, out, rest } = amounts(kept);
    // One line that is simply the total needs no amount of its own.
    const simple = all.length === 1 && kept.length === 1 && rest === 0 && !root.querySelector("[data-many] .text-danger-text");
    root.querySelectorAll("[data-many]").forEach((cell) => cell.classList.toggle("hidden", simple));
    root.querySelectorAll("[data-line] [colspan]").forEach((cell) => { cell.colSpan = simple ? 3 : 5; });
    all.forEach((line) => {
      const i = kept.indexOf(line);
      const amount = i < 0 ? null : out[i];
      line.el.classList.toggle("opacity-40", i < 0);
      line.gross.placeholder = i === rest && amount !== null ? (amount / 100).toFixed(2) : "";
      const { text, hasVat } = splitText(line, amount);
      line.el.querySelector("[data-split]").textContent = i < 0 ? "Removed when you save." : text;
      const fixing = line.vat.value !== "" || line.el.dataset.fixing === "yes";
      line.el.querySelector("[data-vat-field]").classList.toggle("hidden", !fixing || i < 0);
      line.el.querySelector("[data-vat-fix]").classList.toggle("hidden", fixing || !hasVat);
    });
    const sum = out.reduce((s, a) => s + (a ?? 0), 0);
    let message = "";
    if (total !== null && kept.length) {
      if (rest < 0 && sum !== total) message = `The lines add up to ${show(sum)}, the total is ${show(total)}. Correct one, or empty one amount to give it the rest.`;
      else if (rest >= 0 && kept.length > 1 && out[rest] * total <= 0) message = "The other lines already use up the whole total.";
    }
    mismatch.textContent = message;
    mismatch.classList.toggle("hidden", !message);
  };

  // A corrected VAT amount belongs to one amount and rate: when those change, calculate again.
  const basisOf = () => {
    const kept = lines().filter((line) => !line.remove?.checked);
    const { out } = amounts(kept);
    return new Map(kept.map((line, i) => [line.el, `${out[i]}/${line.rate.value}`]));
  };
  let basis = basisOf();
  const changed = (event) => {
    const kept = lines().filter((line) => !line.remove?.checked);
    // Back to one line: it is the whole total again.
    if (event.target.name?.endsWith("-DELETE") && event.target.checked && kept.length === 1) kept[0].gross.value = "";
    const now = basisOf();
    lines().forEach((line) => {
      if (basis.has(line.el) && now.has(line.el) && basis.get(line.el) !== now.get(line.el)) {
        line.vat.value = "";
        delete line.el.dataset.fixing;
      }
    });
    basis = now;
    render();
  };

  totalInput.addEventListener("input", render);
  totalInput.addEventListener("change", changed);
  root.addEventListener("input", render);
  root.addEventListener("change", changed);
  root.addEventListener("formset:added", () => {
    basis = basisOf();
    render();
  });
  root.addEventListener("click", (e) => {
    const button = e.target.closest("[data-vat-fix]");
    if (!button) return;
    const el = button.closest("[data-line]");
    el.dataset.fixing = "yes";
    render();
    el.querySelector("[name$='-vat']").focus();
  });
  render();
})();
