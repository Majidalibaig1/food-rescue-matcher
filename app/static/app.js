"use strict";
const view = document.getElementById("view");
const $ = (selector, root = view) => root.querySelector(selector);
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
let options;

async function api(path, body, raw) {
  const response = await fetch("/api/" + path, body === undefined ? {} : {
    method: "POST", body: raw ? body : JSON.stringify(body),
    headers: raw ? {} : { "Content-Type": "application/json" } });
  const data = await response.json().catch(() => ({ detail: "The server did not answer correctly" }));
  if (!response.ok) {
    const detail = Array.isArray(data.detail)
      ? data.detail.map((d) => `${d.loc.at(-1)}: ${d.msg.replace("Value error, ", "")}`).join("; ") : data.detail;
    throw new Error(detail);
  }
  return data;
}

let toastTimer;
function toast(message, bad) {
  const box = document.getElementById("toast");
  box.textContent = message;
  box.className = "show" + (bad ? " bad" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (box.className = ""), 5000);
}
/** Disable the button while work runs and show any error. */
async function busy(button, work) {
  button.disabled = true;
  try { return await work(); } catch (error) { toast(error.message, true); } finally { button.disabled = false; }
}

const label = (list, code) => options[list].find((x) => x.code === code)?.label ?? code;
const words = (text) => { const s = String(text).replaceAll("_", " "); return s[0].toUpperCase() + s.slice(1); };
const when = (iso) => new Date(iso).toLocaleString([], { weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
const localInput = (iso) => { const d = new Date(iso); return new Date(d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16); };
const tags = (list, codes, kind = "") => codes.map((c) => `<span class="tag ${kind}">${esc(label(list, c))}</span>`).join(" ");
const select = (name, items, chosen) => `<select name="${name}">${items.map(([v, t]) =>
  `<option value="${esc(v)}"${v === chosen ? " selected" : ""}>${esc(t)}</option>`).join("")}</select>`;
const codes = (list) => options[list].map((x) => [x.code, x.label]);
const checks = (name, list, chosen = []) => `<div class="checks">${options[list].map((x) =>
  `<label><input type="checkbox" name="${name}" value="${x.code}"${chosen.includes(x.code) ? " checked" : ""}>${esc(x.label)}</label>`).join("")}</div>`;
const UNITS = [["meals", "Meals"], ["kg", "Kilograms"], ["items", "Items"], ["litres", "Litres"]];

// --- donate -----------------------------------------------------------------
function donatePage() {
  view.innerHTML = `
    <h1>Describe the food. We find who needs it.</h1>
    <p class="lead">Write one sentence as you would in a message. The AI fills in the details and you check them before anything is published.</p>
    <form class="card" id="describe">
      <label>What do you have?
        <textarea id="sentence" name="description" rows="2" required minlength="3" maxlength="1000">20 fresh vegetable meals available before 7 PM</textarea></label>
      <div class="row" style="margin-top:14px">
        <label style="flex:1;min-width:220px">Donor ${select("donor_id", options.donors.map((d) => [d.donor_id, `${d.name}, ${d.address}`]))}</label>
        <button style="align-self:end">Read my description</button>
      </div>
    </form>
    <div id="details"></div>`;
  $("#describe").onsubmit = (event) => {
    event.preventDefault();
    const form = event.target;
    busy(form.querySelector("button"), async () => {
      const description = form.description.value.trim();
      showDetails(await api("analyze", { description }), description, Number(form.donor_id.value));
    });
  };
}

function showDetails(ai, description, donorId) {
  const other = ai.alternatives.map((a) => `${label("categories", a.category)} ${Math.round(a.confidence * 100)}%`).join(", ");
  $("#details").innerHTML = `
    <form class="card" id="publish">
      <h2>Check the details</h2>
      <p>Category: <strong>${esc(label("categories", ai.category))}</strong>, ${Math.round(ai.confidence * 100)}% confident
        <span class="small">(next: ${esc(other)})</span></p>
      <ul class="reasons">${ai.reasons.map((r) => `<li>${esc(r)}</li>`).join("")}
        ${ai.window_found ? "" : "<li>No pickup time found, so 4 hours are suggested</li>"}
        ${ai.quantity ? "" : "<li>No quantity found, please enter it</li>"}</ul>
      <div class="fields">
        <label>Title <input name="title" required maxlength="120" value="${esc(ai.title)}"></label>
        <label>Category ${select("category", codes("categories"), ai.category)}</label>
        <label>Quantity <input name="quantity" type="number" min="1" max="100000" required value="${ai.quantity ?? ""}"></label>
        <label>Unit ${select("unit", UNITS, ai.unit)}</label>
        <label>Pickup from <input name="start" type="datetime-local" required value="${localInput(ai.window_start)}"></label>
        <label>Pickup until <input name="end" type="datetime-local" required value="${localInput(ai.window_end)}"></label>
      </div>
      <fieldset><legend>Suitable for</legend>${checks("diets", "diets", ai.diets)}</fieldset>
      <fieldset><legend>Contains</legend>${checks("allergens", "allergens", ai.allergens)}</fieldset>
      <p><label class="confirm"><input type="checkbox" name="confirmed"> I checked the allergen list with whoever made the food</label></p>
      <fieldset><legend>Extra details (optional, any name and value)</legend>
        <div class="fields" style="margin:6px 0 0">
          ${["storage", "cuisine", ""].map((k, i) => `<div class="row" style="flex-wrap:nowrap">
            <input aria-label="Detail ${i + 1} name" name="key" value="${k}" placeholder="name">
            <input aria-label="Detail ${i + 1} value" name="value" placeholder="${["hot", "Pakistani", "value"][i]}"></div>`).join("")}
        </div></fieldset>
      <label>Photo (optional, up to 3 MB) <input type="file" name="photo" accept="image/jpeg,image/png,image/webp"></label>
      <p style="margin:18px 0 0"><button>Publish and find matches</button></p>
    </form>`;
  const form = $("#publish");
  form.scrollIntoView({ block: "start" });
  form.onsubmit = (event) => {
    event.preventDefault();
    busy(form.querySelector("button"), async () => {
      const data = new FormData(form);
      const values = data.getAll("value");
      const metadata = {};
      data.getAll("key").forEach((key, i) => {
        if (key.trim() && values[i].trim()) metadata[key.trim().toLowerCase().replace(/\s+/g, "_")] = values[i].trim();
      });
      const { donation_id } = await api("donations", {
        donor_id: donorId, description, title: data.get("title"), category: data.get("category"),
        quantity: Number(data.get("quantity")), unit: data.get("unit"),
        window_start: new Date(data.get("start")).toISOString(), window_end: new Date(data.get("end")).toISOString(),
        diets: data.getAll("diets"), allergens: data.getAll("allergens"),
        allergens_confirmed: data.has("confirmed"), metadata });
      const photo = data.get("photo");
      if (photo?.size) await api(`donations/${donation_id}/images`, photo, true).catch((e) => toast("Donation saved without photo. " + e.message, true));
      location.hash = `matches/${donation_id}`;
    });
  };
}

// --- matches ----------------------------------------------------------------
function map(donation, matches, rejected) {
  const points = [...matches.map((m, i) => ({ ...m, rank: i + 1 })), ...rejected];
  const kmX = (p) => (p.lon - donation.lon) * 111.32 * Math.cos(donation.lat * Math.PI / 180);
  const kmY = (p) => (donation.lat - p.lat) * 110.57;
  const reach = Math.max(4, ...points.map((p) => Math.max(Math.abs(kmX(p)), Math.abs(kmY(p))))) * 1.15;
  const scale = 200 / reach;
  const step = reach > 12 ? 5 : 2;
  const rings = Array.from({ length: Math.floor(reach / step) }, (_, i) => (i + 1) * step);
  // One dot per place, even when it has several requests. Matches win over rejected ones.
  const places = new Map();
  for (const p of points) if (!places.has(p.organization)) places.set(p.organization, p);
  return `<svg class="map" viewBox="0 0 440 440" role="img" aria-label="Map of organizations around the donor">
    ${rings.map((r) => `<circle cx="220" cy="220" r="${r * scale}" fill="none" stroke="#b9c9be" stroke-dasharray="3 4"/>
      <text x="${222 + r * scale * 0.707}" y="${218 - r * scale * 0.707}" fill-opacity=".6">${r} km</text>`).join("")}
    <rect x="212" y="212" width="16" height="16" rx="3" fill="#ffd25a" stroke="#16231c" stroke-width="1.5"/>
    ${[...places.values()].map((p) => {
      const x = 220 + kmX(p) * scale, y = 220 + kmY(p) * scale, left = x > 290 || (x > 110 && x < 220);
      return `<circle cx="${x}" cy="${y}" r="${p.rank ? 10 : 6}" fill="${p.rank ? "#0f5c3f" : "#8b988f"}"/>
        ${p.rank ? `<text x="${x}" y="${y + 4}" text-anchor="middle" style="fill:#fff;font-weight:700">${p.rank}</text>` : ""}
        <text x="${x + (left ? -14 : 14)}" y="${y + 4}" text-anchor="${left ? "end" : "start"}">${esc(p.organization)}</text>`;
    }).join("")}</svg>
    <p class="small" style="margin:8px 0 0">Yellow square: donor. Green: match, numbered by rank. Grey: no match.</p>`;
}

const RULES = { category_ok: "Category", unit_ok: "Unit", diet_ok: "Diet", allergen_ok: "Allergens", distance_ok: "Distance", window_ok: "Time", stock_ok: "Stock" };

async function matchesPage(id) {
  const { donation, document: doc, matches, rejected } = await api(`donations/${Number(id)}/matches`);
  view.innerHTML = `
    <h1>${esc(donation.title)}</h1>
    <p class="lead">${donation.quantity_available} of ${donation.quantity_total} ${esc(donation.unit)} left at ${esc(donation.donor)}.
      Pickup until ${when(donation.window_end)}. ${tags("diets", donation.diets)} ${tags("allergens", donation.allergens, "warn")}
      ${donation.allergens_confirmed ? "" : '<span class="tag warn">Allergens not confirmed</span>'}</p>
    <div class="two wide-left">
      <section class="card"><h2>${matches.length ? `${matches.length} suitable ${matches.length === 1 ? "request" : "requests"}` : "No suitable request right now"}</h2>
        ${matches.map((m) => `<form class="match" data-request="${m.request_id}">
          <div class="score">${Math.round(m.score)}<small>of 100</small></div>
          <div><h3>${esc(m.organization)}</h3><p style="margin:2px 0 6px">${esc(m.description)}</p>
            <p class="small" style="margin:0">${m.distance_km.toFixed(1)} km away, needs ${m.quantity_remaining} ${esc(m.unit)}, urgency ${m.urgency} of 5<br>
            Rules ${m.rule_score.toFixed(0)}, text similarity ${m.text_score.toFixed(0)}</p></div>
          <div class="reserve"><label>Quantity <input name="quantity" type="number" min="1" max="${m.suggested_quantity}" value="${m.suggested_quantity}" required></label>
            <button>Reserve</button></div></form>`).join("") ||
          `<p>${donation.status === "available" ? "New requests are checked each time you open this page." : `This donation is ${esc(donation.status)}.`}</p>`}
      </section>
      <section class="card"><h2>Nearby organizations</h2>${map(donation, matches, rejected)}</section>
    </div>
    <section class="card"><h2>Why the others do not fit</h2><div class="scroll"><table>
      <thead><tr><th>Request</th><th>How far</th>${Object.values(RULES).map((r) => `<th>${r}</th>`).join("")}</tr></thead>
      <tbody>${rejected.map((r) => `<tr><td><strong>${esc(r.organization)}</strong><br><span class="small">${esc(r.description)}</span></td>
        <td class="num">${r.distance_km.toFixed(1)} km</td>
        ${Object.keys(RULES).map((k) => `<td>${r[k] ? '<span class="yes">ok</span>' : '<span class="no">no</span>'}</td>`).join("")}</tr>`).join("")}</tbody>
    </table></div></section>
    <details class="card"><summary>Show the MongoDB document</summary><pre>${esc(JSON.stringify(doc, null, 2))}</pre></details>`;
  view.querySelectorAll("form.match").forEach((form) => {
    const idempotency_key = uuid(); // made once per form, so a double click is harmless
    form.onsubmit = (event) => {
      event.preventDefault();
      busy(form.querySelector("button"), async () => {
        const made = await api("reservations", { donation_id: donation.donation_id, request_id: Number(form.dataset.request),
          quantity: Number(form.quantity.value), idempotency_key });
        toast(`Reserved ${made.quantity} ${made.unit} for ${made.organization}. Pickup code ${made.pickup_code}`);
        location.hash = "reservations";
      });
    };
  });
}
function uuid() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 15) | 64; b[8] = (b[8] & 63) | 128;
  return [...b].map((x, i) => ([4, 6, 8, 10].includes(i) ? "-" : "") + x.toString(16).padStart(2, "0")).join("");
}

// --- search -----------------------------------------------------------------
function searchPage() {
  view.innerHTML = `
    <h1>Find available food</h1>
    <p class="lead">Full-text, diet, distance and free-form details, all answered by one MongoDB aggregation.</p>
    <form class="card" id="search"><div class="fields">
      <label>Words <input name="q" placeholder="bread, biryani, tomatoes"></label>
      <label>Diet ${select("diet", [["", "Any"], ...codes("diets")])}</label>
      <label>Storage ${select("storage", [["", "Any"], ["hot", "Hot"], ["refrigerated", "Refrigerated"], ["ambient", "Ambient"]])}</label>
      <label>Near ${select("place", [["", "Anywhere"], ...options.organizations.map((o) => [`${o.lat},${o.lon}`, o.name])])}</label>
      <label>Within km <input name="km" type="number" min="1" max="50" value="6" required></label></div>
      <button>Search</button></form>
    <div id="found"></div>`;
  const form = $("#search");
  const run = async () => {
    const data = Object.fromEntries(new FormData(form));
    const [lat, lon] = data.place.split(",");
    const params = new URLSearchParams({ q: data.q, diet: data.diet, storage: data.storage, km: data.km });
    if (data.place) { params.set("lat", lat); params.set("lon", lon); }
    const result = await api("search?" + params);
    const target = $("#found");
    if (!target) return;
    target.innerHTML = `
      <p>${result.items.length} found. ${result.categories.map((c) => `${esc(label("categories", c._id))} ${c.count}`).join(", ")}</p>
      <div class="grid">${result.items.map((item) => `<article class="card">
        ${item.images?.[0] ? `<img class="photo" src="/api/images/${esc(item.images[0].file_id)}" alt="${esc(item.title)}">` : ""}
        <h3><a href="#matches/${item.donation_id}">${esc(item.title)}</a></h3>
        <p class="small" style="margin:2px 0 8px">${item.quantity.available} ${esc(item.quantity.unit)}, until ${when(item.pickup.end)}${item.metres === undefined ? "" : `, ${(item.metres / 1000).toFixed(1)} km away`}</p>
        ${tags("diets", item.dietary_tags)} ${tags("allergens", item.allergens, "warn")}
        <dl class="meta">${Object.entries(item.metadata ?? {}).map(([k, v]) => `<dt>${esc(words(k))}</dt><dd>${esc(v)}</dd>`).join("")}</dl>
      </article>`).join("")}</div>
      <details class="card" style="margin-top:20px"><summary>Show the aggregation pipeline</summary><pre>${esc(JSON.stringify(result.pipeline, null, 2))}</pre></details>`;
  };
  form.onsubmit = (event) => { event.preventDefault(); busy(form.querySelector("button"), run); };
  return run();
}

// --- requests ---------------------------------------------------------------
async function requestsPage() {
  const requests = await api("requests");
  const start = new Date(), end = new Date(Date.now() + 24 * 3600e3);
  view.innerHTML = `
    <h1>What organizations need</h1>
    <p class="lead">Each request is a set of rules. A donation must pass all of them before it is ranked.</p>
    <section class="card scroll"><table><thead><tr><th>Organization</th><th>Accepts</th><th>Must be</th><th>Without</th><th>Still needed</th><th>Within</th><th>Urgency</th><th>Status</th></tr></thead>
      <tbody>${requests.map((r) => `<tr><td><strong>${esc(r.organization)}</strong><br><span class="small">${esc(r.description)}<br>Until ${when(r.window_end)}</span></td>
        <td>${tags("categories", r.categories, "off")}</td><td>${tags("diets", r.required_diets)}</td><td>${tags("allergens", r.excluded_allergens, "warn")}</td>
        <td class="num">${r.quantity_remaining} of ${r.quantity_needed} ${esc(r.unit)}</td><td class="num">${r.max_distance_km} km</td><td class="num">${r.urgency} of 5</td>
        <td>${words(r.status)}</td></tr>`).join("")}</tbody></table></section>
    <form class="card" id="ask"><h2>Add a request</h2><div class="fields">
      <label>Organization ${select("org_id", options.organizations.map((o) => [o.org_id, o.name]))}</label>
      <label>What is needed <input name="description" required minlength="3" placeholder="Hot meals for 30 people"></label>
      <label>Quantity <input name="quantity" type="number" min="1" max="100000" value="30" required></label>
      <label>Unit ${select("unit", UNITS)}</label>
      <label>Travel limit in km <input name="max_distance_km" type="number" min="1" max="50" value="8" required></label>
      <label>Urgency ${select("urgency", [1, 2, 3, 4, 5].map((n) => [n, `${n} of 5`]), 3)}</label>
      <label>Pickup from <input name="start" type="datetime-local" value="${localInput(start)}" required></label>
      <label>Pickup until <input name="end" type="datetime-local" value="${localInput(end)}" required></label></div>
      <fieldset><legend>Accepted categories</legend>${checks("categories", "categories", ["prepared_meals"])}</fieldset>
      <fieldset><legend>Food must be</legend>${checks("diets", "diets")}</fieldset>
      <fieldset><legend>Food must not contain</legend>${checks("allergens", "allergens")}</fieldset>
      <button>Add request</button></form>`;
  $("#ask").onsubmit = (event) => {
    event.preventDefault();
    const form = event.target, data = new FormData(form);
    busy(form.querySelector("button"), async () => {
      if (!data.getAll("categories").length) throw new Error("Choose at least one accepted category");
      const number = (name) => Number(data.get(name));
      await api("requests", { org_id: number("org_id"), description: data.get("description"), quantity: number("quantity"),
        unit: data.get("unit"), max_distance_km: number("max_distance_km"), urgency: number("urgency"),
        window_start: new Date(data.get("start")).toISOString(), window_end: new Date(data.get("end")).toISOString(),
        categories: data.getAll("categories"), required_diets: data.getAll("diets"), excluded_allergens: data.getAll("allergens") });
      toast("Request added");
      await requestsPage();
    });
  };
}

// --- reservations -------------------------------------------------------------
async function reservationsPage() {
  const [reservations, donations] = await Promise.all([api("reservations"), api("donations")]);
  view.innerHTML = `
    <h1>Reservations and stock</h1>
    <p class="lead">The organization shows its pickup code to collect the food. Cancelling returns the quantity to the donation.</p>
    <section class="card scroll"><h2>Reservations</h2>${reservations.length ? `<table>
      <thead><tr><th>Food</th><th>For</th><th>Quantity</th><th>Score</th><th>Code</th><th>Status</th><th></th></tr></thead>
      <tbody>${reservations.map((r) => `<tr><td><strong>${esc(r.title)}</strong><br><span class="small">${esc(r.donor)}</span></td><td>${esc(r.organization)}</td>
        <td class="num">${r.quantity} ${esc(r.unit)}</td><td class="num">${Math.round(r.match_score)}</td><td><code>${esc(r.pickup_code)}</code></td><td>${words(r.status)}</td>
        <td>${r.status === "reserved" ? `<div class="row"><button data-collect="${r.reservation_id}" data-code="${esc(r.pickup_code)}">Collected</button><button class="plain" data-cancel="${r.reservation_id}">Cancel</button></div>` : ""}</td></tr>`).join("")}</tbody></table>` : "<p>No reservations yet.</p>"}</section>
    <section class="card scroll"><h2>Donations</h2><table>
      <thead><tr><th>Food</th><th>Donor</th><th>Left</th><th>Pickup until</th><th>Status</th><th></th></tr></thead>
      <tbody>${donations.map((d) => `<tr><td><strong>${esc(d.title)}</strong></td><td>${esc(d.donor)}</td>
        <td class="num">${d.quantity_available} of ${d.quantity_total} ${esc(d.unit)}</td><td>${when(d.window_end)}</td><td>${words(d.status)}</td>
        <td>${d.status === "available" ? `<a href="#matches/${d.donation_id}">See matches</a>` : ""}</td></tr>`).join("")}</tbody></table></section>`;
  view.onclick = (event) => {
    const { collect, cancel, code } = event.target.dataset;
    if (!collect && !cancel) return;
    busy(event.target, async () => {
      await (collect ? api(`reservations/${collect}/collect`, { pickup_code: code }) : api(`reservations/${cancel}/cancel`, {}));
      toast(collect ? "Marked as collected" : "Cancelled. The quantity is available again");
      await reservationsPage();
    });
  };
}

// --- database lab ---------------------------------------------------------------
async function labPage() {
  const stats = await api("stats"), t = stats.totals;
  view.innerHTML = `
    <h1>Database lab</h1>
    <p class="lead">Live experiments on the PostgreSQL server behind this site.</p>
    <div class="numbers"><div><b>${t.available}</b>donations available</div><div><b>${t.open_requests}</b>open requests</div>
      <div><b>${t.awaiting_pickup}</b>awaiting pickup</div><div><b>${t.meals_matched}</b>meals matched</div></div>
    <section class="card"><h2>12 buyers, 1 portion</h2>
      <p>Twelve real transactions try to take the last portion at the same moment. The only difference between the two runs is <code>SELECT ... FOR UPDATE</code>.</p>
      <div class="two"><div><button class="plain" data-race="false">Run without a lock</button><div></div></div>
      <div><button data-race="true">Run with a row lock</button><div></div></div></div></section>
    <section class="card"><h2>Finding neighbours among 20,000 organizations</h2>
      <p>Adds 20,000 organizations inside a transaction, times a 3 km search with and without the GiST index, then rolls everything back.</p>
      <button id="bench">Run the comparison</button><div id="bench-result"></div></section>
    <div class="two"><section class="card scroll"><h2>Organizations by reservations</h2><table><thead><tr><th>Rank</th><th>Organization</th><th>Reservations</th><th>Meals</th></tr></thead>
      <tbody>${stats.ranking.map((r) => `<tr><td class="num">${r.position}</td><td>${esc(r.organization)}</td><td class="num">${r.reservations}</td><td class="num">${r.meals}</td></tr>`).join("")}</tbody></table></section>
    <section class="card scroll"><h2>Audit trail</h2><table><thead><tr><th>Row</th><th>Action</th><th>Change</th></tr></thead>
      <tbody>${stats.audit.map((a) => `<tr><td>${esc(a.table_name)} ${a.row_id}</td><td>${words(a.action.toLowerCase())}</td>
        <td>${[a.old_status !== a.new_status ? `${a.old_status ?? "new"} → ${a.new_status}` : "", a.old_quantity && a.old_quantity !== a.new_quantity ? `${a.old_quantity} → ${a.new_quantity} left` : ""].filter(Boolean).map(esc).join(", ")}</td></tr>`).join("")}</tbody></table></section></div>`;
  view.querySelectorAll("[data-race]").forEach((button) => (button.onclick = () => busy(button, async () => {
    const r = await api(`lab/race?safe=${button.dataset.race}`, {});
    button.nextElementSibling.innerHTML = `<div class="buyers">${r.attempts.map((a) => `<span class="${a.won ? "won" : ""}">${a.won ? "got it" : "refused"}<br>${a.ms} ms</span>`).join("")}</div>
      <p class="verdict ${r.sold > r.stock ? "bad" : ""}">${r.sold} sold, ${r.available} left. ${r.sold > r.stock ? "Oversold: everyone read the old value." : "Correct: the others waited, then saw 0."}</p>`;
  })));
  $("#bench").onclick = (event) => busy(event.target, async () => {
    const b = await api("lab/benchmark", {});
    $("#bench-result").innerHTML = `<table style="margin-top:14px"><tbody>
      <tr><td style="width:190px">With index<br><span class="small">${esc(b.indexed_plan)}</span></td><td><div class="bar" style="width:${Math.min(100, b.indexed_ms / b.scan_ms * 100)}%"></div></td><td class="num" style="width:90px">${b.indexed_ms} ms</td></tr>
      <tr><td>Without index<br><span class="small">${esc(b.scan_plan)}</span></td><td><div class="bar slow"></div></td><td class="num">${b.scan_ms} ms</td></tr></tbody></table>
      <p class="small" style="margin:8px 0 0">Median of 7 runs each, measured just now on this computer.</p>`;
  });
}

// --- navigation -------------------------------------------------------------------
const pages = { donate: donatePage, matches: matchesPage, search: searchPage, requests: requestsPage, reservations: reservationsPage, lab: labPage };
async function navigate() {
  const [name, id] = location.hash.slice(1).split("/");
  const page = pages[name] ? name : "donate";
  document.querySelectorAll("nav a").forEach((a) => {
    if (a.hash === "#" + (page === "matches" ? "donate" : page)) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  });
  view.onclick = null;
  scrollTo(0, 0);
  try {
    options ??= await api("options");
    await pages[page](id);
    view.focus({ preventScroll: true });
  } catch (error) {
    view.innerHTML = `<h1>This page could not load</h1><p class="error">${esc(error.message)}</p>`;
  }
}
addEventListener("hashchange", navigate);
navigate();
