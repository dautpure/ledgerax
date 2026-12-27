// Trip form: fill in the customer's address, search addresses, use the
// device's position, suggest the distance, and show what the vehicle needs.
(() => {
  const root = document.querySelector("[data-trip-form]");
  if (!root) return;
  const field = (name) => root.querySelector(`[name="${name}"]`);
  const data = (id) => JSON.parse(document.getElementById(id)?.textContent || "{}");
  const from = field("from_address");
  const to = field("to_address");
  const contactAddresses = data("contact-addresses");
  const odometers = data("cars-with-odometer");
  const box = root.querySelector("[data-distance]");
  let wanted = 0;

  const suggestDistance = async () => {
    const turn = ++wanted;
    if (!from.value.trim() || !to.value.trim()) {
      box.innerHTML = "";
      return;
    }
    const query = new URLSearchParams({ from: from.value, to: to.value });
    try {
      const resp = await fetch(`${root.dataset.distanceUrl}?${query}`);
      const html = resp.ok ? await resp.text() : "";
      if (turn === wanted) box.innerHTML = html;
    } catch {
      if (turn === wanted) box.innerHTML = "";
    }
  };

  box.addEventListener("click", (e) => {
    const km = e.target.closest("[data-use-km]")?.dataset.useKm;
    if (km) field("distance_km").value = km;
  });

  field("contact").addEventListener("change", (e) => {
    const address = contactAddresses[e.target.value];
    if (address) {
      to.value = address;
      suggestDistance();
    }
  });

  const setUpSearch = (input) => {
    const list = document.getElementById(input.getAttribute("list"));
    const known = [...list.options].map((o) => o.value);
    let timer;
    input.addEventListener("change", suggestDistance);
    if (root.dataset.lookup !== "on") return;
    input.addEventListener("input", () => {
      clearTimeout(timer);
      const text = input.value.trim();
      if (text.length < 4 || known.includes(text)) return;
      timer = setTimeout(async () => {
        try {
          const resp = await fetch(`${root.dataset.addressesUrl}?${new URLSearchParams({ q: text })}`);
          if (!resp.ok) return;
          const { addresses } = await resp.json();
          list.replaceChildren(
            ...[...new Set([...addresses, ...known])].map((a) => Object.assign(document.createElement("option"), { value: a })),
          );
        } catch {
          // Offline or slow: the address can still be typed in full.
        }
      }, 350);
    });
  };
  setUpSearch(from);
  setUpSearch(to);

  const status = root.querySelector("[data-here-status]");
  root.querySelectorAll("[data-here]").forEach((button) => {
    button.addEventListener("click", () => {
      if (!navigator.geolocation) {
        status.textContent = "This browser can't share its location.";
        return;
      }
      status.textContent = "Finding your address…";
      navigator.geolocation.getCurrentPosition(
        async ({ coords }) => {
          let address = "";
          try {
            const query = new URLSearchParams({ lat: coords.latitude, lon: coords.longitude });
            const resp = await fetch(`${root.dataset.hereUrl}?${query}`);
            if (resp.ok) ({ address } = await resp.json());
          } catch {
            // Same message as when nothing is found.
          }
          status.textContent = address ? "" : "No address found here. Type it in.";
          if (address) {
            field(button.dataset.here).value = address;
            suggestDistance();
          }
        },
        () => {
          status.textContent = "Location not shared. Type the address in.";
        },
        { enableHighAccuracy: true, timeout: 10000 },
      );
    });
  });

  const hint = root.querySelector("[data-odometer-hint]");
  const showOdometer = () => {
    const needed = field("car").value in odometers;
    hint.classList.toggle("hidden", !needed);
    const start = field("start_odometer");
    start.placeholder = needed ? `${odometers[field("car").value]}` : "";
  };
  field("car").addEventListener("change", showOdometer);
  showOdometer();
  if (from.value && to.value) suggestDistance();
})();
