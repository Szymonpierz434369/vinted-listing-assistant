const state = {
  items: [],
};

const money = new Intl.NumberFormat("pl-PL", {
  style: "currency",
  currency: "PLN",
  maximumFractionDigits: 0,
});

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

function settings() {
  return {
    costPercent: Number(document.querySelector("#costPercent").value || 0),
    packingCost: Number(document.querySelector("#packingCost").value || 0),
    discountPercent: Number(document.querySelector("#discountPercent").value || 0),
  };
}

function marginFor(price) {
  const { costPercent, packingCost, discountPercent } = settings();
  const expectedSale = price * (1 - discountPercent / 100);
  const estimatedCost = price * (costPercent / 100);
  return expectedSale - estimatedCost - packingCost;
}

function titleLooksWeak(title) {
  const words = `${title || ""}`.trim().split(/\s+/).filter(Boolean);
  return words.length < 3;
}

function renderAdvice(items, prices) {
  const timeAdvice = document.querySelector("#timeAdvice");
  timeAdvice.innerHTML = [
    "Najpierw testuj wieczory: 19:00-22:00, szczegolnie niedziela i poniedzialek.",
    "Drugi dobry slot do testow: 12:00-14:00, gdy ludzie przegladaja telefon w przerwie.",
    "Wystawiaj partiami po kilka rzeczy, zamiast wrzucac cala szafe naraz.",
    "Odnotuj godzine publikacji i porownuj polubienia po 24 godzinach."
  ].map((text) => `<li>${text}</li>`).join("");

  const weakTitles = items.filter((item) => titleLooksWeak(item.title)).length;
  const missingImages = items.filter((item) => !item.image).length;
  const lowPrices = prices.filter((price) => price > 0 && price < 20).length;
  const highPrices = prices.filter((price) => price > 0 && price > average(prices) * 1.8).length;

  const advice = [];
  if (!items.length) advice.push("Otworz swoja szafe Vinted, przewin liste i kliknij import w rozszerzeniu.");
  if (weakTitles) advice.push(`${weakTitles} ofert ma bardzo krotki tytul. Dodaj marke, typ rzeczy i styl.`);
  if (missingImages) advice.push(`${missingImages} ofert nie ma wykrytego zdjecia w imporcie. Przewin szafe wolniej i zaimportuj ponownie.`);
  if (lowPrices) advice.push(`${lowPrices} ofert jest ponizej 20 zl. Rozwaz bundle/rabaty zamiast osobnej obnizki.`);
  if (highPrices) advice.push(`${highPrices} ofert jest mocno powyzej sredniej szafy. Sprawdz, czy zdjecia i opis uzasadniaja cene.`);
  advice.push("Najwiekszy wplyw zwykle maja: jasne pierwsze zdjecie, marka w tytule, rozmiar, stan i konkretne wymiary.");
  advice.push("Marza jest szacunkiem z ustawien powyzej. Vinted moze zmieniac zasady i koszty po stronie kupujacego.");

  document.querySelector("#qualityAdvice").innerHTML = advice.map((text) => `<li>${text}</li>`).join("");
}

function average(values) {
  const usable = values.filter((value) => value > 0);
  return usable.length ? usable.reduce((sum, value) => sum + value, 0) / usable.length : 0;
}

function render() {
  const items = state.items;
  const prices = items.map(parsePrice);
  const total = prices.reduce((sum, price) => sum + price, 0);
  const avg = average(prices);
  const margin = prices.reduce((sum, price) => sum + marginFor(price), 0);

  document.querySelector("#itemCount").textContent = String(items.length);
  document.querySelector("#avgPrice").textContent = money.format(avg);
  document.querySelector("#totalValue").textContent = money.format(total);
  document.querySelector("#estimatedMargin").textContent = money.format(margin);

  const rows = document.querySelector("#wardrobeRows");
  rows.innerHTML = items.map((item) => {
    const price = parsePrice(item);
    const imageUrl = escapeHtml(item.image);
    const url = escapeHtml(item.url);
    const titleText = escapeHtml(item.title || "Bez tytulu");
    const image = imageUrl ? `<img src="${imageUrl}" alt="">` : "<span class=\"thumb-placeholder\"></span>";
    const title = url ? `<a href="${url}" target="_blank" rel="noreferrer">${titleText}</a>` : titleText;
    return `
      <tr>
        <td><div class="item-cell">${image}<span>${title}</span></div></td>
        <td>${price ? money.format(price) : item.price_text || "-"}</td>
        <td>${price ? money.format(marginFor(price)) : "-"}</td>
        <td>${item.status || "active"}</td>
      </tr>
    `;
  }).join("");

  renderAdvice(items, prices);
}

async function loadWardrobe() {
  const response = await fetch(`/api/wardrobe?t=${Date.now()}`, { cache: "no-store" });
  const data = await response.json();
  state.items = data.items || [];
  const info = document.querySelector("#importInfo");
  info.textContent = data.last_imported_at
    ? `Ostatni import: ${new Date(data.last_imported_at).toLocaleString("pl-PL")}. Zrodlo: ${data.source_url || "-"}`
    : "Importuj dane rozszerzeniem Chrome z otwartej szafy Vinted.";
  render();
}

for (const id of ["costPercent", "packingCost", "discountPercent"]) {
  const input = document.querySelector(`#${id}`);
  input.value = localStorage.getItem(id) || input.value;
  input.addEventListener("input", () => {
    localStorage.setItem(id, input.value);
    render();
  });
}

document.querySelector("#refreshWardrobe").addEventListener("click", loadWardrobe);
loadWardrobe();
