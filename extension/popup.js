const statusEl = document.querySelector("#status");

function wait(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function latestListing() {
  const response = await fetch("http://127.0.0.1:8765/api/latest");
  if (!response.ok) {
    throw new Error("Brak najnowszego ogloszenia w lokalnej aplikacji.");
  }
  return response.json();
}

async function uploadPhotosWithDebugger(tabId, paths) {
  if (!paths?.length) {
    return "Zdjecia: brak";
  }

  const target = { tabId };
  let attached = false;
  try {
    await chrome.debugger.attach(target, "1.3");
    attached = true;

    await chrome.debugger.sendCommand(target, "Runtime.evaluate", {
      expression: `(() => {
        const buttons = [...document.querySelectorAll('button, label, div')];
        const upload = buttons.find((el) => /dodaj zdj|upusc pliki|upuść pliki/i.test(el.innerText || ''));
        if (upload) upload.click();
      })()`,
      awaitPromise: false,
    });
    await wait(300);

    const documentResult = await chrome.debugger.sendCommand(target, "DOM.getDocument", {
      depth: -1,
      pierce: true,
    });
    const nodes = await chrome.debugger.sendCommand(target, "DOM.querySelectorAll", {
      nodeId: documentResult.root.nodeId,
      selector: 'input[type="file"]',
    });

    if (!nodes.nodeIds.length) {
      throw new Error("Nie znaleziono input[type=file] na stronie Vinted.");
    }

    const indexResult = await chrome.debugger.sendCommand(target, "Runtime.evaluate", {
      expression: `(() => {
        const inputs = [...document.querySelectorAll('input[type="file"]')];
        const scored = inputs.map((input, index) => {
          const accept = (input.accept || '').toLowerCase();
          let score = 0;
          if (accept.includes('image') || accept.includes('jpg') || accept.includes('png') || accept.includes('jpeg')) score += 5;
          if (input.multiple) score += 3;
          if ((input.name || '').toLowerCase().includes('photo')) score += 2;
          if ((input.id || '').toLowerCase().includes('photo')) score += 2;
          return { index, score };
        }).sort((a, b) => b.score - a.score);
        return scored[0]?.index ?? 0;
      })()`,
      returnByValue: true,
    });

    const inputIndex = Math.max(0, Math.min(Number(indexResult.result.value || 0), nodes.nodeIds.length - 1));
    await chrome.debugger.sendCommand(target, "DOM.setFileInputFiles", {
      nodeId: nodes.nodeIds[inputIndex],
      files: paths,
    });

    await chrome.debugger.sendCommand(target, "Runtime.evaluate", {
      expression: `(() => {
        const input = [...document.querySelectorAll('input[type="file"]')][${inputIndex}];
        if (!input) return;
        input.dispatchEvent(new Event('input', { bubbles: true, composed: true }));
        input.dispatchEvent(new Event('change', { bubbles: true, composed: true }));
      })()`,
      awaitPromise: false,
    });

    return `Zdjecia: wyslano ${paths.length}/${paths.length}`;
  } finally {
    if (attached) {
      try {
        await chrome.debugger.detach(target);
      } catch (_error) {
        // Ignore detach failures; Chrome may already have detached.
      }
    }
  }
}

const API = "http://127.0.0.1:8765";

async function fillTab(tab, listing) {
  await chrome.scripting.executeScript({
    target: { tabId: tab.id },
    files: ["content.js"]
  });
  const [result] = await chrome.scripting.executeScript({
    target: { tabId: tab.id },
    func: (payload) => window.__vintedAssistantFill(payload),
    args: [listing]
  });
  statusEl.textContent = "Wypelniono tekst. Wgrywanie zdjec...";
  let photoResult;
  try {
    photoResult = await uploadPhotosWithDebugger(tab.id, listing.photo_paths || []);
  } catch (error) {
    const zipUrl = listing.id ? `${API}/api/listings/${listing.id}/photos.zip` : `${API}/api/latest/photos.zip`;
    photoResult = `Zdjecia: nie udalo sie wgrac automatycznie (${error.message}).\nPobierz je: ${zipUrl}`;
  }
  return `${result.result || "Tekst: gotowe."}\n${photoResult}`;
}

async function activeTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  return tab;
}

function isVintedNewItemTab(tab) {
  try {
    const url = new URL(tab?.url || "");
    return /(^|\.)vinted\.(pl|com)$/.test(url.hostname) && url.pathname.startsWith("/items/new");
  } catch (_error) {
    return false;
  }
}

async function apiJson(path, options = {}) {
  const response = await fetch(`${API}${path}`, {
    ...options,
    headers: options.body ? { "Content-Type": "application/json" } : undefined,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(data.error || `HTTP ${response.status}`);
    error.code = data.error;
    error.data = data;
    throw error;
  }
  return data;
}

async function setListingStatus(listingId, status) {
  return apiJson(`/api/listings/${listingId}`, { method: "PATCH", body: JSON.stringify({ status }) });
}

async function showQueueInfo() {
  const info = document.querySelector("#queueInfo");
  try {
    const { counts } = await apiJson(`/api/queue?t=${Date.now()}`);
    const { currentQueueId, currentQueueTitle } = await chrome.storage.local.get(["currentQueueId", "currentQueueTitle"]);
    const { pending } = await apiJson(`/api/pricing/pending?t=${Date.now()}`).catch(() => ({ pending: [] }));
    info.textContent = `Kolejka: ${counts.approved || 0} zatwierdzonych · ${counts.draft || 0} do sprawdzenia · ${counts.generating || 0} AI w trakcie`
      + (pending.length ? `\nCzeka na wycenę z rynku: ${pending.length}` : "")
      + (currentQueueId ? `\nW formularzu: ${currentQueueTitle || currentQueueId}` : "");
  } catch (_error) {
    info.textContent = "Kolejka: brak połączenia z aplikacją (czy app.py działa?)";
  }
}

document.querySelector("#fillNext").addEventListener("click", async () => {
  let claimed = null;
  try {
    const tab = await activeTab();
    if (!isVintedNewItemTab(tab)) {
      throw new Error("Najpierw otwórz formularz dodawania przedmiotu na Vinted (vinted.pl/items/new).");
    }
    const { currentQueueId } = await chrome.storage.local.get("currentQueueId");
    if (currentQueueId) {
      const current = await apiJson(`/api/listings/${currentQueueId}`).catch(() => null);
      if (current?.status === "filled") {
        throw new Error("Poprzedni przedmiot czeka na oznaczenie. Kliknij „Opublikowane” albo „Wróć do kolejki”.");
      }
    }
    statusEl.textContent = "Pobieranie następnego przedmiotu z kolejki...";
    claimed = await apiJson("/api/queue/claim", { method: "POST" });
    await chrome.storage.local.set({ currentQueueId: claimed.id, currentQueueTitle: claimed.title || "" });
    const report = await fillTab(tab, claimed);
    statusEl.textContent = `${claimed.title || "Przedmiot"}\n${report}\nPozostało w kolejce: ${claimed.remaining}\nSprawdź formularz i kliknij „Dodaj” na Vinted.`;
  } catch (error) {
    if (error.code === "queue_empty") {
      statusEl.textContent = "Brak zatwierdzonych przedmiotów. Zatwierdź szkice w panelu: 127.0.0.1:8765/queue";
    } else {
      statusEl.textContent = error.message;
      if (claimed) {
        await setListingStatus(claimed.id, "approved").catch(() => {});
        await chrome.storage.local.remove(["currentQueueId", "currentQueueTitle"]);
        statusEl.textContent += "\nPrzedmiot wrócił do kolejki.";
      }
    }
  } finally {
    showQueueInfo();
  }
});

document.querySelector("#publishedNext").addEventListener("click", async () => {
  try {
    const { currentQueueId } = await chrome.storage.local.get("currentQueueId");
    if (!currentQueueId) throw new Error("Nie ma przedmiotu z kolejki w formularzu.");
    await setListingStatus(currentQueueId, "published");
    await chrome.storage.local.remove(["currentQueueId", "currentQueueTitle"]);
    const tab = await activeTab();
    let origin = "https://www.vinted.pl";
    try {
      const url = new URL(tab?.url || "");
      if (/(^|\.)vinted\.(pl|com)$/.test(url.hostname)) origin = url.origin;
    } catch (_error) {
      // zostaje vinted.pl
    }
    await chrome.tabs.update(tab.id, { url: `${origin}/items/new` });
    statusEl.textContent = "Oznaczono jako opublikowane. Otwieram nowy formularz — gdy się załaduje, kliknij „Wypełnij następny z kolejki”.";
  } catch (error) {
    statusEl.textContent = error.message;
  } finally {
    showQueueInfo();
  }
});

document.querySelector("#backToQueue").addEventListener("click", async () => {
  try {
    const { currentQueueId } = await chrome.storage.local.get("currentQueueId");
    if (!currentQueueId) throw new Error("Nie ma przedmiotu z kolejki w formularzu.");
    await setListingStatus(currentQueueId, "approved");
    await chrome.storage.local.remove(["currentQueueId", "currentQueueTitle"]);
    statusEl.textContent = "Przedmiot wrócił do kolejki jako zatwierdzony.";
  } catch (error) {
    statusEl.textContent = error.message;
  } finally {
    showQueueInfo();
  }
});

document.querySelector("#priceMarket").addEventListener("click", async () => {
  try {
    statusEl.textContent = "Wycena działa w tle (kilka sekund na przedmiot). Możesz zamknąć to okno.";
    const result = await chrome.runtime.sendMessage({ action: "price_from_market" });
    if (!result?.ok) throw new Error(result?.error || "Nie udało się wycenić.");
    statusEl.textContent = result.message;
  } catch (error) {
    statusEl.textContent = error.message;
  } finally {
    showQueueInfo();
  }
});

showQueueInfo();

document.querySelector("#fill").addEventListener("click", async () => {
  try {
    statusEl.textContent = "Pobieranie danych...";
    const listing = await latestListing();
    const tab = await activeTab();
    const report = await fillTab(tab, listing);
    statusEl.textContent = `${report}\nSprawdz formularz przed publikacja.`;
  } catch (error) {
    statusEl.textContent = error.message;
  }
});

document.querySelector("#importWardrobe").addEventListener("click", async () => {
  try {
    statusEl.textContent = "Czytanie widocznych przedmiotow...";
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      files: ["content.js"]
    });
    const [result] = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: () => window.__vintedAssistantExtractWardrobe()
    });
    const items = result.result || [];
    const response = await fetch("http://127.0.0.1:8765/api/wardrobe/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        source_url: tab.url,
        items
      })
    });
    const data = await response.json();
    if (!response.ok) throw new Error(JSON.stringify(data));
    const skipped = data.skipped_sold ? `\nPominieto sprzedane: ${data.skipped_sold}` : "";
    statusEl.textContent = `Zaimportowano aktywne: ${data.imported}${skipped}\nRazem w dashboardzie: ${data.total}`;
  } catch (error) {
    statusEl.textContent = error.message;
  }
});

document.querySelector("#prepareRelist").addEventListener("click", async () => {
  try {
    statusEl.textContent = "Uruchamianie odświeżenia. Możesz zamknąć to okno; proces działa w tle...";
    const result = await chrome.runtime.sendMessage({ action: "prepare_next_relist" });
    if (!result?.ok) throw new Error(result?.error || "Nie udało się przygotować ogłoszenia.");
    statusEl.textContent = result.message;
  } catch (error) {
    statusEl.textContent = error.message;
  }
});

document.querySelector("#deleteRelist").addEventListener("click", async () => {
  if (!window.confirm("Czy nowe ogłoszenie jest już opublikowane i widoczne w tej karcie? Po potwierdzeniu rozszerzenie usunie stare ogłoszenie.")) return;
  try {
    statusEl.textContent = "Sprawdzanie nowego ogłoszenia i otwieranie starego...";
    const result = await chrome.runtime.sendMessage({ action: "delete_published_source" });
    if (!result?.ok) throw new Error(result?.error || "Nie udało się usunąć starego ogłoszenia.");
    statusEl.textContent = result.message;
  } catch (error) {
    statusEl.textContent = error.message;
  }
});

chrome.storage.local.get(["relistProgress", "pricingProgress"]).then(({ relistProgress, pricingProgress }) => {
  const progress = [pricingProgress, relistProgress].filter(Boolean).join("\n\n");
  if (progress) statusEl.textContent = progress;
});
