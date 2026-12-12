const state = { items: [], jobs: [], selected: new Set() };

const money = new Intl.NumberFormat("pl-PL", {
  style: "currency",
  currency: "PLN",
  maximumFractionDigits: 0,
});

function $(selector) {
  return document.querySelector(selector);
}

function setText(selector, value) {
  const element = $(selector);
  if (element) element.textContent = value;
}

function parsePrice(item) {
  if (typeof item.price === "number" && Number.isFinite(item.price)) return item.price;
  const text = `${item.price_text || ""}`.replace(/\s+/g, " ");
  const match = text.match(/(\d+(?:[,.]\d{1,2})?)/);
  return match ? Number(match[1].replace(",", ".")) : 0;
}

function escapeHtml(value) {
  return `${value || ""}`
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function itemKey(item) {
  const url = `${item.url || ""}`.split("?")[0].replace(/\/$/, "");
  return url || `${item.id || item.title || ""}`;
}

function activeRelistJob(key) {
  return state.jobs.find((job) => itemKey(job.source || {}) === key && ["queued", "prepared", "published"].includes(job.status));
}

function relistStatus(job) {
  const labels = {
    queued: "Czeka na rozszerzenie",
    prepared: "Nowy formularz przygotowany",
    published: "Nowe opublikowane, stare do usunięcia",
    deleted: "Zakończone",
    cancelled: "Anulowane",
  };
  return labels[job.status] || job.status || "-";
}

function updateSelectedControls() {
  const count = state.selected.size;
  setText("#selectedCount", count ? `Zaznaczono: ${count}. Następny krok wykonasz w rozszerzeniu Chrome.` : "Zaznacz przedmioty w tabeli.");
  const button = $("#queueRelist");
  if (button) button.disabled = count === 0;
  const selectable = state.items.filter((item) => !activeRelistJob(itemKey(item)));
  const selectAll = $("#selectAllItems");
  if (selectAll) {
    selectAll.checked = selectable.length > 0 && selectable.every((item) => state.selected.has(itemKey(item)));
    selectAll.indeterminate = count > 0 && !selectAll.checked;
  }
}

function renderRelistQueue() {
  const container = $("#relistQueue");
  if (!container) return;
  const visibleJobs = state.jobs.filter((job) => job.status !== "cancelled").slice().reverse();
  container.innerHTML = visibleJobs.length ? visibleJobs.map((job) => {
    const source = job.source || {};
    const canCancel = ["queued", "prepared"].includes(job.status);
    const canMarkDeleted = job.status === "published";
    const error = job.error ? `<small class="relist-error">${escapeHtml(job.error)}</small>` : "";
    const newLink = job.new_url ? `<a href="${escapeHtml(job.new_url)}" target="_blank" rel="noreferrer">Nowe ogłoszenie</a>` : "";
    return `
      <article class="relist-job status-${escapeHtml(job.status)}">
        <div>
          <strong>${escapeHtml(source.title || "Ogłoszenie")}</strong>
          <span>${escapeHtml(relistStatus(job))}${job.photo_count ? ` · zdjęcia: ${job.photo_count}` : ""}</span>
          ${error}
        </div>
        <div class="relist-job-actions">
          ${newLink}
          ${canMarkDeleted ? `<button class="mark-source-deleted secondary-action" type="button" data-job-id="${escapeHtml(job.id)}">Stare usunięte ręcznie</button>` : ""}
          ${canCancel ? `<button class="cancel-relist secondary-action" type="button" data-job-id="${escapeHtml(job.id)}">Anuluj</button>` : ""}
        </div>
      </article>
    `;
  }).join("") : `<p class="muted small">Brak ofert w kolejce. Zaznacz wybrane pozycje poniżej.</p>`;
}

function settings() {
  return {
    costPercent: Number($("#costPercent")?.value || 0),
    packingCost: Number($("#packingCost")?.value || 0),
    discountPercent: Number($("#discountPercent")?.value || 0),
  };
}

function expectedRevenueFor(price) {
  return price * (1 - settings().discountPercent / 100);
}

function marginFor(price) {
  const { costPercent, packingCost } = settings();
  return expectedRevenueFor(price) - price * (costPercent / 100) - packingCost;
}

function average(values) {
  const usable = values.filter((value) => value > 0);
  return usable.length ? usable.reduce((sum, value) => sum + value, 0) / usable.length : 0;
}

function median(values) {
  const usable = values.filter((value) => value > 0).sort((a, b) => a - b);
  if (!usable.length) return 0;
  const middle = Math.floor(usable.length / 2);
  return usable.length % 2 ? usable[middle] : (usable[middle - 1] + usable[middle]) / 2;
}

function titleLooksWeak(title) {
  return `${title || ""}`.trim().split(/\s+/).filter(Boolean).length < 3;
}

function priceBuckets(prices) {
  return [
    { label: "0-29 zl", min: 0, max: 29 },
    { label: "30-59 zl", min: 30, max: 59 },
    { label: "60-99 zl", min: 60, max: 99 },
    { label: "100-149 zl", min: 100, max: 149 },
    { label: "150+ zl", min: 150, max: Infinity },
  ].map((bucket) => ({
    ...bucket,
    count: prices.filter((price) => price >= bucket.min && price <= bucket.max).length,
  }));
}

function keywords(items) {
  const stop = new Set(["vinted", "nowe", "nowa", "nowy", "stan", "rozmiar", "damska", "damski", "meska", "meski", "bez", "jak", "dla"]);
  const counts = new Map();
  for (const item of items) {
    const words = `${item.title || ""}`.toLowerCase().match(/[a-ząćęłńóśźż0-9]{3,}/g) || [];
    for (const word of words) {
      if (!stop.has(word)) counts.set(word, (counts.get(word) || 0) + 1);
    }
  }
  return [...counts.entries()]
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .slice(0, 16)
    .map(([label, count]) => ({ label, count }));
}

function itemScore(item, avg) {
  const price = parsePrice(item);
  let score = 100;
  const issues = [];
  if (titleLooksWeak(item.title)) {
    score -= 25;
    issues.push("slaby tytul");
  }
  if (!item.image) {
    score -= 15;
    issues.push("brak zdjecia w imporcie");
  }
  if (!price) {
    score -= 25;
    issues.push("brak ceny");
  } else if (avg && price > avg * 1.8) {
    score -= 12;
    issues.push("wysoka cena");
  } else if (price < 30) {
    score -= 8;
    issues.push("niska cena");
  }
  return { score: Math.max(score, 0), issues };
}

function scoreLabel(score) {
  if (score >= 85) return "mocna";
  if (score >= 65) return "do poprawy";
  return "pilne";
}

function renderAdvice(items, prices) {
  $("#timeAdvice").innerHTML = [
    "Najpierw testuj wieczory: 19:00-22:00, szczegolnie niedziela i poniedzialek.",
    "Drugi dobry slot do testow: 12:00-14:00, gdy ludzie przegladaja telefon w przerwie.",
    "Wystawiaj partiami po kilka rzeczy, zamiast wrzucac cala szafe naraz.",
    "Po imporcie porownuj, ktore typy rzeczy masz najdrozej i najtaniej wycenione.",
  ].map((text) => `<li>${text}</li>`).join("");

  const weakTitles = items.filter((item) => titleLooksWeak(item.title)).length;
  const missingImages = items.filter((item) => !item.image).length;
  const lowPrices = prices.filter((price) => price > 0 && price < 30).length;
  const avg = average(prices);
  const highPrices = prices.filter((price) => price > 0 && avg && price > avg * 1.8).length;
  const advice = [];
  if (!items.length) advice.push("Otworz swoja szafe Vinted, przewin liste i kliknij import w rozszerzeniu.");
  if (weakTitles) advice.push(`${weakTitles} ofert ma krotki tytul. Dodaj marke, typ rzeczy, kolor i styl.`);
  if (missingImages) advice.push(`${missingImages} ofert nie ma wykrytego zdjecia w imporcie. Przewin szafe wolniej i zaimportuj ponownie.`);
  if (lowPrices) advice.push(`${lowPrices} ofert jest ponizej 30 zl. Rozwaz laczenie w zestawy albo mocniejsze tytuly.`);
  if (highPrices) advice.push(`${highPrices} ofert jest mocno powyzej sredniej. Sprawdz, czy zdjecia i opis uzasadniaja cene.`);
  advice.push("Najwiekszy wplyw zwykle maja: jasne pierwsze zdjecie, marka w tytule, rozmiar, stan i konkretne wymiary.");
  advice.push("Marza jest szacunkiem z ustawien powyzej. Vinted nie pokazuje publicznie Twojego realnego kosztu zakupu.");
  $("#qualityAdvice").innerHTML = advice.map((text) => `<li>${text}</li>`).join("");
}

function renderPriceBars(prices) {
  const buckets = priceBuckets(prices.filter((price) => price > 0));
  const max = Math.max(...buckets.map((bucket) => bucket.count), 1);
  $("#priceBars").innerHTML = buckets.map((bucket) => `
    <div class="bar-row">
      <span>${bucket.label}</span>
      <div class="bar-track"><div class="bar-fill" style="width:${(bucket.count / max) * 100}%"></div></div>
      <strong>${bucket.count}</strong>
    </div>
  `).join("");
}

function renderKeywords(items) {
  const words = keywords(items);
  $("#keywordCloud").innerHTML = words.length
    ? words.map((word) => `<span>${escapeHtml(word.label)} <strong>${word.count}</strong></span>`).join("")
    : "<p class=\"muted small\">Brak danych. Zaimportuj szafe z Vinted.</p>";
}

function renderTasks(items, prices) {
  const avg = average(prices);
  const tasks = [];
  if (!items.length) tasks.push({ title: "Zaimportuj szafe Vinted", detail: "Otworz profil, przewin przedmioty i kliknij import w rozszerzeniu.", level: "high" });
  if (items.length && prices.filter(Boolean).length < items.length) tasks.push({ title: "Sprawdz ceny", detail: "Czesc ofert nie ma ceny w imporcie. Przewin wolniej i zaimportuj ponownie.", level: "medium" });
  for (const entry of items.map((item) => ({ item, ...itemScore(item, avg) })).sort((a, b) => a.score - b.score).slice(0, 6)) {
    if (entry.issues.length) tasks.push({ title: entry.item.title || "Oferta bez tytulu", detail: `Do sprawdzenia: ${entry.issues.join(", ")}.`, level: entry.score < 65 ? "high" : "medium" });
  }
  if (!tasks.length) tasks.push({ title: "Szafa wyglada rowno", detail: "Testuj godziny wystawiania i obserwuj polubienia po 24 godzinach.", level: "low" });
  $("#taskList").innerHTML = tasks.slice(0, 8).map((task) => `
    <div class="task ${task.level}">
      <strong>${escapeHtml(task.title)}</strong>
      <span>${escapeHtml(task.detail)}</span>
    </div>
  `).join("");
}

function render() {
  const items = state.items;
  const prices = items.map(parsePrice);
  const total = prices.reduce((sum, price) => sum + price, 0);
  const avg = average(prices);
  const margin = prices.reduce((sum, price) => sum + marginFor(price), 0);
  const expectedRevenue = prices.reduce((sum, price) => sum + expectedRevenueFor(price), 0);

  setText("#itemCount", String(items.length));
  setText("#avgPrice", money.format(avg));
  setText("#totalValue", money.format(total));
  setText("#estimatedMargin", money.format(margin));
  setText("#medianPrice", money.format(median(prices)));
  setText("#maxPrice", money.format(Math.max(...prices, 0)));
  setText("#cheapCount", String(prices.filter((price) => price > 0 && price < 30).length));
  setText("#expectedRevenue", money.format(expectedRevenue));

  const rows = $("#wardrobeRows");
  rows.innerHTML = items.map((item) => {
    const price = parsePrice(item);
    const score = itemScore(item, avg);
    const label = scoreLabel(score.score);
    const imageUrl = escapeHtml(item.image);
    const url = escapeHtml(item.url);
    const titleText = escapeHtml(item.title || "Bez tytulu");
    const key = itemKey(item);
    const activeJob = activeRelistJob(key);
    const checked = state.selected.has(key) ? " checked" : "";
    const disabled = activeJob ? " disabled" : "";
    const image = imageUrl ? `<img src="${imageUrl}" alt="">` : "<span class=\"thumb-placeholder\"></span>";
    const title = url ? `<a href="${url}" target="_blank" rel="noreferrer">${titleText}</a>` : titleText;
    return `
      <tr>
        <td class="select-column"><input class="select-relist" type="checkbox" data-item-key="${escapeHtml(key)}" aria-label="Zaznacz do odświeżenia"${checked}${disabled}></td>
        <td><div class="item-cell">${image}<span>${title}</span></div></td>
        <td>${price ? money.format(price) : escapeHtml(item.price_text || "-")}</td>
        <td>${price ? money.format(marginFor(price)) : "-"}</td>
        <td><span class="score-pill score-${label.replaceAll(" ", "-")}">${score.score}/100 ${label}</span></td>
        <td>${activeJob ? escapeHtml(relistStatus(activeJob)) : escapeHtml(item.status || "active")}</td>
        <td><button class="delete-item" type="button" data-item-key="${escapeHtml(itemKey(item))}">Usuń</button></td>
      </tr>
    `;
  }).join("");

  renderAdvice(items, prices);
  renderPriceBars(prices);
  renderKeywords(items);
  renderTasks(items, prices);
  renderRelistQueue();
  updateSelectedControls();
}

async function loadRelistQueue() {
  const response = await fetch(`/api/relist/queue?t=${Date.now()}`, { cache: "no-store" });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const data = await response.json();
  state.jobs = data.jobs || [];
  for (const key of [...state.selected]) {
    if (activeRelistJob(key)) state.selected.delete(key);
  }
  render();
}

async function queueSelectedItems() {
  const keys = [...state.selected];
  if (!keys.length) return;
  const button = $("#queueRelist");
  button.disabled = true;
  setText("#refreshWardrobeStatus", "Dodawanie wybranych ofert do kolejki...");
  const response = await fetch("/api/relist/queue", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ keys }),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  state.jobs = data.jobs || [];
  state.selected.clear();
  setText("#refreshWardrobeStatus", `Dodano do kolejki: ${data.created}. Otwórz rozszerzenie i kliknij „Przygotuj następne odświeżenie”.`);
  render();
}

async function cancelRelist(jobId) {
  const response = await fetch(`/api/relist/job/${encodeURIComponent(jobId)}`, { method: "DELETE" });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  await loadRelistQueue();
  setText("#refreshWardrobeStatus", "Anulowano pozycję w kolejce.");
}

async function markSourceDeleted(jobId) {
  if (!window.confirm("Potwierdź tylko wtedy, gdy stare ogłoszenie zostało już ręcznie usunięte z Vinted.")) return;
  const response = await fetch(`/api/relist/job/${encodeURIComponent(jobId)}/source-deleted`, { method: "POST" });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  await refreshDashboard();
  setText("#refreshWardrobeStatus", "Zakończono odświeżenie i usunięto starą pozycję z dashboardu.");
}

async function deleteWardrobeItem(key) {
  const item = state.items.find((candidate) => itemKey(candidate) === key);
  if (!item || !window.confirm(`Usunąć z dashboardu: ${item.title || "ten przedmiot"}?`)) return;

  const response = await fetch("/api/wardrobe/item", {
    method: "DELETE",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ key }),
  });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  state.items = state.items.filter((candidate) => itemKey(candidate) !== key);
  setText("#refreshWardrobeStatus", `Usunięto przedmiot. Pozostało: ${state.items.length}.`);
  render();
}

async function loadWardrobe() {
  const button = $("#refreshWardrobe");
  const status = $("#refreshWardrobeStatus");
  if (button) button.disabled = true;
  if (status) status.textContent = "Odswiezanie danych...";
  try {
    const response = await fetch(`/api/wardrobe?t=${Date.now()}`, { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    state.items = data.items || [];
    const importedText = data.last_imported_at
      ? `Ostatni import: ${new Date(data.last_imported_at).toLocaleString("pl-PL")}. Zrodlo: ${data.source_url || "-"}`
      : "Importuj dane rozszerzeniem Chrome z otwartej szafy Vinted.";
    setText("#importInfo", importedText);
    if (status) status.textContent = `Odswiezono. Przedmioty: ${state.items.length}.`;
    render();
  } catch (error) {
    if (status) status.textContent = `Blad odswiezania: ${error.message}`;
  } finally {
    if (button) button.disabled = false;
  }
}

async function refreshDashboard() {
  await Promise.all([loadWardrobe(), loadRelistQueue()]);
}

for (const id of ["costPercent", "packingCost", "discountPercent"]) {
  const input = $(`#${id}`);
  if (input) {
    input.value = localStorage.getItem(id) || input.value;
    input.addEventListener("input", () => {
      localStorage.setItem(id, input.value);
      render();
    });
  }
}

$("#refreshWardrobe")?.addEventListener("click", refreshDashboard);
$("#queueRelist")?.addEventListener("click", async () => {
  try {
    await queueSelectedItems();
  } catch (error) {
    setText("#refreshWardrobeStatus", `Błąd kolejki: ${error.message}`);
    updateSelectedControls();
  }
});
$("#selectAllItems")?.addEventListener("change", (event) => {
  for (const item of state.items) {
    const key = itemKey(item);
    if (activeRelistJob(key)) continue;
    if (event.target.checked) state.selected.add(key);
    else state.selected.delete(key);
  }
  render();
});
$("#wardrobeRows")?.addEventListener("change", (event) => {
  const checkbox = event.target.closest(".select-relist");
  if (!checkbox) return;
  if (checkbox.checked) state.selected.add(checkbox.dataset.itemKey || "");
  else state.selected.delete(checkbox.dataset.itemKey || "");
  updateSelectedControls();
});
$("#wardrobeRows")?.addEventListener("click", async (event) => {
  const button = event.target.closest(".delete-item");
  if (!button) return;
  button.disabled = true;
  try {
    await deleteWardrobeItem(button.dataset.itemKey || "");
  } catch (error) {
    setText("#refreshWardrobeStatus", `Błąd usuwania: ${error.message}`);
    button.disabled = false;
  }
});
$("#relistQueue")?.addEventListener("click", async (event) => {
  const button = event.target.closest(".cancel-relist, .mark-source-deleted");
  if (!button) return;
  button.disabled = true;
  try {
    if (button.classList.contains("mark-source-deleted")) await markSourceDeleted(button.dataset.jobId || "");
    else await cancelRelist(button.dataset.jobId || "");
  } catch (error) {
    setText("#refreshWardrobeStatus", `Błąd aktualizacji kolejki: ${error.message}`);
    button.disabled = false;
  }
});
refreshDashboard();
