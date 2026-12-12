# Vinted Listing Assistant

A local tool that turns phone photos of clothes into ready-to-check Vinted listings. I built it because I had hundreds of items to sell and typing each listing by hand took too long.

**Stack:** Python · Flask · Claude API (structured tool output) · Ollama / OpenAI as alternatives · Pillow · rembg · Chrome extension (Manifest V3, JavaScript) · unittest

> 🇵🇱 **Po polsku:** lokalny asystent do wystawiania ubrań na Vinted. Robisz zdjęcia telefonem, AI przygotowuje tytuł, opis, kategorię i cenę na podstawie podobnych ofert, a wtyczka Chrome wkleja to do formularza. Publikację zawsze klikasz sam. Pełna instrukcja: [docs/INSTRUKCJA-PL.md](docs/INSTRUKCJA-PL.md).

---

## How it works

```mermaid
flowchart LR
    A[Phone<br/>scan QR, upload photos] --> B[Flask server<br/>on the PC]
    B --> C[Split batch into items<br/>by time gap + AI]
    C --> D[AI draft<br/>title, description, brand,<br/>size, condition, category]
    D --> E[Category matching<br/>to the real Vinted tree]
    D --> F[Pricing<br/>median of similar offers]
    E --> G[Review queue]
    F --> G
    G --> H[Chrome extension<br/>fills the Vinted form]
    H --> I[User checks<br/>and publishes manually]
```

1. **Upload from phone:** the PC shows a QR code; the phone opens a mobile page and sends photos over the local network.
2. **Batch splitting:** a whole photo session is split into separate items – first by time gaps between photos, then checked by the AI.
3. **Listing draft:** the model reads the photos and notes and returns structured JSON (title, description, brand, size, material, colour, condition, hashtags, search phrase). Claude is called with a JSON schema as a tool, so the output is always valid.
4. **Category matching:** the AI's suggested category is matched to the real Vinted category tree (text normalisation, word stems, fallback to the AI choosing between candidates).
5. **Pricing:** the extension searches Vinted for the item's search phrase in the user's own browser and sends back similar active offers; the app filters them by brand and keywords and proposes the **median** price with an interquartile range (25th–75th percentile). With fewer than 5 matches the confidence is marked as low. Claude can refine the price using the same comparables.
6. **Photo tools:** safe auto-corrections (brightness, contrast, white balance, sharpness) and optional white background with a local rembg model – the item itself is never retouched.
7. **Review queue & extension:** a dashboard lists drafts with status; the Chrome extension pastes the selected draft into the Vinted form. **Nothing is published automatically** – the user checks and clicks publish.
8. **Relisting:** a queue for re-posting unsold items with their original photos.

## What it shows

- Process automation of a repetitive business task, with a human in the loop.
- Working with an LLM API in production style: structured outputs, error handling, background worker queue, fallbacks when no AI is available.
- Simple, explainable statistics for pricing (median, quartiles, sample-size based confidence) instead of a black-box number.
- **53 automated tests** (`tests/`) for the queue, batch splitting, pricing and relisting logic, with the AI calls mocked.

## Run locally (Windows)

```powershell
py -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
Copy-Item .env.example .env   # set AI_PROVIDER=claude and ANTHROPIC_API_KEY
.\.venv\Scripts\python app.py # panel: http://127.0.0.1:8765
python -m unittest discover tests
```

Load the `extension/` folder in Chrome via *Extensions → Developer mode → Load unpacked*.

The Vinted category tree (`vinted_catalogs.json`) is exported locally from the sell form and is not included; without it the app keeps the AI's category as text.

## Notes

Personal tool, not affiliated with Vinted. It does not bypass any site protections and never publishes on its own. Built with AI pair-programming; the workflow, requirements and testing are my own.
