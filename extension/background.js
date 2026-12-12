const API = "http://127.0.0.1:8765";

function wait(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function setProgress(message, jobId = "") {
  const values = { relistProgress: message };
  if (jobId) values.lastRelistJobId = jobId;
  await chrome.storage.local.set(values);
}

async function fetchJson(path, options = {}) {
  const response = await fetch(`${API}${path}`, options);
  let data = {};
  try {
    data = await response.json();
  } catch (_error) {
    data = {};
  }
  if (!response.ok) throw new Error(data.details || data.error || `HTTP ${response.status}`);
  return data;
}

async function waitForStableTab(tabId, options = {}) {
  const timeoutMs = options.timeoutMs || 60000;
  const expectedPath = options.expectedPath || "";
  const startedAt = Date.now();
  let lastUrl = "";
  let stableSince = 0;

  while (Date.now() - startedAt < timeoutMs) {
    let tab;
    try {
      tab = await chrome.tabs.get(tabId);
    } catch (_error) {
      throw new Error("Karta Vinted została zamknięta.");
    }

    const url = tab.url || tab.pendingUrl || "";
    const pathMatches = !expectedPath || url.includes(expectedPath);
    if (tab.status === "complete" && pathMatches && url === lastUrl) {
      if (!stableSince) stableSince = Date.now();
      if (Date.now() - stableSince >= 1400) return tab;
    } else {
      stableSince = 0;
    }
    lastUrl = url;
    await wait(250);
  }

  throw new Error("Strona Vinted nie zakończyła ładowania.");
}

function isTransientFrameError(error) {
  const message = `${error?.message || error}`;
  return /frame with id .* was removed|the frame was removed|cannot access contents|no frame with id|cannot find frame|receiving end does not exist/i.test(message);
}

async function injectContent(tabId) {
  await chrome.scripting.executeScript({ target: { tabId }, files: ["content.js"] });
}

async function runOnStableTab(tabId, functionToRun, args = [], options = {}) {
  const attempts = options.attempts || 6;
  let lastError;

  for (let attempt = 1; attempt <= attempts; attempt += 1) {
    await waitForStableTab(tabId, options);
    try {
      await injectContent(tabId);
      const [result] = await chrome.scripting.executeScript({
        target: { tabId },
        func: functionToRun,
        args,
      });
      return result?.result;
    } catch (error) {
      lastError = error;
      if (!isTransientFrameError(error) || attempt === attempts) throw error;
      await wait(500 * attempt);
    }
  }

  throw lastError || new Error("Nie udało się uruchomić skryptu na stronie Vinted.");
}

async function extractListingFromTab(tabId, job) {
  let extracted = null;
  for (let attempt = 1; attempt <= 8; attempt += 1) {
    extracted = await runOnStableTab(
      tabId,
      () => window.__vintedAssistantExtractListing(),
      [],
      { expectedPath: `/items/${job.source.id || ""}`, timeoutMs: 60000 },
    );
    if (extracted?.title && extracted?.description && extracted?.photos?.length) return extracted;
    await setProgress(`2/4 Czekam na dane ogłoszenia (próba ${attempt}/8)...`, job.id);
    await wait(750);
  }
  return extracted;
}

async function uploadPhotosWithDebugger(tabId, paths) {
  if (!paths?.length) return "Zdjęcia: brak";
  const target = { tabId };
  let attached = false;
  try {
    await chrome.debugger.attach(target, "1.3");
    attached = true;
    await chrome.debugger.sendCommand(target, "Runtime.evaluate", {
      expression: `(() => {
        const controls = [...document.querySelectorAll('button, label, div')];
        const upload = controls.find((el) => /dodaj zdj|upusc pliki|upuść pliki/i.test(el.innerText || ''));
        if (upload) upload.click();
      })()`,
      awaitPromise: false,
    });
    await wait(350);
    const documentResult = await chrome.debugger.sendCommand(target, "DOM.getDocument", { depth: -1, pierce: true });
    const nodes = await chrome.debugger.sendCommand(target, "DOM.querySelectorAll", {
      nodeId: documentResult.root.nodeId,
      selector: 'input[type="file"]',
    });
    if (!nodes.nodeIds.length) throw new Error("Nie znaleziono pola dodawania zdjęć na Vinted.");
    const indexResult = await chrome.debugger.sendCommand(target, "Runtime.evaluate", {
      expression: `(() => {
        const inputs = [...document.querySelectorAll('input[type="file"]')];
        return inputs.map((input, index) => {
          const accept = (input.accept || '').toLowerCase();
          let score = input.multiple ? 3 : 0;
          if (accept.includes('image') || accept.includes('jpg') || accept.includes('png')) score += 5;
          return { index, score };
        }).sort((a, b) => b.score - a.score)[0]?.index ?? 0;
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
        input?.dispatchEvent(new Event('input', { bubbles: true, composed: true }));
        input?.dispatchEvent(new Event('change', { bubbles: true, composed: true }));
      })()`,
      awaitPromise: false,
    });
    return `Zdjęcia: wysłano ${paths.length}/${paths.length}`;
  } finally {
    if (attached) {
      try {
        await chrome.debugger.detach(target);
      } catch (_error) {
        // The tab may already have detached during navigation.
      }
    }
  }
}

async function prepareNextRelist() {
  const job = await fetchJson("/api/relist/next");
  await setProgress("1/4 Otwieranie starego ogłoszenia...", job.id);
  const tab = await chrome.tabs.create({ url: job.source.url, active: true });
  try {
    await setProgress("2/4 Odczytywanie danych i zdjęć...", job.id);
    const extracted = await extractListingFromTab(tab.id, job);
    if (!extracted?.title || !extracted?.description || !extracted?.photos?.length) {
      throw new Error("Nie udało się odczytać tytułu, opisu lub zdjęć starego ogłoszenia.");
    }
    await setProgress(`3/4 Pobieranie ${extracted.photos.length} zdjęć...`, job.id);
    const captured = await fetchJson(`/api/relist/capture/${encodeURIComponent(job.id)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(extracted),
    });
    const origin = new URL(job.source.url).origin;
    await chrome.tabs.update(tab.id, { url: `${origin}/items/new`, active: true });
    await setProgress("4/4 Wypełnianie formularza i wysyłanie zdjęć...", job.id);
    const fillResult = await runOnStableTab(
      tab.id,
      (payload) => window.__vintedAssistantFill(payload),
      [captured.listing],
      { expectedPath: "/items/new", timeoutMs: 60000 },
    );
    const photoResult = await uploadPhotosWithDebugger(tab.id, captured.listing.photo_paths || []);
    const message = `${fillResult || "Pola: gotowe"}. ${photoResult}. Sprawdź formularz i opublikuj ręcznie.`;
    await setProgress(message, job.id);
    return { ok: true, message, jobId: job.id };
  } catch (error) {
    await fetchJson(`/api/relist/job/${encodeURIComponent(job.id)}/error`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ error: error.message }),
    }).catch(() => {});
    await setProgress(`Błąd: ${error.message}`, job.id);
    throw error;
  }
}

async function deletePublishedSource() {
  const stored = await chrome.storage.local.get("lastRelistJobId");
  const jobId = stored.lastRelistJobId;
  if (!jobId) throw new Error("Brak ostatniego przygotowanego odświeżenia.");
  const queue = await fetchJson("/api/relist/queue");
  const job = queue.jobs.find((candidate) => candidate.id === jobId);
  if (!job) throw new Error("Nie znaleziono zadania w kolejce.");
  const [activeTab] = await chrome.tabs.query({ active: true, currentWindow: true });
  const currentUrl = `${activeTab?.url || ""}`.split("?")[0].replace(/\/$/, "");
  if (!/https:\/\/[^/]*vinted\.(pl|com)\/items\/\d+/i.test(currentUrl) || currentUrl === job.source.url) {
    throw new Error("Najpierw opublikuj nowe ogłoszenie i pozostaw otwartą jego stronę.");
  }
  await fetchJson(`/api/relist/job/${encodeURIComponent(job.id)}/published`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ new_url: currentUrl }),
  });
  await setProgress("Nowe ogłoszenie potwierdzone. Otwieranie starego...", job.id);
  const oldTab = await chrome.tabs.create({ url: job.source.url, active: true });
  const oldId = job.source.id || job.source.url.match(/\/items\/(\d+)/)?.[1];
  const deleteResult = await runOnStableTab(
    oldTab.id,
    (expectedId) => window.__vintedAssistantDeleteListing(expectedId),
    [oldId],
    { expectedPath: `/items/${oldId}`, timeoutMs: 60000 },
  );
  if (!deleteResult?.ok) {
    const reason = deleteResult?.reason || "Nie udało się usunąć starego ogłoszenia.";
    await setProgress(reason, job.id);
    throw new Error(reason);
  }
  await fetchJson(`/api/relist/job/${encodeURIComponent(job.id)}/source-deleted`, { method: "POST" });
  await chrome.storage.local.remove("lastRelistJobId");
  const message = "Gotowe: nowe ogłoszenie działa, a stare zostało usunięte.";
  await setProgress(message);
  return { ok: true, message };
}

const PRICING_BATCH_LIMIT = 25;
let pricingRunning = false;

async function setPricingProgress(message) {
  await chrome.storage.local.set({ pricingProgress: message });
}

async function priceFromMarket() {
  if (pricingRunning) return { ok: true, message: "Wycena już trwa w tle." };
  pricingRunning = true;
  let tab = null;
  try {
    const { pending } = await fetchJson("/api/pricing/pending");
    if (!pending?.length) {
      const message = "Brak przedmiotów czekających na wycenę.";
      await setPricingProgress(message);
      return { ok: true, message };
    }
    const batch = pending.slice(0, PRICING_BATCH_LIMIT);
    const origin = "https://www.vinted.pl";
    tab = await chrome.tabs.create({ url: `${origin}/`, active: false });
    let priced = 0;
    let empty = 0;
    let emptyInRow = 0;
    let stoppedEarly = false;

    for (const [index, item] of batch.entries()) {
      await setPricingProgress(`Wycena ${index + 1}/${batch.length}: szukam „${item.search_query}”...`);
      const searchUrl = `${origin}/catalog?search_text=${encodeURIComponent(item.search_query)}&order=relevance`;
      let items = [];
      try {
        await chrome.tabs.update(tab.id, { url: searchUrl });
        await wait(800);
        items = await runOnStableTab(
          tab.id,
          () => window.__vintedAssistantExtractSearch(),
          [],
          { expectedPath: "/catalog", timeoutMs: 45000 },
        ) || [];
      } catch (_error) {
        items = [];
      }
      await fetchJson(`/api/listings/${item.id}/comparables`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ search_url: searchUrl, items }),
      });
      if (items.length) {
        priced += 1;
        emptyInRow = 0;
      } else {
        empty += 1;
        emptyInRow += 1;
      }
      if (emptyInRow >= 3) {
        stoppedEarly = true;
        break;
      }
      // Spokojne tempo, zeby nie obciazac Vinted seriami zapytan.
      if (index < batch.length - 1) await wait(4000 + Math.random() * 4000);
    }

    let message = `Wycena: zebrano oferty dla ${priced} przedm.`;
    if (empty) message += `, bez wyników: ${empty}`;
    if (pending.length > batch.length) message += `. Zostało ${pending.length - batch.length} – kliknij ponownie później.`;
    if (stoppedEarly) message += "\nZatrzymano: 3 wyszukiwania z rzędu bez wyników. Otwórz vinted.pl i sprawdź, czy nie wymaga weryfikacji.";
    message += "\nCeny pojawią się w kolejce po analizie AI.";
    await setPricingProgress(message);
    return { ok: true, message };
  } finally {
    pricingRunning = false;
    if (tab) chrome.tabs.remove(tab.id).catch(() => {});
  }
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  const operation = message?.action === "prepare_next_relist"
    ? prepareNextRelist()
    : message?.action === "delete_published_source"
      ? deletePublishedSource()
      : message?.action === "price_from_market"
        ? priceFromMarket()
        : null;
  if (!operation) return false;
  operation.then(sendResponse).catch((error) => sendResponse({ ok: false, error: error.message }));
  return true;
});
