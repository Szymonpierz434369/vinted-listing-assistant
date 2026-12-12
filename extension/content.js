window.__vintedAssistantFill = async function fillVinted(payload) {
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const report = { fields: [], photos: 0, errors: [] };

  function visible(elements) {
    return [...elements].filter((el) => {
      const rect = el.getBoundingClientRect();
      const style = getComputedStyle(el);
      return rect.width > 0 && rect.height > 0 && style.visibility !== "hidden" && style.display !== "none";
    });
  }

  function normalize(value) {
    return `${value || ""}`.toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/ł/g, "l").replace(/\s+/g, " ").trim();
  }

  function setNativeValue(el, value) {
    const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, "value").set;
    setter.call(el, value);
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function textAround(el) {
    const label = el.id ? document.querySelector(`label[for="${CSS.escape(el.id)}"]`) : null;
    return [
      label?.innerText,
      el.getAttribute("aria-label"),
      el.getAttribute("placeholder"),
      el.name,
      el.closest("label")?.innerText,
      el.parentElement?.innerText,
    ].filter(Boolean).join(" ").toLowerCase();
  }

  function findInput(words, tag = "input") {
    const candidates = visible(document.querySelectorAll(`${tag}, [contenteditable="true"]`));
    return candidates.find((el) => words.some((word) => textAround(el).includes(word)));
  }

  function findControl(words, excluded = []) {
    const candidates = visible(document.querySelectorAll('input, button, [role="button"], [role="combobox"]'));
    return candidates.find((el) => !excluded.includes(el) && words.some((word) => textAround(el).includes(word)));
  }

  const byTestId = (id) => {
    const el = document.querySelector(`[data-testid="${id}"]`);
    return el && visible([el]).length ? el : null;
  };

  async function waitFor(check, timeout = 4000) {
    const end = Date.now() + timeout;
    while (Date.now() < end) {
      const result = check();
      if (result) return result;
      await sleep(150);
    }
    return null;
  }

  function controlValue(control) {
    const value = control.querySelector('[data-testid$="--value"]');
    return normalize(value ? value.innerText : (control.value ?? control.innerText));
  }

  // Listy Vinted (Radix) otwieraja sie na pointerdown, a nie na zwykly click().
  function realClick(el) {
    const rect = el.getBoundingClientRect();
    const base = {
      bubbles: true, cancelable: true, composed: true, view: window, button: 0,
      clientX: rect.left + rect.width / 2, clientY: rect.top + rect.height / 2,
      pointerId: 1, pointerType: "mouse", isPrimary: true,
    };
    el.dispatchEvent(new PointerEvent("pointerdown", { ...base, buttons: 1 }));
    el.dispatchEvent(new MouseEvent("mousedown", { ...base, buttons: 1 }));
    el.dispatchEvent(new PointerEvent("pointerup", { ...base, buttons: 0 }));
    el.dispatchEvent(new MouseEvent("mouseup", { ...base, buttons: 0 }));
    el.dispatchEvent(new MouseEvent("click", { ...base, buttons: 0 }));
  }

  const openMenu = () => document.querySelector('[role="menu"][data-state="open"]');

  function closeMenu() {
    const target = openMenu() || document.activeElement || document.body;
    target.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", code: "Escape", keyCode: 27, bubbles: true }));
  }

  async function openDropdown(control) {
    if (openMenu()) {
      closeMenu();
      await waitFor(() => !openMenu(), 1000);
    }
    control.scrollIntoView({ block: "center" });
    await sleep(150);
    realClick(control);
    return waitFor(openMenu, 2500);
  }

  function typeInto(input, text) {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
    setter.call(input, text);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  }

  function optionLabel(el) {
    return (el.getAttribute("aria-label")
      || el.querySelector('[data-testid$="--title"]')?.innerText
      || `${el.innerText || ""}`.split("\n")[0]).trim();
  }

  function matchOption(options, value) {
    const wanted = normalize(value);
    if (!wanted) return null;
    const labelled = options.map((el) => ({ el, text: normalize(optionLabel(el)) }));
    const tokens = (text) => text.split(/[\s/|,()]+/).filter(Boolean);
    return (labelled.find((item) => item.text === wanted)
      || labelled.find((item) => tokens(item.text).includes(wanted))
      || labelled.find((item) => wanted.length >= 4 && item.text.startsWith(wanted))
      || labelled.find((item) => wanted.length >= 4 && item.text.includes(wanted)))?.el || null;
  }

  async function selectCategory(payloadInfo) {
    const control = byTestId("catalog-select-dropdown-input");
    const path = payloadInfo.path;
    const leaf = path.at(-1);
    if (!control) {
      report.errors.push("kategoria: nie znaleziono pola");
      return false;
    }
    if (controlValue(control) === normalize(leaf)) return true;

    // 1) wyszukiwarka kategorii i klikniecie dokladnie tej kategorii (po numerze z drzewa Vinted)
    let menu = await openDropdown(control);
    const search = menu && document.getElementById("catalog-search-input");
    if (search) {
      typeInto(search, leaf);
      const result = await waitFor(() => {
        if (payloadInfo.id) return document.getElementById(`catalog-search-${payloadInfo.id}-result`);
        const results = [...document.querySelectorAll('[id^="catalog-search-"][id$="-result"]')];
        const parents = normalize(path.slice(0, -1).join(" > "));
        return results.find((el) => normalize(el.innerText).startsWith(normalize(leaf)) && normalize(el.innerText).includes(parents))
          || results.find((el) => normalize(el.innerText.split("\n")[0]) === normalize(leaf));
      }, 3000);
      if (result) {
        result.click();
        if (await waitFor(() => controlValue(control) === normalize(leaf), 2000)) return true;
      }
    }

    // 2) przejscie poziom po poziomie
    menu = openMenu() ? openMenu() : await openDropdown(control);
    if (search) {
      typeInto(document.getElementById("catalog-search-input") || search, "");
      await sleep(600);
    }
    for (let level = 0; level < path.length; level += 1) {
      const id = payloadInfo.ids?.[level];
      const item = await waitFor(() => (id && document.getElementById(`catalog-${id}`))
        || [...document.querySelectorAll('[data-testid="category-list"] [id^="catalog-"]')]
          .find((el) => normalize(el.innerText.split("\n")[0]) === normalize(path[level])), 2000);
      if (!item) break;
      item.click();
      await sleep(600);
    }
    if (await waitFor(() => controlValue(control) === normalize(leaf), 2000)) return true;
    closeMenu();
    report.errors.push(`kategoria: nie udało się wybrać ${path.join(" > ")}`);
    return false;
  }

  async function chooseFromDropdown(testId, values, name, { search = null } = {}) {
    const list = values.map((value) => `${value || ""}`.trim()).filter(Boolean);
    if (!list.length) return false;
    const control = await waitFor(() => byTestId(testId), 3000);
    if (!control) {
      report.errors.push(`${name}: brak pola w formularzu`);
      return false;
    }
    let chosen = 0;
    for (const value of list) {
      if (controlValue(control).split(/,\s*/).includes(normalize(value))) {
        chosen += 1;
        continue;
      }
      let menu = openMenu() && control.getAttribute("aria-expanded") === "true" ? openMenu() : await openDropdown(control);
      if (!menu) {
        report.errors.push(`${name}: lista się nie otworzyła`);
        break;
      }
      if (search) {
        const input = menu.querySelector(search);
        if (input) {
          typeInto(input, value);
          await sleep(1300);
          menu = openMenu() || menu;
        }
      }
      const options = () => [...(openMenu() || menu).querySelectorAll('[role="radio"], [role="checkbox"]')];
      const option = await waitFor(() => matchOption(options(), value), 2000);
      if (option) {
        if (option.getAttribute("aria-checked") !== "true") option.click();
        chosen += 1;
        await sleep(500);
      } else {
        const seen = [...new Set(options().map(optionLabel))].slice(0, 12).join(", ");
        report.errors.push(`${name}: brak opcji „${value}”${seen ? ` (dostępne m.in.: ${seen})` : ""}`);
      }
    }
    if (openMenu()) {
      closeMenu();
      await sleep(300);
    }
    if (chosen) report.fields.push(name);
    return chosen > 0;
  }

  async function setField(words, value, reportName) {
    if (value === undefined || value === null || `${value}`.trim() === "") return false;
    const control = findControl(words);
    if (!control || !("value" in control)) return false;
    setNativeValue(control, `${value}`);
    report.fields.push(reportName);
    return true;
  }

  const splitList = (value, max) => `${value || ""}`.split(/\s*[,/]\s*|\s+i\s+/).filter(Boolean).slice(0, max);
  const details = payload.details || {};
  const price = payload.price ?? payload.suggested_price ?? "";

  const titleEl = byTestId("title--input") || findInput(["tytul", "tytuł", "title", "nazwa"]);
  if (titleEl && payload.title) {
    setNativeValue(titleEl, payload.title);
    report.fields.push("tytuł");
  }
  const descEl = byTestId("description--input") || findInput(["opis", "description"], "textarea");
  if (descEl && payload.description) {
    if ("value" in descEl) setNativeValue(descEl, payload.description);
    else descEl.textContent = payload.description;
    report.fields.push("opis");
  }

  const categoryPath = Array.isArray(payload.category_path) && payload.category_path.length
    ? payload.category_path
    : [payload.category].filter(Boolean);
  if (categoryPath.length && await selectCategory({ path: categoryPath, id: payload.catalog_id, ids: payload.catalog_ids })) {
    report.fields.push("kategoria");
    // pola marki, rozmiaru, stanu itd. pojawiaja sie dopiero po wybraniu kategorii
    await waitFor(() => byTestId("category-condition-single-list-input") || byTestId("brand-select-dropdown-input"), 4000);
    await sleep(500);
  }

  await chooseFromDropdown("brand-select-dropdown-input", [payload.brand], "marka", { search: '[data-testid="brand-search--input"], input' });
  await chooseFromDropdown("category-size-single-grid-input", [payload.size], "rozmiar");
  await chooseFromDropdown("category-condition-single-list-input", [payload.condition], "stan");
  await chooseFromDropdown("color-select-dropdown-input", splitList(payload.color, 2), "kolor");
  await chooseFromDropdown("category-material-multi-list-input", splitList(payload.material, 3), "materiał");

  await setField(["jezyk", "język", "language"], details.language || details.language_book, "język");
  await setField(["autor", "author"], details.author, "autor");
  await setField(["isbn"], details.isbn || details.isbn_nav, "ISBN");
  if (details.book_title) {
    const bookTitleEl = findControl(["tytul ksiazki", "tytuł książki", "book title"], titleEl ? [titleEl] : []);
    if (bookTitleEl && "value" in bookTitleEl) {
      setNativeValue(bookTitleEl, details.book_title);
      report.fields.push("tytuł książki");
    }
  }

  const priceEl = byTestId("price-input--input") || findControl(["cena", "price"]);
  if (priceEl && price !== "" && "value" in priceEl) {
    setNativeValue(priceEl, `${price}`);
    report.fields.push("cena");
  }

  const fieldText = report.fields.length ? `Pola: ${report.fields.join(", ")}` : "Pola: brak";
  const errorText = report.errors.length ? `\nDo uzupełnienia ręcznie:\n${report.errors.join("\n")}` : "";
  return `${fieldText}${errorText}`;
};

window.__vintedAssistantExtractWardrobe = function extractWardrobe() {
  function parsePrice(text) {
    const match = `${text || ""}`.replace(/\s+/g, " ").match(/(\d+(?:[,.]\d{1,2})?)\s*(zł|PLN|€|EUR|£|GBP)?/i);
    if (!match) return { price: null, currency: "" };
    return {
      price: Number(match[1].replace(",", ".")),
      currency: match[2] || "",
    };
  }

  function cardFor(link) {
    let node = link;
    for (let i = 0; i < 5 && node?.parentElement; i += 1) {
      node = node.parentElement;
      if (node.innerText && node.querySelector("img")) return node;
    }
    return link;
  }

  const seen = new Map();
  const links = [...document.querySelectorAll('a[href*="/items/"]')];
  for (const link of links) {
    const url = new URL(link.href, location.origin).href.split("?")[0];
    if (seen.has(url)) continue;

    const card = cardFor(link);
    const text = card.innerText || link.innerText || "";
    const isSold = /(^|\n)\s*(sprzedane|sprzedany|sprzedana|sold)\s*($|\n)/i.test(text);
    const lines = text.split("\n").map((line) => line.trim()).filter(Boolean);
    const priceLine = lines.find((line) => /(\d+(?:[,.]\d{1,2})?)\s*(zł|PLN|€|EUR|£|GBP)/i.test(line)) || "";
    const parsed = parsePrice(priceLine);
    const image = card.querySelector("img")?.src || "";
    const imgAlt = card.querySelector("img")?.alt || "";
    const title = imgAlt || lines.find((line) => line !== priceLine && !line.toLowerCase().includes("incl.")) || link.getAttribute("title") || "";
    const idMatch = url.match(/\/items\/(\d+)/);

    seen.set(url, {
      id: idMatch ? idMatch[1] : "",
      title,
      price_text: priceLine,
      price: parsed.price,
      currency: parsed.currency,
      url,
      image,
      status: isSold ? "sold" : "active",
    });
  }

  return [...seen.values()].filter((item) => item.status === "active" && (item.title || item.price || item.url));
};

window.__vintedAssistantExtractListing = async function extractListing() {
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const normalize = (value) => `${value || ""}`.replace(/\s+/g, " ").trim();
  const normalizeKey = (value) => normalize(value).toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");

  window.scrollTo({ top: 0, behavior: "instant" });
  await sleep(250);

  const jsonProducts = [];
  function collectProducts(value) {
    if (!value) return;
    if (Array.isArray(value)) {
      value.forEach(collectProducts);
      return;
    }
    if (typeof value !== "object") return;
    if (value["@type"] === "Product" || (Array.isArray(value["@type"]) && value["@type"].includes("Product"))) jsonProducts.push(value);
    for (const child of Object.values(value)) collectProducts(child);
  }
  for (const script of document.querySelectorAll('script[type="application/ld+json"]')) {
    try {
      collectProducts(JSON.parse(script.textContent || "null"));
    } catch (_error) {
      // Ignore unrelated or malformed structured data.
    }
  }
  const product = jsonProducts[0] || {};

  function meta(name) {
    return document.querySelector(`meta[property="${name}"]`)?.content || document.querySelector(`meta[name="${name}"]`)?.content || "";
  }

  function fieldValue(labels) {
    const wanted = labels.map(normalizeKey);
    const nodes = [...document.querySelectorAll("dt, dd, p, span, div")];
    const label = nodes.find((node) => {
      const text = normalizeKey(node.innerText || node.textContent);
      return wanted.includes(text) && node.children.length <= 2;
    });
    if (!label) return "";
    const candidates = [
      label.nextElementSibling,
      label.parentElement?.nextElementSibling,
      ...[...(label.parentElement?.children || [])].filter((child) => child !== label),
    ].filter(Boolean);
    for (const candidate of candidates) {
      const text = normalize(candidate.innerText || candidate.textContent);
      if (text && !wanted.includes(normalizeKey(text)) && text.length < 180) return text;
    }
    return "";
  }

  function itemAttributes() {
    const result = {};
    for (const row of document.querySelectorAll('[data-testid^="item-attributes-"]')) {
      const testId = row.getAttribute("data-testid") || "";
      if (testId.endsWith("-faq-link")) continue;
      const key = testId.replace(/^item-attributes-/, "");
      const cells = [...row.querySelectorAll(":scope > .details-list__item-value")];
      const label = normalize(cells[0]?.innerText || cells[0]?.textContent);
      const valueNode = row.querySelector(`[itemprop="${CSS.escape(key)}"]`) || cells.at(-1);
      const value = normalize(valueNode?.innerText || valueNode?.textContent);
      if (!value || value === label || key === "upload_date") continue;
      result[key] = value;
      if (label) result[normalizeKey(label).replace(/\s+/g, "_")] = value;
    }
    return result;
  }

  function descriptionFromDom() {
    const labels = [...document.querySelectorAll("h2, h3, p, span, div")].filter((node) => ["opis", "description"].includes(normalizeKey(node.innerText || node.textContent)));
    for (const label of labels) {
      const parent = label.parentElement;
      const candidates = [label.nextElementSibling, parent?.nextElementSibling, ...[...(parent?.children || [])].filter((child) => child !== label)].filter(Boolean);
      for (const node of candidates) {
        const text = normalize(node.innerText || node.textContent);
        if (text.length >= 20 && text.length <= 6000) return text;
      }
    }
    return "";
  }

  function addImage(target, value) {
    const values = Array.isArray(value) ? value : [value];
    for (const entry of values) {
      const url = typeof entry === "string" ? entry : entry?.url || entry?.contentUrl || "";
      try {
        const parsed = new URL(url, location.href);
        if (parsed.protocol === "https:" && /(^|\.)vinted\.net$/i.test(parsed.hostname)) target.add(parsed.href);
      } catch (_error) {
        // Skip invalid image URLs.
      }
    }
  }

  const photos = new Set();
  addImage(photos, product.image);
  const galleryImages = document.querySelectorAll('img[data-testid^="item-photo-"][data-testid$="--img"]');
  for (const image of galleryImages) {
    const candidates = [];
    if (image.src) candidates.push(image.src);
    if (image.currentSrc) candidates.push(image.currentSrc);
    if (image.srcset) {
      const largest = image.srcset.split(",").map((entry) => entry.trim().split(/\s+/)[0]).filter(Boolean).pop();
      if (largest) candidates.push(largest);
    }
    addImage(photos, candidates);
  }
  if (!photos.size) {
    addImage(photos, meta("og:image"));
  }

  const attributes = itemAttributes();
  const details = {
    ...attributes,
    brand: attributes.brand || attributes.marka || fieldValue(["Marka", "Brand"]),
    size: attributes.size || attributes.rozmiar || fieldValue(["Rozmiar", "Size"]),
    condition: attributes.status || attributes.condition || attributes.stan || fieldValue(["Stan", "Condition"]),
    material: attributes.material || attributes.materiał || fieldValue(["Materiał", "Material"]),
    color: attributes.color || attributes.kolor || fieldValue(["Kolor", "Color"]),
    language: attributes.language_book || attributes.language || attributes.jezyk || "",
    author: attributes.author || attributes.autor || "",
    book_title: attributes.book_title || "",
    isbn: attributes.isbn_nav || attributes.isbn || "",
  };
  const categoryPath = [...document.querySelectorAll('[data-testid="breadcrumb"]')]
    .filter((link) => !`${link.getAttribute("href") || ""}`.includes("/brand/"))
    .map((link) => normalize(link.innerText || link.textContent))
    .filter((text) => text && !["Vinted", "Strona główna"].includes(text))
    .slice(-6);
  const offer = Array.isArray(product.offers) ? product.offers[0] : product.offers || {};
  const productBrand = typeof product.brand === "string" ? product.brand : product.brand?.name || "";
  const priceText = `${offer.price || fieldValue(["Cena", "Price"]) || ""}`;
  const priceMatch = priceText.replace(/\s/g, "").match(/\d+(?:[,.]\d{1,2})?/);

  return {
    url: location.href.split("?")[0].replace(/\/$/, ""),
    title: normalize(product.name || document.querySelector("h1")?.innerText || meta("og:title").replace(/\s*\|\s*Vinted.*$/i, "")),
    description: normalize(product.description || descriptionFromDom() || meta("description")),
    price: priceMatch ? Number(priceMatch[0].replace(",", ".")) : null,
    currency: offer.priceCurrency || "PLN",
    category: categoryPath.at(-1) || fieldValue(["Kategoria", "Category"]),
    category_path: categoryPath,
    brand: details.brand || normalize(productBrand),
    size: details.size,
    condition: details.condition || normalize(product.itemCondition || "").replace(/^https?:.*\//, ""),
    material: details.material,
    color: details.color || normalize(product.color),
    details,
    photos: [...photos],
  };
};

window.__vintedAssistantDeleteListing = async function deleteListing(expectedItemId) {
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const normalize = (value) => `${value || ""}`.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/\s+/g, " ").trim();
  if (!new RegExp(`/items/${expectedItemId}(?:-|/|$)`).test(location.pathname)) {
    return { ok: false, reason: "Otwarta strona nie jest starym ogłoszeniem." };
  }
  const visible = (element) => {
    const rect = element.getBoundingClientRect();
    const style = getComputedStyle(element);
    return rect.width > 0 && rect.height > 0 && style.display !== "none" && style.visibility !== "hidden";
  };
  const controls = () => [...document.querySelectorAll('button, a, [role="button"], [role="menuitem"]')].filter(visible);
  const exactDelete = () => controls().find((element) => ["usun", "usun ogloszenie", "delete", "delete item"].includes(normalize(element.innerText || element.getAttribute("aria-label"))));
  let deleteButton = exactDelete();
  if (!deleteButton) {
    const menu = controls().find((element) => {
      const text = normalize(`${element.innerText || ""} ${element.getAttribute("aria-label") || ""} ${element.getAttribute("title") || ""}`);
      return ["wiecej", "more", "menu", "akcje", "actions", "..."].includes(text);
    });
    if (!menu) return { ok: false, reason: "Nie znaleziono menu działań starego ogłoszenia." };
    menu.click();
    await sleep(450);
    deleteButton = exactDelete();
  }
  if (!deleteButton) return { ok: false, reason: "Nie znaleziono jednoznacznego przycisku Usuń." };
  deleteButton.click();
  await sleep(500);
  const dialog = [...document.querySelectorAll('[role="dialog"], dialog')].find(visible);
  const confirmCandidates = dialog ? [...dialog.querySelectorAll("button")].filter(visible) : controls();
  const confirm = confirmCandidates.find((element) => ["usun", "tak, usun", "delete", "confirm delete"].includes(normalize(element.innerText || element.textContent)));
  if (!confirm) return { ok: false, reason: "Vinted wymaga dodatkowego kroku. Dokończ usuwanie ręcznie w otwartym oknie." };
  confirm.click();
  await sleep(1200);
  return { ok: true };
};

window.__vintedAssistantExtractSearch = async function extractSearch(limit = 40) {
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const priceRe = /(\d[\d\s]*(?:[,.]\d{1,2})?)\s*(zł|PLN|€|EUR|£|GBP)/i;

  function parsePrice(text) {
    const match = `${text || ""}`.replace(/ /g, " ").match(priceRe);
    if (!match) return { price: null, currency: "" };
    return { price: Number(match[1].replace(/\s/g, "").replace(",", ".")), currency: match[2] || "" };
  }

  function cardFor(link) {
    let node = link;
    for (let i = 0; i < 6 && node?.parentElement; i += 1) {
      node = node.parentElement;
      if (node.querySelectorAll('a[href*="/items/"]').length > 2) break;
      if (node.innerText && node.querySelector("img") && priceRe.test(node.innerText)) return node;
    }
    return link.parentElement || link;
  }

  function collect() {
    const seen = new Map();
    for (const link of document.querySelectorAll('a[href*="/items/"]')) {
      let url;
      try {
        url = new URL(link.href, location.origin).href.split("?")[0];
      } catch (_error) {
        continue;
      }
      if (!/\/items\/\d+/.test(url) || seen.has(url)) continue;
      const card = cardFor(link);
      const text = (card.innerText || "").replace(/ /g, " ");
      if (/(^|\n)\s*(sprzedane|sold)\s*($|\n)/i.test(text)) continue;
      const lines = text.split("\n").map((line) => line.trim()).filter(Boolean);
      const priceLine = lines.find((line) => priceRe.test(line)) || "";
      const parsed = parsePrice(priceLine);
      if (!parsed.price) continue;
      const img = card.querySelector("img");
      const alt = (img?.alt || link.getAttribute("title") || "").trim();
      seen.set(url, {
        title: alt || lines[0] || "",
        price: parsed.price,
        currency: parsed.currency || "zł",
        url,
        image: img?.src || "",
        details: lines.filter((line) => line !== priceLine && !/zawiera|incl\.|ochron/i.test(line)).slice(0, 6),
      });
    }
    return [...seen.values()];
  }

  let items = collect();
  for (let round = 0; round < 3 && items.length < limit; round += 1) {
    window.scrollTo({ top: document.body.scrollHeight, behavior: "instant" });
    await sleep(900);
    items = collect();
  }
  window.scrollTo({ top: 0, behavior: "instant" });
  return items.slice(0, limit);
};
