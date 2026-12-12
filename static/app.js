const initialListingId = window.__initialListingId || "";
let visibleListingId = "";

function clearListing(message = "Czekam na nowe zdjecia z telefonu.") {
  document.querySelector("#title").textContent = "Nowe ogloszenie";
  document.querySelector("#description").value = "";
  document.querySelector("#category").textContent = "-";
  document.querySelector("#brand").textContent = "-";
  document.querySelector("#condition").textContent = "-";
  document.querySelector("#color").textContent = "-";
  document.querySelector("#hashtags").textContent = "-";
  document.querySelector("#suggestedPrice").textContent = "-";
  document.querySelector("#priceRange").textContent = "-";
  document.querySelector("#priceReason").textContent = "Wycena pojawi się po wygenerowaniu ogłoszenia.";
  document.querySelector("#priceBasis").textContent = "-";
  document.querySelector("#photos").innerHTML = "";
  document.querySelector("#refreshStatus").textContent = message;
}

async function loadLatest() {
  const button = document.querySelector("#refresh");
  const status = document.querySelector("#refreshStatus");
  if (button) button.disabled = true;
  if (status) status.textContent = "Odswiezanie...";

  try {
    const response = await fetch(`/api/latest?t=${Date.now()}`, {
      cache: "no-store",
    });
    if (!response.ok) {
      if (status) status.textContent = "Brak wygenerowanego ogloszenia.";
      return;
    }

    const data = await response.json();
    if (data.id === initialListingId && visibleListingId !== data.id) {
      clearListing("Czekam na nowy przedmiot. Wyslij zdjecia telefonem.");
      return;
    }

    visibleListingId = data.id || "";
    document.querySelector("#title").textContent = data.title || "Bez tytulu";
    document.querySelector("#description").value = data.description || "";
    document.querySelector("#category").textContent = data.category || "-";
    document.querySelector("#brand").textContent = data.brand || "-";
    document.querySelector("#condition").textContent = data.condition || "-";
    document.querySelector("#color").textContent = data.color || "-";
    document.querySelector("#hashtags").textContent = (data.hashtags || []).join(", ") || "-";
    const currency = data.price_currency || "PLN";
    const formatPrice = (value) => Number.isFinite(Number(value))
      ? `${Number(value).toLocaleString("pl-PL")} zł`
      : "-";
    document.querySelector("#suggestedPrice").textContent = formatPrice(data.suggested_price);
    document.querySelector("#priceRange").textContent = Number.isFinite(Number(data.price_min)) && Number.isFinite(Number(data.price_max))
      ? `Szybka sprzedaż: ${formatPrice(data.price_min)} · górna granica: ${formatPrice(data.price_max)}`
      : "Brak zakresu cenowego";
    document.querySelector("#priceReason").textContent = data.price_reason || "Cena orientacyjna na podstawie danych przedmiotu.";
    const confidenceLabels = { low: "niska", medium: "średnia", high: "wysoka" };
    document.querySelector("#priceBasis").textContent = `${data.price_basis || "Zdjęcia i notatki"} · pewność: ${confidenceLabels[data.price_confidence] || data.price_confidence || "niska"} · ${currency}`;

    const photos = document.querySelector("#photos");
    photos.innerHTML = "";
    for (const src of data.photos || []) {
      const img = document.createElement("img");
      img.src = `${src}?t=${Date.now()}`;
      img.alt = "Zdjecie ogloszenia";
      photos.appendChild(img);
    }

    const time = new Date().toLocaleTimeString("pl-PL", {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
    if (status) {
      const aiNote = data.ai_error
        ? ` Uwaga: ${data.ai_error_message || "AI zwróciło błąd, pokazuję opis awaryjny."}`
        : data.confidence === "fallback_without_openai_key"
          ? " Uwaga: brak aktywnego klucza OpenAI, pokazuje opis awaryjny."
          : "";
      status.textContent = `Odswiezono ${time}. ID: ${data.id || "-"}${aiNote}`;
    }
  } catch (error) {
    if (status) {
      status.textContent = `Blad odswiezania: ${error.message}`;
    } else {
      console.error(error);
    }
  } finally {
    if (button) button.disabled = false;
  }
}

document.querySelector("#refresh")?.addEventListener("click", loadLatest);
document.querySelector("#clearListing")?.addEventListener("click", async () => {
  if (!visibleListingId) {
    clearListing("Panel jest już gotowy na nowy przedmiot.");
    return;
  }
  if (!window.confirm("Wyczyścić obecny przedmiot i przygotować panel na kolejny?")) return;

  const button = document.querySelector("#clearListing");
  if (button) button.disabled = true;
  try {
    const response = await fetch("/api/latest", { method: "DELETE" });
    if (!response.ok && response.status !== 404) throw new Error(`HTTP ${response.status}`);
    visibleListingId = "";
    clearListing("Wyczyszczono. Możesz teraz wysłać zdjęcia kolejnego przedmiotu.");
  } catch (error) {
    document.querySelector("#refreshStatus").textContent = `Błąd czyszczenia: ${error.message}`;
  } finally {
    if (button) button.disabled = false;
  }
});
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) loadLatest();
});
window.addEventListener("focus", loadLatest);
clearListing();
loadLatest();
setInterval(loadLatest, 5000);
