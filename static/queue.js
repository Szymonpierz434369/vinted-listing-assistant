const CONDITIONS = window.__conditions || [];
const STATUS_LABELS = {
  generating: "AI generuje…",
  draft: "Do sprawdzenia",
  approved: "Zatwierdzone",
  filled: "W formularzu Vinted",
  published: "Opublikowane",
  rejected: "Odrzucone",
};
const COUNT_ORDER = ["generating", "draft", "approved", "filled", "published"];

const cardsEl = document.querySelector("#cards");
const statusEl = document.querySelector("#queueStatus");
const countsEl = document.querySelector("#counts");
const emptyEl = document.querySelector("#empty");

let currentFilter = "all";
const rendered = new Map(); // id -> updated_at
const pendingSaves = new Map(); // id -> Promise
let latestListings = [];

function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (value !== undefined && value !== null && value !== false) node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of [].concat(children)) {
    if (child) node.append(child);
  }
  return node;
}

function formatPrice(value) {
  const number = Number(value);
  return Number.isFinite(number) && value !== null && value !== "" ? `${number.toLocaleString("pl-PL")} zł` : "-";
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    cache: "no-store",
    headers: options.body ? { "Content-Type": "application/json" } : undefined,
    ...options,
    body: options.body ? JSON.stringify(options.body) : undefined,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  return data;
}

function field(label, input, wide = false) {
  return el("label", { class: wide ? "field wide" : "field" }, [el("span", { text: label }), input]);
}

function readCard(card) {
  const value = (name) => card.querySelector(`[name="${name}"]`)?.value ?? "";
  return {
    title: value("title"),
    description: value("description"),
    category_path: value("category_path"),
    brand: value("brand"),
    size: value("size"),
    condition: value("condition"),
    color: value("color"),
    material: value("material"),
    price: value("price"),
  };
}

async function saveField(card, listingId, name, rawValue) {
  const save = api(`/api/listings/${listingId}`, { method: "PATCH", body: { [name]: rawValue } })
    .then((listing) => {
      rendered.set(listingId, listing.updated_at);
      card.classList.remove("save-error");
    })
    .catch((error) => {
      card.classList.add("save-error");
      statusEl.textContent = `Nie zapisano zmiany: ${error.message}`;
    })
    .finally(() => {
      if (pendingSaves.get(listingId) === save) pendingSaves.delete(listingId);
    });
  pendingSaves.set(listingId, save);
  return save;
}

async function setStatus(listingId, status, card) {
  await pendingSaves.get(listingId);
  const body = { status };
  if (card && status === "approved") Object.assign(body, readCard(card));
  await api(`/api/listings/${listingId}`, { method: "PATCH", body });
  await refresh(true);
}

function marketBlock(listing) {
  const status = listing.market_status || "";
  const query = listing.search_query || "";
  if (!status && !query) return null;
  const box = el("div", { class: `market market-${status || "none"}` });
  const comparables = listing.market_comparables || [];
  if (status === "waiting") {
    box.append(el("span", { text: `⏳ Czeka na wycenę z ofert Vinted („${query}”). W rozszerzeniu kliknij „Wyceń szkice z ofert Vinted”.` }));
  } else if (status === "pricing") {
    box.append(el("span", { class: "spinner small-spinner" }), el("span", { text: `AI porównuje ${comparables.length} ofert z Vinted…` }));
  } else if (status === "done") {
    const matching = (listing.market_matching_indexes || []).map((index) => comparables[index]).filter(Boolean);
    box.append(el("strong", { text: `📊 ${listing.price_basis || "Wycena z Vinted"}` }));
    if (listing.market_search_url) {
      box.append(" · ", el("a", { href: listing.market_search_url, target: "_blank", text: "otwórz wyszukiwanie" }));
    }
    if (listing.price_manual) {
      box.append(el("div", { class: "small muted", text: "Twoja ręcznie wpisana cena nie została nadpisana." }));
    }
    if (matching.length) {
      const list = el("ul");
      for (const item of matching.slice(0, 12)) {
        list.append(el("li", {}, [el("a", { href: item.url, target: "_blank", text: `${formatPrice(item.price)} — ${item.title}` })]));
      }
      box.append(el("details", {}, [el("summary", { text: `Pasujące oferty (${matching.length})` }), list]));
    }
  } else if (status === "no_results" || status === "no_match") {
    box.append(el("span", { text: `Brak pasujących ofert dla „${query}”. Spróbuj innej frazy: „Wyceń ponownie”.` }));
  } else if (query) {
    box.append(el("span", { class: "muted", text: `Fraza do wyceny: „${query}”` }));
  }
  if (listing.market_error) {
    box.append(el("div", { class: "small warning-text", text: `AI: ${listing.market_error}` }));
  }
  return box;
}

function moveTargets(listing) {
  const candidates = latestListings.filter((other) => other.id !== listing.id && ["draft", "approved"].includes(other.status));
  let pool = listing.batch_id ? candidates.filter((other) => other.batch_id === listing.batch_id) : [];
  if (!pool.length) {
    const position = latestListings.findIndex((other) => other.id === listing.id);
    const neighbours = new Set(latestListings.slice(Math.max(0, position - 3), position + 4).map((other) => other.id));
    pool = candidates.filter((other) => neighbours.has(other.id));
  }
  return pool.map((other) => ({
    id: other.id,
    label: `→ ${other.batch_position ? `#${other.batch_position} ` : ""}${(other.title || "bez tytułu").slice(0, 40)}`,
  }));
}

function buildCard(listing) {
  const status = listing.status || "draft";
  const editable = status !== "generating";
  const card = el("article", { class: `card status-${status}`, "data-id": listing.id, "data-status": status });

  const photos = el("div", { class: "card-photos" });
  const movable = status === "draft" || status === "approved";
  const targets = movable ? moveTargets(listing) : [];
  (listing.photos || []).forEach((src, index) => {
    const cell = el("div", { class: index === 0 ? "photo-cell main-photo" : "photo-cell thumb" }, [
      el("a", { href: src, target: "_blank" }, [el("img", { src, alt: `Zdjęcie ${index + 1}`, loading: "lazy" })]),
    ]);
    if (movable) {
      const edit = (listing.photo_edits || [])[index] || {};
      const runEdit = async (button, body, message) => {
        cell.classList.add("busy");
        button.disabled = true;
        statusEl.textContent = message;
        try {
          await api(`/api/listings/${listing.id}/photos/${index}/edit`, { method: "POST", body });
          await refresh(true);
          statusEl.textContent = "Zdjęcie zaktualizowane.";
        } catch (error) {
          cell.classList.remove("busy");
          button.disabled = false;
          statusEl.textContent = error.message === "rembg_missing"
            ? "Białe tło wymaga dodatkowej biblioteki. Zamknij aplikację i w folderze uruchom: .\\.venv\\Scripts\\pip install -r requirements.txt"
            : `Nie udało się poprawić zdjęcia: ${error.message}`;
        }
      };
      const tools = el("div", { class: "photo-tools" });
      const enhanceButton = el("button", {
        type: "button",
        class: edit.enhance ? "tool active" : "tool",
        title: edit.enhance ? "Cofnij poprawę jasności i kolorów" : "Popraw jasność, kontrast i kolory",
        text: "✨",
      });
      enhanceButton.addEventListener("click", () => runEdit(enhanceButton, { enhance: !edit.enhance }, "Poprawiam zdjęcie…"));
      const whiteButton = el("button", {
        type: "button",
        class: edit.white_bg ? "tool active" : "tool",
        title: edit.white_bg ? "Przywróć oryginalne tło" : "Białe tło (najlepiej na zdjęciu całego przedmiotu)",
        text: "⬜",
      });
      whiteButton.addEventListener("click", () => runEdit(
        whiteButton,
        { white_bg: !edit.white_bg },
        edit.white_bg ? "Przywracam tło…" : "Wycinam tło… (pierwszy raz pobiera model ~180 MB, może potrwać minutę)",
      ));
      tools.append(enhanceButton, whiteButton);
      if ((edit.enhance || edit.white_bg) && edit.original) {
        tools.append(el("a", { class: "tool", href: edit.original, target: "_blank", title: "Zobacz oryginał", text: "👁" }));
      }
      cell.append(tools);
      const select = el("select", { class: "move-select", title: "Przenieś zdjęcie do innego przedmiotu" }, [
        el("option", { value: "", text: "⇄ Przenieś" }),
        el("option", { value: "new", text: "➕ Nowy przedmiot" }),
        ...targets.map((target) => el("option", { value: target.id, text: target.label })),
      ]);
      select.addEventListener("change", async () => {
        if (!select.value) return;
        select.disabled = true;
        try {
          await api(`/api/listings/${listing.id}/move-photo`, { method: "POST", body: { index, target: select.value } });
          await refresh(true);
          statusEl.textContent = "Przeniesiono zdjęcie. Kliknij „Generuj ponownie” przy zmienionych przedmiotach.";
        } catch (error) {
          statusEl.textContent = `Nie przeniesiono: ${error.message}`;
          select.disabled = false;
          select.value = "";
        }
      });
      cell.append(select);
    }
    photos.append(cell);
  });

  const head = el("div", { class: "card-head" }, [
    el("span", { class: `badge badge-${status}`, text: STATUS_LABELS[status] || status }),
    listing.batch_id ? el("span", { class: "chip", text: `Partia · przedmiot ${listing.batch_position || "+"}` }) : null,
    el("span", { class: "muted small", text: listing.notes ? `Notatka: ${listing.notes}` : "" }),
  ]);

  const body = el("div", { class: "card-body" }, [head]);

  if (listing.needs_regeneration && status !== "generating") {
    body.append(el("p", { class: "warning", text: "Zdjęcia tego przedmiotu się zmieniły. Kliknij „Generuj ponownie”, żeby AI poprawiło opis i cenę." }));
  }
  if (listing.ai_error) {
    body.append(el("p", { class: "warning", text: listing.ai_error_message || `AI zwróciło błąd: ${listing.ai_error}. To jest opis awaryjny.` }));
  }

  if (!editable) {
    body.append(el("div", { class: "generating" }, [el("span", { class: "spinner" }), el("span", { text: "AI analizuje zdjęcia. Możesz w tym czasie wysyłać kolejne przedmioty." })]));
  } else {
    const input = (name, value, attrs = {}) => {
      const node = el("input", { name, value: value ?? "", ...attrs });
      node.addEventListener("change", () => saveField(card, listing.id, name, node.value));
      return node;
    };
    const condition = el("select", { name: "condition" }, [
      el("option", { value: "", text: "— wybierz —" }),
      ...CONDITIONS.map((option) => el("option", { value: option, text: option, selected: option === listing.condition })),
    ]);
    if (listing.condition && !CONDITIONS.includes(listing.condition)) {
      condition.append(el("option", { value: listing.condition, text: listing.condition, selected: true }));
    }
    condition.addEventListener("change", () => saveField(card, listing.id, "condition", condition.value));

    const description = el("textarea", { name: "description", rows: 7 });
    description.value = listing.description || "";
    description.addEventListener("change", () => saveField(card, listing.id, "description", description.value));

    const path = Array.isArray(listing.category_path) && listing.category_path.length
      ? listing.category_path.join(" > ")
      : listing.category || "";

    const priceHint = Number.isFinite(Number(listing.suggested_price))
      ? `Sugerowana: ${formatPrice(listing.suggested_price)} · szybko ${formatPrice(listing.price_min)} · max ${formatPrice(listing.price_max)}${listing.price_reason ? ` — ${listing.price_reason}` : ""}`
      : "";

    body.append(
      field("Tytuł", input("title", listing.title, { maxlength: 110 }), true),
      el("div", { class: "field-grid" }, [
        field("Kategoria (oddziel „>”)", input("category_path", path, { placeholder: "Mężczyźni > Ubrania > Bluzy i swetry" }), true),
        field("Marka", input("brand", listing.brand)),
        field("Rozmiar", input("size", listing.size)),
        field("Stan", condition),
        field("Kolor", input("color", listing.color)),
        field("Materiał", input("material", listing.material)),
        field("Cena (zł)", input("price", listing.price ?? listing.suggested_price ?? "", { inputmode: "decimal" })),
      ]),
      priceHint ? el("p", { class: "price-hint small", text: priceHint }) : "",
      marketBlock(listing) || "",
      field("Opis", description, true),
    );
  }

  const actions = el("div", { class: "card-actions" });
  const button = (text, handler, cls = "") => el("button", {
    type: "button",
    class: cls,
    text,
    onclick: async (event) => {
      event.target.disabled = true;
      try {
        await handler();
      } catch (error) {
        statusEl.textContent = `Błąd: ${error.message}`;
      } finally {
        event.target.disabled = false;
      }
    },
  });

  if (status === "draft") {
    actions.append(button("Zatwierdź", () => setStatus(listing.id, "approved", card)));
  }
  if (status === "approved") {
    actions.append(button("Cofnij do sprawdzenia", () => setStatus(listing.id, "draft"), "secondary"));
  }
  if (status === "filled") {
    actions.append(
      button("Oznacz jako opublikowane", () => setStatus(listing.id, "published")),
      button("Wróć do kolejki", () => setStatus(listing.id, "approved", card), "secondary"),
    );
  }
  if (editable && status !== "filled") {
    actions.append(button("Wyceń ponownie", async () => {
      const query = window.prompt("Fraza do wyszukania podobnych ofert na Vinted:", listing.search_query || listing.title || "");
      if (query === null) return;
      await api(`/api/listings/${listing.id}/reprice`, { method: "POST", body: { search_query: query, reset_manual_price: true } });
      await refresh(true);
      statusEl.textContent = "Dodano do wyceny. W rozszerzeniu kliknij „Wyceń szkice z ofert Vinted”.";
    }, "secondary"));
    actions.append(button("Generuj ponownie", async () => {
      const notes = window.prompt("Notatka dla AI (marka, rozmiar, wady, wymiary):", listing.notes || "");
      if (notes === null) return;
      await api(`/api/listings/${listing.id}/regenerate`, { method: "POST", body: { notes } });
      await refresh(true);
    }, "secondary"));
  }
  if (editable && (status === "draft" || status === "approved")) {
    const edits = listing.photo_edits || [];
    const allEnhanced = edits.length > 0 && edits.every((edit) => edit.enhance);
    actions.append(button(allEnhanced ? "Cofnij poprawki zdjęć" : "✨ Popraw zdjęcia", async () => {
      statusEl.textContent = "Poprawiam zdjęcia…";
      await api(`/api/listings/${listing.id}/photos/enhance-all`, { method: "POST", body: { enhance: !allEnhanced } });
      await refresh(true);
      statusEl.textContent = allEnhanced ? "Przywrócono oryginalne kolory." : "Zdjęcia poprawione. Najedź na zdjęcie i kliknij 👁, żeby porównać z oryginałem.";
    }, "secondary"));
  }
  if (editable) {
    actions.append(el("a", { class: "button-link secondary", href: `/api/listings/${listing.id}/photos.zip`, text: "Zdjęcia ZIP" }));
  }
  if (listing.batch_id && listing.batch_position && (status === "draft" || status === "approved")) {
    actions.append(button("Podziel partię ponownie", async () => {
      if (!window.confirm("Usunąć karty tej partii i podzielić jej zdjęcia jeszcze raz? Ręczne poprawki w tych kartach przepadną.")) return;
      await api(`/api/batches/${listing.batch_id}/resplit`, { method: "POST" });
      await refresh(true);
      statusEl.textContent = "Dzielę partię ponownie… Nowe karty pojawią się za chwilę.";
    }, "secondary"));
  }
  actions.append(button("Odrzuć", async () => {
    if (!window.confirm("Usunąć ten przedmiot z kolejki?")) return;
    await api(`/api/listings/${listing.id}`, { method: "DELETE" });
    await refresh(true);
  }, "danger-button"));
  body.append(actions);

  card.append(photos, body);
  return card;
}

function isBusy(card) {
  return card.contains(document.activeElement) || pendingSaves.has(card.dataset.id);
}

function renderCounts(counts) {
  countsEl.innerHTML = "";
  for (const status of COUNT_ORDER) {
    countsEl.append(el("span", { class: `chip badge-${status}`, text: `${STATUS_LABELS[status]}: ${counts[status] || 0}` }));
  }
}

function applyFilter() {
  let visible = 0;
  for (const card of cardsEl.children) {
    const status = card.dataset.status;
    const show = currentFilter === "all"
      || status === currentFilter
      || (currentFilter === "draft" && status === "generating");
    card.hidden = !show;
    if (show) visible += 1;
  }
  emptyEl.hidden = visible > 0;
}

async function refresh(force = false) {
  try {
    const data = await api(`/api/queue?t=${Date.now()}`);
    latestListings = data.listings || [];
    renderCounts(data.counts || {});
    const waitingForMarket = data.listings.filter((listing) => listing.market_status === "waiting").length;
    if (waitingForMarket) {
      countsEl.append(el("span", { class: "chip badge-generating", text: `Czeka na wycenę z rynku: ${waitingForMarket}` }));
    }
    const ids = new Set();
    let previous = null;
    for (const listing of data.listings) {
      ids.add(listing.id);
      let card = cardsEl.querySelector(`[data-id="${listing.id}"]`);
      const changed = rendered.get(listing.id) !== listing.updated_at;
      if (!card || (changed && (force || !isBusy(card)))) {
        const fresh = buildCard(listing);
        if (card) card.replaceWith(fresh);
        else if (previous) previous.after(fresh);
        else cardsEl.prepend(fresh);
        card = fresh;
        rendered.set(listing.id, listing.updated_at);
      }
      previous = card;
    }
    for (const card of [...cardsEl.children]) {
      if (!ids.has(card.dataset.id) && !isBusy(card)) {
        rendered.delete(card.dataset.id);
        card.remove();
      }
    }
    applyFilter();
    const time = new Date().toLocaleTimeString("pl-PL");
    const generating = data.counts?.generating || 0;
    statusEl.textContent = generating
      ? `AI pracuje nad ${generating} przedm. · odświeżono ${time}`
      : `Odświeżono ${time}`;
  } catch (error) {
    statusEl.textContent = `Nie można połączyć z aplikacją: ${error.message}`;
  }
}

document.querySelector("#filters").addEventListener("click", (event) => {
  const target = event.target.closest("[data-filter]");
  if (!target) return;
  currentFilter = target.dataset.filter;
  document.querySelectorAll("#filters .filter").forEach((button) => button.classList.toggle("active", button === target));
  applyFilter();
});

document.querySelector("#enhanceAll").addEventListener("click", async (event) => {
  const targets = latestListings.filter((listing) => ["draft", "approved"].includes(listing.status)
    && (listing.photo_edits || []).some((edit) => !edit.enhance));
  if (!targets.length) {
    statusEl.textContent = "Wszystkie zdjęcia w kolejce są już poprawione.";
    return;
  }
  event.target.disabled = true;
  try {
    for (const [position, listing] of targets.entries()) {
      statusEl.textContent = `Poprawiam zdjęcia: przedmiot ${position + 1}/${targets.length}…`;
      await api(`/api/listings/${listing.id}/photos/enhance-all`, { method: "POST", body: { enhance: true } });
    }
    await refresh(true);
    statusEl.textContent = `Poprawiono zdjęcia ${targets.length} przedmiotów. Białe tło wybierasz przyciskiem ⬜ na konkretnym zdjęciu.`;
  } catch (error) {
    statusEl.textContent = `Błąd: ${error.message}`;
  } finally {
    event.target.disabled = false;
  }
});

document.querySelector("#approveAll").addEventListener("click", async (event) => {
  event.target.disabled = true;
  try {
    await Promise.all(pendingSaves.values());
    const result = await api("/api/queue/approve-all", { method: "POST" });
    statusEl.textContent = `Zatwierdzono: ${result.approved}. Szkice z błędem AI zostały do ręcznego sprawdzenia.`;
    await refresh(true);
  } catch (error) {
    statusEl.textContent = `Błąd: ${error.message}`;
  } finally {
    event.target.disabled = false;
  }
});

refresh(true);
setInterval(refresh, 4000);
