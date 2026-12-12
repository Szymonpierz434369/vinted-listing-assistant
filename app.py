import base64
import json
import os
import re
import socket
import subprocess
import threading
import time
import queue
import uuid
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from urllib.parse import urlparse
from zipfile import ZIP_DEFLATED, ZipFile

import qrcode
import requests
from dotenv import load_dotenv
from flask import Flask, jsonify, make_response, redirect, render_template, request, send_file, send_from_directory, url_for
from PIL import Image, ImageOps
from werkzeug.utils import secure_filename

import catalogs
import photo_tools


load_dotenv()

ROOT = Path(__file__).resolve().parent
UPLOAD_DIR = ROOT / "data" / "uploads"
OPTIMIZED_DIR = ROOT / "data" / "optimized"
LISTING_DIR = ROOT / "data" / "listings"
LISTING_CLEAR_FILE = LISTING_DIR / ".cleared"
WARDROBE_FILE = ROOT / "data" / "wardrobe.json"
RELIST_FILE = ROOT / "data" / "relist_queue.json"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
OPTIMIZED_DIR.mkdir(parents=True, exist_ok=True)
LISTING_DIR.mkdir(parents=True, exist_ok=True)

APP_HOST = os.getenv("APP_HOST", "0.0.0.0")
APP_PORT = int(os.getenv("APP_PORT", "8765"))
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
AI_PROVIDER = os.getenv("AI_PROVIDER", "ollama").strip().lower()
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen3-vl:4b-instruct")
OLLAMA_EXE = os.getenv("OLLAMA_EXE", r"D:\Ollama\ollama.exe")
SESSION_TOKEN = os.getenv("APP_TOKEN") or uuid.uuid4().hex[:10]
VINTED_MAX_IMAGE_BYTES = 8_800_000
RELIST_MAX_PHOTOS = 20
RELIST_MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024
VINTED_CONDITIONS = ["Nowy z metką", "Nowy bez metki", "Bardzo dobry", "Dobry", "Zadowalający"]
QUEUE_STATUSES = ["generating", "draft", "approved", "filled", "published", "rejected"]
ACTIVE_QUEUE_STATUSES = {"generating", "draft", "approved", "filled"}
EDITABLE_LISTING_FIELDS = ["title", "description", "category", "brand", "size", "condition", "color", "material", "notes"]
ITEM_FIELDS_PROMPT = (
    "Dodatkowo ustal pola formularza Vinted: "
    "category_path - pelna sciezka kategorii Vinted od najwyzszego poziomu, np. "
    "['Mężczyźni', 'Obuwie', 'Sneakersy, trampki i tenisówki'] albo ['Kobiety', 'Ubrania', 'Swetry i bluzy', 'Bluzy z kapturem']; "
    "category - ostatni element tej sciezki; "
    "size - rozmiar odczytany z metki lub notatki (np. M, 44, W32 L32), pusty tekst jesli go nie widac; "
    "material - glowny material z metki lub notatki, pusty tekst jesli nieznany; "
    "condition - dokladnie jedna z wartosci: Nowy z metką, Nowy bez metki, Bardzo dobry, Dobry, Zadowalający. "
    "Jesli widac wady, wybierz nizszy stan i opisz wady w opisie. "
    "color - 1 lub 2 glowne kolory oddzielone przecinkiem, wylacznie z listy Vinted: Czarny, Szary, Biały, Kremowy, Beżowy, "
    "Morelowy, Pomarańczowy, Koralowy, Czerwony, Burgundowy, Różowy, Pudrowy róż, Fioletowy, Liliowy, Jasnoniebieski, Niebieski, "
    "Granatowy, Turkus, Miętowy, Zielony, Ciemnozielony, Khaki, Brązowy, Musztardowy, Żółty, Srebrny, Złoty, Wielobarwny, Przezroczysty. "
    "material - 1-2 materialy oddzielone przecinkiem, wylacznie z listy Vinted (np. Bawełna, Poliester, Wełna, Len, Jeans, Skóra, "
    "Skóra ekologiczna, Zamsz, Nylon, Wiskoza, Akryl, Elastan, Kaszmir, Merino, Jedwab, Sztruks, Polar, Satyna, Siatka, Welur); "
    "pusty tekst, jesli nie widac metki ani notatki. "
    "search_query - krotka fraza (2-5 slow) do wyszukiwarki Vinted, ktora znajdzie ten sam lub bardzo podobny przedmiot: "
    "marka + model lub typ rzeczy (+ rozmiar tylko przy butach), bez przymiotnikow i bez hashtagow, np. 'Nike Dunk Low 44' albo 'Carhartt beanie'. "
)
ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")
ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
PRICING_MAX_COMPARABLES = 40


app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 150 * 1024 * 1024


@app.after_request
def add_local_cors_headers(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, PATCH, DELETE, OPTIONS"
    return response


def local_ip():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def public_base_url():
    return f"http://{local_ip()}:{APP_PORT}"


def allowed_image(filename):
    return Path(filename).suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".gif"}


def encode_image(path):
    mime = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".gif": "image/gif",
    }.get(path.suffix.lower(), "image/jpeg")
    return f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode('ascii')}"


def encode_image_for_ollama(path, max_side=896):
    with Image.open(path) as image:
        image = ImageOps.exif_transpose(image)
        if image.mode != "RGB":
            image = image.convert("RGB")
        image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buffer = BytesIO()
        image.save(buffer, "JPEG", quality=82, optimize=True)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def optimized_photo_path(photo_url):
    relative = photo_url.removeprefix("/uploads/")
    source = UPLOAD_DIR / relative
    target = OPTIMIZED_DIR / Path(relative).with_suffix(".jpg")
    if not source.exists():
        return None
    if target.exists() and target.stat().st_mtime >= source.stat().st_mtime and target.stat().st_size <= VINTED_MAX_IMAGE_BYTES:
        return target

    target.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(source) as image:
        image = ImageOps.exif_transpose(image)
        if image.mode not in {"RGB", "L"}:
            image = image.convert("RGB")
        elif image.mode == "L":
            image = image.convert("RGB")

        max_side = 2200
        quality = 88
        while True:
            working = image.copy()
            working.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            working.save(target, "JPEG", quality=quality, optimize=True, progressive=True)
            if target.stat().st_size <= VINTED_MAX_IMAGE_BYTES or (max_side <= 1400 and quality <= 68):
                break
            if quality > 72:
                quality -= 8
            else:
                max_side -= 300
                quality = 84
    return target


def listing_for_client(listing):
    client_listing = dict(listing)
    optimized_photos = []
    optimized_photo_paths = []
    for photo in listing.get("photos", []):
        path = optimized_photo_path(photo)
        if path:
            relative = path.relative_to(OPTIMIZED_DIR).as_posix()
            optimized_photos.append(f"/optimized/{relative}")
            optimized_photo_paths.append(str(path.resolve()))
    if optimized_photos:
        client_listing["original_photos"] = listing.get("photos", [])
        client_listing["photos"] = optimized_photos
        client_listing["photo_paths"] = optimized_photo_paths
    client_listing["photo_edits"] = []
    for photo in listing.get("photos", []):
        name = photo.rsplit("/", 1)[-1]
        folder = photo.rsplit("/", 1)[0]
        client_listing["photo_edits"].append({
            **photo_tools.edit_flags(name),
            "original": f"{folder}/{photo_tools.original_name(name)}",
        })
    return client_listing


def extract_response_text(payload):
    if payload.get("output_text"):
        return payload["output_text"]

    parts = []
    for item in payload.get("output", []):
        for content in item.get("content", []):
            if content.get("type") in {"output_text", "text"} and content.get("text"):
                parts.append(content["text"])
    return "\n".join(parts).strip()


def note_title(notes):
    clean_notes = notes.strip()
    if not clean_notes:
        return "Przedmiot z Vinted"
    first_line = clean_notes.splitlines()[0]
    first_part = re.split(r"[,.]", first_line)[0].strip()
    return first_part[:60] or "Przedmiot z Vinted"


def measurement_lines(notes):
    clean_notes = notes.strip()
    if not clean_notes:
        return []

    candidates = []
    lowered = clean_notes.lower()
    if "wymiar" in lowered:
        after = re.split(r"wymiary?:?", clean_notes, flags=re.IGNORECASE, maxsplit=1)
        if len(after) > 1:
            candidates = re.split(r"[,;\n]+", after[1])

    if not candidates:
        candidates = [
            part
            for part in re.split(r"[,;\n]+", clean_notes)
            if re.search(r"\b\d{2,3}\s*(cm)?\b", part, flags=re.IGNORECASE)
        ]

    lines = []
    for candidate in candidates:
        text = candidate.strip(" .:-")
        if not text:
            continue
        if re.search(r"\b\d{2,3}\b", text) and "cm" not in text.lower():
            text = f"{text} cm"
        lines.append(text[0].upper() + text[1:])
    return lines[:5]


def listing_summary_notes(notes):
    clean_notes = notes.strip()
    if not clean_notes:
        return "przedmiot ze zdjec"

    without_measurements = re.split(r"wymiary?:?", clean_notes, flags=re.IGNORECASE, maxsplit=1)[0]
    parts = []
    for part in re.split(r"[,;\n]+", without_measurements):
        text = part.strip(" .:-")
        if not text:
            continue
        if re.search(r"(dlugosc|długość|szerokosc|szerokość|rekaw|rękaw|pach)", text, flags=re.IGNORECASE):
            continue
        parts.append(text)
    return ", ".join(parts) or note_title(notes).lower()


def normalize_hashtag(tag):
    text = str(tag or "").strip().lower()
    text = text.replace("#", "")
    text = re.sub(r"\s+", "", text)
    text = re.sub(r"[^0-9a-ząćęłńóśźż_-]", "", text)
    return f"#{text}" if text else ""


def smart_fallback_hashtags(notes):
    text = notes.lower()
    tags = ["vinted", "sprzedam", "vintage", "y2k", "streetwear", "secondhand", "unisex"]
    rules = {
        "nike": ["nike", "swoosh", "sportowa", "sportswear", "oldschool", "90s", "00s"],
        "adidas": ["adidas", "trefoil", "sportowa", "sportswear", "tracktop", "oldschool"],
        "carhartt": ["carhartt", "workwear", "gorpcore", "skate", "streetwear"],
        "zara": ["zara", "casual", "minimal"],
        "kurtka": ["kurtka", "jacket", "outerwear", "streetwear"],
        "bomber": ["bomberka", "bomberjacket", "streetwear"],
        "czapka": ["czapka", "beanie", "winter", "accessories"],
        "bluza": ["bluza", "hoodie", "sweatshirt"],
        "dres": ["dres", "trackjacket", "tracksuit"],
        "vintage": ["vintage", "retro", "archive"],
        "y2k": ["y2k", "00s", "mcbling"],
        "retro": ["retro", "oldschool"],
        "skate": ["skate", "streetwear"],
        "workwear": ["workwear", "utility"],
        "gorpcore": ["gorpcore", "outdoor"],
        "szary": ["szary", "grey"],
        "czarny": ["czarny", "black"],
        "biały": ["bialy", "white"],
    }
    for keyword, keyword_tags in rules.items():
        if re.search(rf"(?<![0-9a-ząćęłńóśźż]){re.escape(keyword)}(?![0-9a-ząćęłńóśźż])", text):
            tags.extend(keyword_tags)
    tags.extend(["style", "fashion", "outfit", "drop", "rare", "classic"])
    return list(dict.fromkeys(tags))[:25]


def ensure_hashtags_at_end(listing):
    raw_tags = listing.get("hashtags") or []
    tags = [normalize_hashtag(tag) for tag in raw_tags]
    tags = [tag for tag in dict.fromkeys(tags) if len(tag) > 1]
    fallback_tags = [normalize_hashtag(tag) for tag in smart_fallback_hashtags(listing.get("notes", ""))]
    if len(tags) < 18:
        tags = list(dict.fromkeys([*tags, *fallback_tags]))
    tags = tags[:25]

    description = str(listing.get("description") or "").strip()
    description_without_old_tags = re.sub(r"\n?\s*(#[^\s#]+(?:\s+#[^\s#]+)*)\s*$", "", description).strip()
    if tags:
        listing["description"] = f"{description_without_old_tags}\n\n{' '.join(tags)}".strip()
        listing["hashtags"] = [tag.removeprefix("#") for tag in tags]
    else:
        listing["description"] = description_without_old_tags
        listing["hashtags"] = []
    return listing


def wardrobe_price_comparables(notes, limit=8):
    query_words = set(re.findall(r"[0-9a-ząćęłńóśźż]{3,}", str(notes or "").lower()))
    if not query_words:
        return []
    candidates = []
    for item in load_wardrobe().get("items", []):
        if item_is_sold(item):
            continue
        try:
            price = float(item.get("price"))
        except (TypeError, ValueError):
            continue
        if price <= 0:
            continue
        title = str(item.get("title") or "").strip()
        title_words = set(re.findall(r"[0-9a-ząćęłńóśźż]{3,}", title.lower()))
        score = len(query_words & title_words)
        candidates.append((score, title, round(price, 2)))

    candidates.sort(key=lambda row: (row[0], row[2]), reverse=True)
    matching = [row for row in candidates if row[0] > 0]
    selected = matching[:limit] if matching else candidates[: min(4, limit)]
    return [{"title": title, "price": price} for _, title, price in selected]


def fallback_price_estimate(notes):
    comparables = wardrobe_price_comparables(notes)
    prices = sorted(item["price"] for item in comparables)
    if prices:
        middle = len(prices) // 2
        estimate = prices[middle] if len(prices) % 2 else (prices[middle - 1] + prices[middle]) / 2
        basis = "Podobne aktywne przedmioty z dashboardu"
        reason = f"Mediana cen {len(prices)} najbardziej zbliżonych aktywnych przedmiotów zapisanych w dashboardzie."
        confidence = "medium"
    else:
        text = str(notes or "").lower()
        defaults = [
            (("kurtka", "bomber", "płaszcz", "plaszcz"), 85),
            (("bluza", "hoodie"), 65),
            (("spodnie", "jeans", "dres"), 60),
            (("czapka", "beanie"), 45),
            (("koszula", "polo"), 50),
            (("koszulka", "t-shirt", "tshirt"), 40),
        ]
        estimate = next((price for words, price in defaults if any(word in text for word in words)), 50)
        basis = "Wstępna wycena ze zdjęć i notatek"
        reason = "Orientacyjna cena kategorii; brak wystarczających porównań cenowych w dashboardzie."
        confidence = "low"

    estimate = max(5, round(estimate / 5) * 5)
    return {
        "suggested_price": estimate,
        "price_min": max(5, round((estimate * 0.8) / 5) * 5),
        "price_max": max(10, round((estimate * 1.2) / 5) * 5),
        "price_currency": "PLN",
        "price_reason": reason,
        "price_basis": basis,
        "price_confidence": confidence,
    }


def fallback_sales_copy(notes):
    text = str(notes or "").lower()
    rules = [
        (("spodnie", "jeans", "jeansy"), [
            "Szeroki krój dobrze układa się na sylwetce i pasuje zarówno do prostych, codziennych zestawów, jak i bardziej eleganckich stylizacji.",
            "To uniwersalna baza do stylizacji z koszulą, krótkim topem albo luźną bluzą, zależnie od efektu, jaki chcesz uzyskać.",
            "Fason pozwala zbudować wygodny outfit z wyraźną linią nogawki i dobrze wygląda z obuwiem sportowym lub bardziej klasycznym.",
        ]),
        (("kurtka", "bomber", "płaszcz", "plaszcz"), [
            "Charakterystyczna warstwa wierzchnia, która dobrze domyka prosty outfit i sprawdzi się w przejściowych stylizacjach.",
            "Krój łatwo połączyć z jeansami, spodniami cargo albo dresem, zależnie od preferowanego stylu.",
            "Praktyczny element garderoby na chłodniejsze dni, z wyrazistym fasonem widocznym na zdjęciach.",
        ]),
        (("bluza", "hoodie"), [
            "Wygodna baza do codziennych zestawów, którą można nosić samodzielnie albo warstwowo pod kurtką.",
            "Swobodny charakter dobrze pasuje do jeansów, spodni cargo oraz sportowego obuwia.",
            "Uniwersalny element garderoby na luźniejsze stylizacje i chłodniejsze dni.",
        ]),
        (("koszulka", "t-shirt", "tshirt"), [
            "Dobry element bazowy do jeansów, szortów lub stylizacji warstwowych pod koszulę i kurtkę.",
            "Łatwy do zestawienia fason, który sprawdzi się w wielu codziennych stylizacjach.",
            "Prosta baza garderoby, której charakter najlepiej pokazują załączone zdjęcia.",
        ]),
        (("koszula", "polo"), [
            "Można ją zestawić zarówno bardziej klasycznie, jak i przełamać luźnymi spodniami oraz sportowym obuwiem.",
            "Uniwersalny fason sprawdzi się w codziennych i nieco bardziej uporządkowanych stylizacjach.",
            "Dobry wybór do noszenia samodzielnie albo jako lekkiej warstwy na koszulkę.",
        ]),
        (("czapka", "beanie"), [
            "Praktyczny dodatek, który może uzupełnić codzienny zestaw i nadać mu bardziej wyrazisty charakter.",
            "Łatwo połączyć ją z kurtką, bluzą i luźniejszymi stylizacjami na chłodniejsze dni.",
            "Niewielki dodatek, który dobrze domyka cały outfit i jest prosty do zestawienia z innymi kolorami.",
        ]),
    ]
    generic = [
        "Uniwersalny element garderoby, który łatwo dopasować do rzeczy już znajdujących się w szafie.",
        "Fason i szczegóły najlepiej widać na zdjęciach; przedmiot sprawdzi się w wielu codziennych zestawach.",
        "Dobra baza do stworzenia prostego outfitu, a jednocześnie ciekawy akcent całej stylizacji.",
    ]
    variants = next((copies for words, copies in rules if any(word in text for word in words)), generic)
    variant_index = sum(ord(char) for char in text) % len(variants)
    copy = variants[variant_index]

    details = []
    if any(word in text for word in ("baggy", "szerok", "oversize", "luźn", "luzn")):
        details.append("Luźniejsza linia daje swobodę i dobrze wpisuje się w obecne fasony.")
    if any(word in text for word in ("garnitur", "elegan", "formal")):
        details.append("Można go nosić klasycznie albo przełamać bardziej casualowymi dodatkami.")
    elif any(word in text for word in ("vintage", "y2k", "retro", "2000", "2005")):
        details.append("Ma wyraźny charakter retro, który dobrze uzupełni stylizacje inspirowane starszymi kolekcjami.")
    elif any(word in text for word in ("sport", "dres", "nike", "adidas")):
        details.append("Sportowy charakter ułatwia połączenie z wygodnymi, codziennymi zestawami.")

    return " ".join([copy, *details])


def fallback_listing(notes):
    clean_notes = listing_summary_notes(notes)
    measurements = measurement_lines(notes)
    hashtags = smart_fallback_hashtags(notes)
    hashtag_block = " ".join(normalize_hashtag(tag) for tag in hashtags)
    measurement_block = ""
    if measurements:
        measurement_block = "\n\n📏 Wymiary (mierzone na plasko):\n" + "\n".join(f"• {line}" for line in measurements)

    return {
        "title": note_title(notes),
        "description": (
            f"Na sprzedaż {clean_notes}. {fallback_sales_copy(notes)} "
            "Dokładny stan i wszystkie detale są widoczne na zdjęciach."
            f"{measurement_block}\n\n"
            "📦 Wysyłam jak najszybciej. Polecam!\n\n"
            f"{hashtag_block}"
        ),
        "category": "",
        "brand": "",
        "condition": "",
        "color": "",
        "hashtags": hashtags,
        "confidence": "fallback_without_openai_key",
        **fallback_price_estimate(notes),
    }


def generate_openai_listing(image_paths, notes):
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        return fallback_listing(notes)

    comparables = wardrobe_price_comparables(notes)
    comparable_text = json.dumps(comparables, ensure_ascii=False) if comparables else "brak"
    content = [
        {
            "type": "input_text",
            "text": (
                "Na podstawie zdjec i notatek przygotuj mocne ogloszenie na Vinted po polsku w stylu vintage/Y2K/streetwear seller. "
                "Tytul ma byc dluzszy i SEO pod Vinted, podobny do: "
                "'Carhartt Czapka Zimowa Beanie Szara Watch Cap Workwear Y2K Skate Gorpcore Streetwear'. "
                "Buduj tytul z: marka, typ rzeczy, kolor, rozmiar, najwazniejszy styl/era, zastosowanie i 2-4 slowa kluczowe. "
                "Nie przekraczaj 110 znakow i nie uzywaj hashtagow w tytule. "
                "Opis ma miec taki uklad: 1) rozbudowany, naturalny akapit zaczynajacy sie od 'Na sprzedaz', "
                "z marka, typem rzeczy, stylem, kolorami, detalami, stanem, vibe i pomyslem do stylizacji; "
                "2) drugi krotki akapit z dodatkowymi atutami: material, logo, kroj, sezon, workwear/streetwear/sport/casual, jesli pasuje; "
                "3) sekcja 'Wymiary (mierzone na plasko):' "
                "z punktami tylko wtedy, gdy wymiary sa podane w notatkach; "
                "4) krotka linia o wysylce, np. 'Wysylam jak najszybciej. Polecam!'; "
                "5) duzy blok hashtagow na koncu opisu. Uzywaj emotikonow 📏 i 📦, ale bez przesady. "
                "Hashtagi dobierz do konkretnego przedmiotu: marka, typ ubrania, styl, kolor, sport/streetwear, era, "
                "widoczne logo albo model, material, sezon, grupa docelowa i estetyki typu workwear, gorpcore, skate, archive, 90s, 00s. "
                "Zwroc 18-25 hashtagow, bez spacji, bez polskich znakow jesli brzmia nienaturalnie. "
                "Mieszaj polskie i angielskie tagi, np. #czapkazimowa #beanie #workwear #y2k #streetwear. "
                "Nie dawaj losowych marek ani hashtagow niezwiązanych ze zdjeciem. Nie dodawaj marek, ktorych nie widac lub nie ma w notatkach. "
                "Ton: naturalny, konkretny, sprzedazowy, podobny do opisow second-hand/vintage, ale bez przesady i bez obiecywania idealnego stanu bez podstaw. "
                "Nie zgaduj marki, rozmiaru, wymiarow ani stanu, jesli nie sa widoczne albo podane. "
                "Jesli brakuje wymiarow, nie tworz pustej sekcji wymiarow. "
                "Oszacuj też realistyczna cene wystawienia w PLN na podstawie widocznego przedmiotu, marki, stanu, rozmiaru, "
                "materialu i atrakcyjnosci modelu. suggested_price ma byc cena startowa pozostawiajaca niewielkie miejsce na negocjacje, "
                "price_min cena do szybkiej sprzedazy, a price_max rozsadna gorna granica. Zaokraglaj ceny do 5 PLN. "
                "Nie twierdz, ze znalazles konkretna oferte lub cene sklepowa, jezeli nie ma jej w przekazanych porownaniach. "
                "W price_reason krotko uzasadnij wycene, a w price_basis podaj wykorzystane dane. "
                f"Aktywne porownania cenowe zapisane w dashboardzie: {comparable_text}. "
                + ITEM_FIELDS_PROMPT +
                "Zwracaj tylko JSON z polami: title, description, category, category_path, size, material, search_query, brand, "
                "condition, color, hashtags, confidence, suggested_price, price_min, price_max, price_currency, "
                "price_reason, price_basis, price_confidence. Notatki sprzedawcy: "
                f"{notes or 'brak'}"
            ),
        }
    ]

    for path in image_paths[:8]:
        content.append({"type": "input_image", "image_url": encode_image(path)})

    listing_schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "title": {"type": "string", "maxLength": 110},
            "description": {"type": "string", "maxLength": 1400},
            "category": {"type": "string", "maxLength": 80},
            "category_path": {"type": "array", "items": {"type": "string", "maxLength": 80}, "maxItems": 6},
            "size": {"type": "string", "maxLength": 40},
            "material": {"type": "string", "maxLength": 60},
            "search_query": {"type": "string", "maxLength": 80},
            "brand": {"type": "string", "maxLength": 60},
            "condition": {"type": "string", "enum": VINTED_CONDITIONS},
            "color": {"type": "string", "maxLength": 60},
            "hashtags": {"type": "array", "minItems": 18, "maxItems": 25, "items": {"type": "string", "maxLength": 35}},
            "confidence": {"type": "string", "maxLength": 30},
            "suggested_price": {"type": "number"},
            "price_min": {"type": "number"},
            "price_max": {"type": "number"},
            "price_currency": {"type": "string", "enum": ["PLN"]},
            "price_reason": {"type": "string"},
            "price_basis": {"type": "string"},
            "price_confidence": {"type": "string", "enum": ["low", "medium", "high"]},
        },
        "required": ["title", "description", "category", "category_path", "size", "material", "search_query", "brand", "condition", "color", "hashtags", "confidence",
                     "suggested_price", "price_min", "price_max", "price_currency", "price_reason", "price_basis",
                     "price_confidence"],
    }

    response = requests.post(
        "https://api.openai.com/v1/responses",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json={
            "model": OPENAI_MODEL,
            "input": [{"role": "user", "content": content}],
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": "vinted_listing",
                    "strict": True,
                    "schema": listing_schema,
                }
            },
        },
        timeout=90,
    )
    response.raise_for_status()
    text = extract_response_text(response.json())
    return json.loads(text)


def local_listing_schema():
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "title": {"type": "string", "maxLength": 110},
            "description": {"type": "string", "maxLength": 1400},
            "category": {"type": "string", "maxLength": 80},
            "category_path": {"type": "array", "items": {"type": "string", "maxLength": 80}, "maxItems": 6},
            "size": {"type": "string", "maxLength": 40},
            "material": {"type": "string", "maxLength": 60},
            "search_query": {"type": "string", "maxLength": 80},
            "brand": {"type": "string", "maxLength": 60},
            "condition": {"type": "string", "enum": VINTED_CONDITIONS},
            "color": {"type": "string", "maxLength": 60},
            "hashtags": {"type": "array", "minItems": 18, "maxItems": 25, "items": {"type": "string", "maxLength": 35}},
            "confidence": {"type": "string", "maxLength": 30},
            "suggested_price": {"type": "number"},
            "price_min": {"type": "number"},
            "price_max": {"type": "number"},
            "price_currency": {"type": "string"},
            "price_reason": {"type": "string", "maxLength": 240},
            "price_basis": {"type": "string", "maxLength": 160},
            "price_confidence": {"type": "string", "maxLength": 20},
        },
        "required": [
            "title", "description", "category", "category_path", "size", "material", "search_query", "brand", "condition", "color", "hashtags", "confidence",
            "suggested_price", "price_min", "price_max", "price_currency", "price_reason", "price_basis",
            "price_confidence",
        ],
    }


def base_listing_prompt(notes):
    comparables = wardrobe_price_comparables(notes)
    comparable_text = json.dumps(comparables, ensure_ascii=False) if comparables else "brak"
    return (
        "Przeanalizuj wszystkie zdjęcia tego samego przedmiotu i przygotuj kompletne ogłoszenie Vinted po polsku. "
        "Notatka sprzedawcy jest opcjonalna; jeśli jest pusta, rozpoznaj przedmiot wyłącznie ze zdjęć. "
        "Nie wymyślaj marki, rozmiaru, materiału ani stanu: wpisz pusty tekst, jeśli nie da się ich wiarygodnie ustalić. "
        "Tytuł ma mieć maksymalnie 110 znaków i zawierać rozpoznaną markę, typ, kolor, krój oraz trafne słowa SEO. "
        "Opis ma mieć 700-1200 znaków i być naturalny oraz różny dla każdego produktu: konkretny akapit o widocznych cechach i zastosowaniu, "
        "potem opcjonalne wymiary wyłącznie z notatki, linia o szybkiej wysyłce i na końcu 18-25 trafnych hashtagów. "
        "Nie używaj stałych ogólników pasujących do każdego ubrania. Nie przypisuj stylu Y2K, vintage ani streetwear, "
        "jeśli zdjęcia i notatka tego nie uzasadniają. Hashtagi zwróć również osobno w tablicy. "
        "Oszacuj cenę startową w PLN, cenę szybkiej sprzedaży i rozsądną górną granicę, zaokrąglone do 5 PLN. "
        + ITEM_FIELDS_PROMPT +
        f"Aktywne porównania z dashboardu: {comparable_text}. "
        f"Notatka sprzedawcy: {notes.strip() or 'brak - oprzyj się na zdjęciach'}. "
        "Zwróć wyłącznie dane zgodne z przekazanym schematem JSON."
    )


def generate_local_listing(image_paths, notes):
    ensure_ollama_running()
    schema = local_listing_schema()
    prompt = base_listing_prompt(notes)
    response = requests.post(
        f"{OLLAMA_URL}/api/chat",
        json={
            "model": OLLAMA_MODEL,
            "messages": [{
                "role": "user",
                "content": prompt,
                "images": [encode_image_for_ollama(path) for path in image_paths[:4]],
            }],
            "format": schema,
            "stream": False,
            "think": False,
            "options": {"temperature": 0.2, "num_ctx": 16384, "num_predict": 2800},
            "keep_alive": "10m",
        },
        timeout=360,
    )
    response.raise_for_status()
    payload = response.json()
    content = payload.get("message", {}).get("content", "")
    if not content.strip():
        raise RuntimeError(f"Ollama zwróciła pustą odpowiedź ({payload.get('done_reason', 'unknown')}).")
    listing = json.loads(content)
    listing["ai_provider"] = "ollama"
    listing["ai_model"] = OLLAMA_MODEL
    return listing


def anthropic_api_key():
    return os.getenv("ANTHROPIC_API_KEY", "").strip()


def claude_available():
    return bool(anthropic_api_key())


def claude_image_block(path, max_side=1280):
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/jpeg", "data": encode_image_for_ollama(path, max_side)},
    }


UNSUPPORTED_SCHEMA_KEYS = {"maxItems", "maxLength", "minLength", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "pattern"}


def structured_output_schema(schema):
    """Claude structured outputs nie obsluguja czesci ograniczen JSON Schema - usuwamy je."""
    if isinstance(schema, dict):
        clean = {}
        for key, value in schema.items():
            if key in UNSUPPORTED_SCHEMA_KEYS:
                continue
            if key == "minItems" and isinstance(value, int) and value > 1:
                continue
            clean[key] = structured_output_schema(value)
        return clean
    if isinstance(schema, list):
        return [structured_output_schema(item) for item in schema]
    return schema


def call_claude_tool(content, tool_name, description, schema, max_tokens=4000, timeout=150):
    """Wywoluje Claude i wymusza odpowiedz w formacie JSON zgodnym ze schematem (structured outputs)."""
    api_key = anthropic_api_key()
    if not api_key:
        raise RuntimeError("Brak ANTHROPIC_API_KEY w pliku .env.")
    response = requests.post(
        ANTHROPIC_URL,
        headers={
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
        json={
            "model": ANTHROPIC_MODEL,
            "max_tokens": max_tokens,
            "system": f"Zadanie: {description} Odpowiadasz wyłącznie danymi JSON zgodnymi ze schematem.",
            "messages": [{"role": "user", "content": content}],
            "output_config": {"format": {"type": "json_schema", "schema": structured_output_schema(schema)}},
        },
        timeout=timeout,
    )
    if response.status_code >= 400:
        print(f"Claude API {response.status_code}: {response.text[:500]}")
    response.raise_for_status()
    data = response.json()
    text = "".join(block.get("text", "") for block in data.get("content", []) if block.get("type") == "text").strip()
    if data.get("stop_reason") == "max_tokens":
        raise RuntimeError("Odpowiedź Claude została ucięta (za mało max_tokens).")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError("Claude nie zwrócił poprawnych danych JSON.") from exc


def generate_claude_listing(image_paths, notes):
    content = [claude_image_block(path) for path in image_paths[:6]]
    content.append({"type": "text", "text": base_listing_prompt(notes)})
    listing = call_claude_tool(
        content,
        "zapisz_ogloszenie_vinted",
        "Zapisuje kompletne dane ogloszenia Vinted przygotowane na podstawie zdjec i notatki.",
        local_listing_schema(),
    )
    listing["ai_provider"] = "claude"
    listing["ai_model"] = ANTHROPIC_MODEL
    return listing


def market_price_schema():
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "matching_indexes": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "Numery ofert, ktore naprawde sa porownywalne z przedmiotem.",
            },
            "suggested_price": {"type": "number"},
            "price_min": {"type": "number"},
            "price_max": {"type": "number"},
            "price_reason": {"type": "string", "maxLength": 400},
            "price_confidence": {"type": "string", "enum": ["low", "medium", "high"]},
        },
        "required": ["matching_indexes", "suggested_price", "price_min", "price_max", "price_reason", "price_confidence"],
    }


def comparable_line(index, item):
    price = item.get("price")
    details = " / ".join(str(line) for line in (item.get("details") or [])[:6])
    return f"[{index}] {item.get('title') or '-'} | {price if price is not None else '?'} {item.get('currency') or 'zł'} | {details}"


def price_with_claude(listing, comparables):
    item_text = "\n".join([
        f"Tytul: {listing.get('title', '')}",
        f"Marka: {listing.get('brand', '')}",
        f"Kategoria: {' > '.join(listing.get('category_path') or []) or listing.get('category', '')}",
        f"Rozmiar: {listing.get('size', '')}",
        f"Stan: {listing.get('condition', '')}",
        f"Material: {listing.get('material', '')}",
        f"Notatka sprzedawcy: {listing.get('notes', '')}",
    ])
    offers = "\n".join(comparable_line(index, item) for index, item in enumerate(comparables))
    prompt = (
        "Jestes doswiadczonym sprzedawca na Vinted.pl. Wycen moj przedmiot w PLN na podstawie aktywnych ofert "
        f"znalezionych w wyszukiwarce Vinted dla frazy: '{listing.get('search_query', '')}'.\n\n"
        f"MOJ PRZEDMIOT (zdjecia powyzej):\n{item_text}\n\n"
        f"OFERTY Z VINTED:\n{offers}\n\n"
        "Zasady: 1) Wybierz tylko oferty naprawde porownywalne: ta sama marka i typ, podobny model, "
        "przy butach i spodniach zblizony rozmiar; odrzuc podrobki, zestawy, inne modele i oferty z absurdalna cena. "
        "2) To sa ceny wystawienia, nie ceny sprzedazy - kupujacy zwykle negocjuja, wiec suggested_price ustaw "
        "w okolicy mediany dopasowanych ofert, skorygowanej o stan mojego przedmiotu. "
        "3) price_min to cena do szybkiej sprzedazy, price_max rozsadna gorna granica. Zaokraglaj do 5 PLN. "
        "4) Jesli pasujacych ofert jest mniej niz 3, wycen ostroznie i ustaw price_confidence na low. "
        "5) W price_reason napisz po polsku 1-2 zdania: ile ofert pasowalo, ich typowa cena i dlaczego taka cena."
    )
    photos = [UPLOAD_DIR / photo.removeprefix("/uploads/") for photo in listing.get("photos", [])]
    content = [claude_image_block(path, 896) for path in photos[:2] if path.exists()]
    content.append({"type": "text", "text": prompt})
    result = call_claude_tool(
        content,
        "zapisz_wycene",
        "Zapisuje wycene przedmiotu na podstawie porownywalnych ofert z Vinted.",
        market_price_schema(),
        max_tokens=1500,
        timeout=90,
    )
    matching = [i for i in result.get("matching_indexes", []) if isinstance(i, int) and 0 <= i < len(comparables)]
    result["matching_indexes"] = matching
    result["price_basis"] = f"Vinted: {len(matching)} pasujących z {len(comparables)} ofert (Claude)"
    return result


def percentile(values, fraction):
    ordered = sorted(values)
    if not ordered:
        return None
    position = (len(ordered) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def round_price(value, step=5):
    return max(step, int(round(float(value) / step) * step))


def median_market_price(listing, comparables):
    """Prosta wycena bez AI: mediana ofert, ktorych tytul zawiera marke/slowa z frazy wyszukiwania."""
    words = [word for word in re.findall(r"[0-9a-ząćęłńóśźż]{3,}", str(listing.get("search_query") or "").lower())]
    brand = str(listing.get("brand") or "").lower().strip()
    matching = []
    for index, item in enumerate(comparables):
        price = number_or_none(item.get("price"))
        if not price or price <= 0:
            continue
        text = " ".join([str(item.get("title") or ""), *map(str, item.get("details") or [])]).lower()
        if brand and brand not in text:
            continue
        if words and sum(word in text for word in words) < max(1, len(words) // 2):
            continue
        matching.append((index, float(price)))
    prices = [price for _, price in matching]
    if not prices:
        raise ValueError("no_matching_offers")
    median = percentile(prices, 0.5)
    return {
        "matching_indexes": [index for index, _ in matching],
        "suggested_price": round_price(median),
        "price_min": round_price(percentile(prices, 0.25)),
        "price_max": round_price(percentile(prices, 0.75)),
        "price_reason": f"Mediana {len(prices)} podobnych aktywnych ofert z Vinted to około {round_price(median)} zł.",
        "price_confidence": "medium" if len(prices) >= 5 else "low",
        "price_basis": f"Vinted: {len(prices)} pasujących z {len(comparables)} ofert (mediana)",
    }


def ensure_ollama_running():
    try:
        response = requests.get(f"{OLLAMA_URL}/api/tags", timeout=2)
        response.raise_for_status()
        return
    except requests.RequestException:
        pass

    executable = Path(OLLAMA_EXE)
    if not executable.exists():
        raise RuntimeError(f"Nie znaleziono Ollama: {executable}")

    environment = os.environ.copy()
    environment.setdefault("OLLAMA_MODELS", r"D:\OllamaModels")
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(
        [str(executable), "serve"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=environment,
        creationflags=creation_flags,
    )
    for _ in range(30):
        try:
            response = requests.get(f"{OLLAMA_URL}/api/tags", timeout=2)
            response.raise_for_status()
            return
        except requests.RequestException:
            time.sleep(0.5)
    raise RuntimeError("Nie udało się uruchomić lokalnego serwera Ollama.")


def generate_listing(image_paths, notes):
    if AI_PROVIDER in {"claude", "anthropic"}:
        return generate_claude_listing(image_paths, notes)
    if AI_PROVIDER == "openai":
        listing = generate_openai_listing(image_paths, notes)
        listing["ai_provider"] = "openai"
        listing["ai_model"] = OPENAI_MODEL
        return listing
    return generate_local_listing(image_paths, notes)


def ai_error_details(exc):
    details = {
        "ai_error": str(exc),
        "ai_error_code": "api_error",
        "ai_error_message": "AI nie wygenerowało opisu. Sprawdź konfigurację API.",
    }
    response = getattr(exc, "response", None)
    if response is None:
        return details
    try:
        error = response.json().get("error", {})
    except (ValueError, AttributeError):
        return details

    code = str(error.get("code") or error.get("type") or "api_error")
    details["ai_error_code"] = code
    api_message = str(error.get("message") or "")
    if "credit balance" in api_message.lower():
        details["ai_error_message"] = "Brak środków na koncie Anthropic API. Doładuj konto na console.anthropic.com i wygeneruj ponownie."
    elif code == "authentication_error":
        details["ai_error_message"] = "Nieprawidłowy ANTHROPIC_API_KEY w pliku .env."
    elif code in {"rate_limit_error", "overloaded_error"}:
        details["ai_error_message"] = "Claude jest chwilowo przeciążony lub przekroczono limit. Kliknij „Generuj ponownie” za chwilę."
    elif code == "not_found_error":
        details["ai_error_message"] = f"Model {ANTHROPIC_MODEL} nie jest dostępny. Zmień ANTHROPIC_MODEL w pliku .env."
    elif code == "insufficient_quota":
        details["ai_error_message"] = "Brak środków lub aktywnego limitu OpenAI API. Uzupełnij rozliczenia API i wygeneruj przedmiot ponownie."
    elif code == "rate_limit_exceeded":
        details["ai_error_message"] = "Chwilowo przekroczono limit zapytań OpenAI API. Spróbuj ponownie za moment."
    elif api_message:
        details["ai_error_message"] = f"Błąd API ({code}): {api_message[:200]}"
    return details


def save_listing(listing):
    LISTING_DIR.mkdir(parents=True, exist_ok=True)
    listing_id = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S") + "-" + uuid.uuid4().hex[:6]
    listing["id"] = listing_id
    listing["created_at"] = datetime.now(timezone.utc).isoformat()
    listing.setdefault("status", "draft")
    return write_listing(listing)


def listing_file(listing_id):
    return LISTING_DIR / f"{secure_filename(str(listing_id or ''))}.json"


def read_listing(listing_id):
    path = listing_file(listing_id)
    if not listing_id or not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def write_listing(listing):
    listing["updated_at"] = utc_now()
    path = listing_file(listing["id"])
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(listing, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)
    return listing


def all_listings():
    listings = []
    for path in sorted(LISTING_DIR.glob("*.json")):
        try:
            listings.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue
    listings.sort(key=lambda listing: (str(listing.get("created_at") or ""), str(listing.get("id") or "")))
    return listings


def listing_status(listing):
    # Ogloszenia sprzed wprowadzenia kolejki nie maja statusu - traktujemy je jako archiwum.
    return listing.get("status") or "archived"


def load_latest_listing():
    cleared_at = None
    if LISTING_CLEAR_FILE.exists():
        cleared_at = datetime.fromtimestamp(LISTING_CLEAR_FILE.stat().st_mtime, timezone.utc).isoformat()
    candidates = [
        listing for listing in all_listings()
        if listing_status(listing) not in {"generating", "rejected"}
        and (cleared_at is None or str(listing.get("created_at") or "") > cleared_at)
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda listing: str(listing.get("id") or ""))


def normalize_condition(value):
    text = str(value or "").strip().lower()
    if not text:
        return ""
    for condition in VINTED_CONDITIONS:
        if condition.lower() == text:
            return condition
    if "metk" in text and ("bez" in text or "without" in text):
        return "Nowy bez metki"
    if "metk" in text or "tag" in text:
        return "Nowy z metką"
    if "bardzo" in text or "very" in text:
        return "Bardzo dobry"
    if "zadowal" in text or "satisf" in text:
        return "Zadowalający"
    if "dobry" in text or "good" in text:
        return "Dobry"
    return str(value).strip()


def normalize_category_path(value, fallback_category=""):
    if isinstance(value, str):
        parts = re.split(r"\s*(?:>|›|»)\s*", value)
    elif isinstance(value, list):
        parts = value
    else:
        parts = []
    parts = [str(part).strip() for part in parts if str(part or "").strip()]
    if not parts and str(fallback_category or "").strip():
        parts = [str(fallback_category).strip()]
    return parts[:6]


def number_or_none(value):
    if value in (None, ""):
        return None
    try:
        number = float(str(value).replace(",", ".").replace("zł", "").strip())
    except ValueError:
        return None
    return int(number) if number.is_integer() else round(number, 2)


LISTING_LOCK = threading.RLock()
GENERATION_QUEUE = queue.Queue()
_worker_lock = threading.Lock()
_worker_started = False


def apply_generated_draft(listing_id, draft):
    with LISTING_LOCK:
        current = read_listing(listing_id)
        if not current or current.get("status") != "generating":
            return None
        for key in ("ai_error", "ai_error_code", "ai_error_message"):
            current.pop(key, None)
        current.update(draft)
        current = ensure_hashtags_at_end(current)
        title = str(current.get("title") or "").strip()
        if len(title) > 110:
            title = title[:110].rsplit(" ", 1)[0].rstrip(",;-")
        current["title"] = title
        current["category_path"] = normalize_category_path(current.get("category_path"), current.get("category"))
        if current["category_path"]:
            current["category"] = current["category_path"][-1]
        current["condition"] = normalize_condition(current.get("condition"))
        if current.get("price") in (None, ""):
            current["price"] = number_or_none(current.get("suggested_price"))
        current["search_query"] = str(current.get("search_query") or "").strip()
        current["market_status"] = "waiting" if current["search_query"] and not current.get("ai_error") else ""
        current["status"] = "draft"
        return write_listing(current)


def choose_catalog_with_claude(draft, candidates):
    options = "\n".join(f"[{index}] {' > '.join(leaf['path'])}" for index, leaf in enumerate(candidates))
    prompt = (
        "Wybierz najlepszą kategorię Vinted dla przedmiotu.\n"
        f"Tytuł: {draft.get('title', '')}\n"
        f"Kategoria zaproponowana wcześniej: {' > '.join(draft.get('category_path') or []) or draft.get('category', '')}\n"
        f"Opis: {str(draft.get('description', ''))[:400]}\n\n"
        f"Dostępne kategorie:\n{options}\n\n"
        "Zwróć numer jednej kategorii. Zwróć uwagę na płeć/dział (Kobiety, Mężczyźni, Dzieci) i typ rzeczy."
    )
    result = call_claude_tool(
        [{"type": "text", "text": prompt}],
        "wybierz_kategorie",
        "Wybiera kategorię Vinted z listy.",
        {"type": "object", "additionalProperties": False, "properties": {"index": {"type": "integer"}}, "required": ["index"]},
        max_tokens=300,
        timeout=60,
    )
    index = result.get("index")
    return candidates[index] if isinstance(index, int) and 0 <= index < len(candidates) else candidates[0]


def resolve_catalog(draft):
    """Zamienia kategorie wymyslona przez AI na prawdziwa sciezke z drzewa Vinted."""
    path = normalize_category_path(draft.get("category_path"), draft.get("category"))
    exact = catalogs.exact_match(path) if path else None
    if exact:
        return exact
    hints = " ".join([str(draft.get("title", "")), str(draft.get("search_query", "")), str(draft.get("description", ""))[:300]])
    candidates = catalogs.shortlist(path, hints)
    if not candidates:
        return None
    if claude_available():
        try:
            return choose_catalog_with_claude(draft, candidates)
        except Exception as exc:
            print(f"Wybor kategorii przez Claude nie powiodl sie: {exc}")
    return candidates[0]


def process_generation(listing_id):
    listing = read_listing(listing_id)
    if not listing or listing.get("status") != "generating":
        return
    image_paths = [UPLOAD_DIR / photo.removeprefix("/uploads/") for photo in listing.get("photos", [])]
    image_paths = [path for path in image_paths if path.exists()]
    notes = listing.get("notes", "")
    try:
        draft = generate_listing(image_paths, notes)
    except Exception as exc:
        draft = fallback_listing(notes)
        draft.update(ai_error_details(exc))
    draft.pop("price", None)
    if not draft.get("ai_error"):
        try:
            leaf = resolve_catalog(draft)
        except Exception as exc:
            leaf = None
            print(f"Nie dopasowano kategorii: {exc}")
        if leaf:
            draft["category_path"] = list(leaf["path"])
            draft["category"] = leaf["path"][-1]
            draft["catalog_id"] = leaf["id"]
            draft["catalog_ids"] = list(leaf.get("ids") or [])
    apply_generated_draft(listing_id, draft)


MARKET_FIELDS = ("market_comparables", "market_search_url", "market_matching_indexes", "market_error", "market_priced_at")


def process_pricing(listing_id):
    listing = read_listing(listing_id)
    if not listing or listing.get("market_status") != "pricing":
        return
    comparables = listing.get("market_comparables") or []
    error = ""
    try:
        if claude_available():
            result = price_with_claude(listing, comparables)
        else:
            result = median_market_price(listing, comparables)
    except Exception as exc:
        error = ai_error_details(exc).get("ai_error_message") if getattr(exc, "response", None) is not None else str(exc)
        try:
            result = median_market_price(listing, comparables)
            result["price_basis"] += " - awaryjnie, bo AI nie odpowiedziało"
        except ValueError:
            result = None

    with LISTING_LOCK:
        current = read_listing(listing_id)
        if not current or current.get("market_status") != "pricing":
            return
        current["market_priced_at"] = utc_now()
        current["market_error"] = error
        if result is None:
            current["market_status"] = "no_match"
        else:
            current["market_status"] = "done"
            current["market_matching_indexes"] = result.get("matching_indexes", [])
            for key in ("suggested_price", "price_min", "price_max"):
                value = number_or_none(result.get(key))
                if value is not None:
                    current[key] = round_price(value) if value >= 5 else value
            current["price_reason"] = result.get("price_reason", "")
            current["price_basis"] = result.get("price_basis", "")
            current["price_confidence"] = result.get("price_confidence", "low")
            if not current.get("price_manual"):
                current["price"] = current.get("suggested_price")
        write_listing(current)


def generation_worker():
    while True:
        job = GENERATION_QUEUE.get()
        kind, listing_id = job if isinstance(job, tuple) else ("generate", job)
        try:
            if kind == "price":
                process_pricing(listing_id)
            elif kind == "split":
                process_split(listing_id)
            else:
                process_generation(listing_id)
        except Exception as exc:  # worker nie moze umrzec przez jeden przedmiot
            print(f"Blad zadania {kind} {listing_id}: {exc}")
        finally:
            GENERATION_QUEUE.task_done()


def ensure_generation_worker():
    global _worker_started
    with _worker_lock:
        if _worker_started:
            return
        _worker_started = True
        # Po restarcie aplikacji dokoncz przedmioty, ktore utknely w generowaniu.
        for listing in all_listings():
            if listing.get("status") == "generating":
                GENERATION_QUEUE.put(("generate", listing["id"]))
            elif listing.get("market_status") == "pricing":
                GENERATION_QUEUE.put(("price", listing["id"]))
        for batch in all_batches():
            if batch.get("status") == "splitting":
                GENERATION_QUEUE.put(("split", batch["id"]))
        threading.Thread(target=generation_worker, name="listing-generator", daemon=True).start()


def enqueue_generation(listing_id):
    ensure_generation_worker()
    GENERATION_QUEUE.put(("generate", listing_id))


def enqueue_pricing(listing_id):
    ensure_generation_worker()
    GENERATION_QUEUE.put(("price", listing_id))


# ---------- Tryb partii: wiele przedmiotow w jednym wyslaniu ----------

BATCH_MAX_PHOTOS = 200
SPLIT_CHUNK = 80
TIME_GAP_SECONDS = 60


def batches_dir():
    directory = LISTING_DIR.parent / "batches"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def batch_file(batch_id):
    return batches_dir() / f"{secure_filename(str(batch_id or ''))}.json"


def read_batch(batch_id):
    path = batch_file(batch_id)
    if not batch_id or not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def write_batch(batch):
    batch["updated_at"] = utc_now()
    path = batch_file(batch["id"])
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(batch, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)
    return batch


def all_batches():
    batches = []
    for path in sorted(batches_dir().glob("*.json")):
        try:
            batches.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue
    return batches


def ordered_batch_photos(batch):
    photos = list(batch.get("photos", []))
    times = [photo.get("taken_at") for photo in photos]
    usable = all(isinstance(value, (int, float)) and value > 0 for value in times)
    # Na niektorych telefonach czas pliku to moment wyboru zdjecia (wszystkie prawie rowne).
    # Sortujemy po czasie tylko wtedy, gdy czasy sa rozne i rozlozone w czasie.
    if usable and len(set(times)) == len(times) and max(times) - min(times) > 2000:
        return sorted(photos, key=lambda photo: (photo["taken_at"], photo["seq"]))
    return sorted(photos, key=lambda photo: photo["seq"])


def normalize_groups(groups, separators, count):
    """Pilnuje, zeby kazde zdjecie trafilo dokladnie do jednej grupy."""
    separators = {index for index in separators or [] if isinstance(index, int) and 0 <= index < count}
    owner = {}
    clean = []
    for group in groups or []:
        members = []
        for index in group:
            if isinstance(index, int) and 0 <= index < count and index not in owner and index not in separators:
                members.append(index)
        if members:
            for index in members:
                owner[index] = len(clean)
            clean.append(sorted(members))
    for index in range(count):
        if index in owner or index in separators:
            continue
        previous = next((owner[i] for i in range(index - 1, -1, -1) if i in owner), None)
        if previous is None:
            owner[index] = len(clean)
            clean.append([index])
        else:
            owner[index] = previous
            clean[previous].append(index)
            clean[previous].sort()
    clean.sort(key=lambda members: members[0])
    return clean


def split_by_time(photos):
    groups = []
    last_time = None
    for index, photo in enumerate(photos):
        taken_at = photo.get("taken_at") or 0
        if not groups or (last_time and taken_at and (taken_at - last_time) / 1000 > TIME_GAP_SECONDS):
            groups.append([])
        groups[-1].append(index)
        last_time = taken_at or last_time
    return groups


def split_schema():
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "photos": {"type": "array", "items": {"type": "integer"}},
                        "label": {"type": "string", "maxLength": 80},
                    },
                    "required": ["photos", "label"],
                },
            },
            "separator_photos": {"type": "array", "items": {"type": "integer"}},
        },
        "required": ["items", "separator_photos"],
    }


def split_with_claude(paths):
    groups = []
    separators = []
    for start in range(0, len(paths), SPLIT_CHUNK):
        chunk = paths[start:start + SPLIT_CHUNK]
        content = []
        for offset, path in enumerate(chunk):
            content.append({"type": "text", "text": f"Zdjęcie {offset}:"})
            content.append(claude_image_block(path, 384))
        content.append({"type": "text", "text": (
            "To zdjęcia przedmiotów do sprzedaży na Vinted, w kolejności robienia. Każdy przedmiot ma zwykle "
            "kilka zdjęć zrobionych jedno po drugim (całość, tył, detale, metka, wady). Podziel zdjęcia na przedmioty: "
            "każde zdjęcie przypisz do dokładnie jednego przedmiotu. Zdjęcia jednego przedmiotu zwykle są kolejne. "
            "Zdjęcie metki lub detalu należy do przedmiotu, przy którym zostało zrobione. Dwie podobne rzeczy "
            "(np. dwie czarne koszulki) rozdziel, jeśli różnią się nadrukiem, krojem lub metką. Jeśli na zdjęciu jest "
            "tylko kartka z numerem lub inny separator, wpisz je do separator_photos - oznacza początek nowego przedmiotu. "
            "W label wpisz krótko, co to za przedmiot."
        )})
        result = call_claude_tool(
            content,
            "podziel_zdjecia",
            "Zapisuje podział zdjęć na osobne przedmioty.",
            split_schema(),
            max_tokens=4000,
            timeout=180,
        )
        groups.extend([[start + i for i in item.get("photos", []) if isinstance(i, int)] for item in result.get("items", [])])
        separators.extend(start + i for i in result.get("separator_photos", []) if isinstance(i, int))
    return groups, separators


def process_split(batch_id):
    batch = read_batch(batch_id)
    if not batch or batch.get("status") != "splitting":
        return
    photos = ordered_batch_photos(batch)
    paths = [UPLOAD_DIR / photo["path"].removeprefix("/uploads/") for photo in photos]
    error = ""
    separators = []
    try:
        if claude_available():
            groups, separators = split_with_claude(paths)
            method = "claude"
        else:
            groups = split_by_time(photos)
            method = "czas"
    except Exception as exc:
        error = ai_error_details(exc).get("ai_error_message") if getattr(exc, "response", None) is not None else str(exc)
        groups = split_by_time(photos)
        method = "czas"
    groups = normalize_groups(groups, separators, len(photos))

    listing_ids = []
    for position, members in enumerate(groups, start=1):
        listing = save_listing({
            "title": "",
            "description": "",
            "notes": batch.get("notes", ""),
            "status": "generating",
            "batch_id": batch["id"],
            "batch_position": position,
            "photos": [photos[index]["path"] for index in members],
        })
        listing_ids.append(listing["id"])
        enqueue_generation(listing["id"])

    batch.update({
        "status": "done",
        "split_method": method,
        "split_error": error,
        "separator_count": len(set(separators)),
        "listing_ids": listing_ids,
    })
    write_batch(batch)


def save_uploaded_photo(file, target_dir, index):
    if not file or not file.filename or not allowed_image(file.filename):
        return None
    filename = f"{index + 1:03d}-{secure_filename(file.filename)}"
    path = target_dir / filename
    file.save(path)
    optimized_photo_path(f"/uploads/{target_dir.name}/{path.name}")
    return path


def queue_counts(listings=None):
    counts = {status: 0 for status in QUEUE_STATUSES}
    for listing in listings if listings is not None else all_listings():
        status = listing_status(listing)
        if status in counts:
            counts[status] += 1
    return counts


def load_wardrobe():
    if not WARDROBE_FILE.exists():
        return {"items": [], "last_imported_at": None, "source_url": ""}
    return json.loads(WARDROBE_FILE.read_text(encoding="utf-8"))


def item_key(item):
    url = str(item.get("url") or "").strip()
    if url:
        return url.split("?")[0].rstrip("/")
    return str(item.get("id") or item.get("title") or uuid.uuid4().hex)


def item_is_sold(item):
    status = str(item.get("status") or "").strip().lower()
    return status in {"sold", "sprzedane", "sprzedany", "sprzedana"}


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def load_relist_queue():
    if not RELIST_FILE.exists():
        return {"jobs": [], "updated_at": None}
    try:
        data = json.loads(RELIST_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"jobs": [], "updated_at": None}
    if not isinstance(data.get("jobs"), list):
        data["jobs"] = []
    return data


def save_relist_queue(data):
    RELIST_FILE.parent.mkdir(parents=True, exist_ok=True)
    data["updated_at"] = utc_now()
    RELIST_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def relist_job(data, job_id):
    return next((job for job in data.get("jobs", []) if job.get("id") == job_id), None)


def relist_job_for_client(job):
    result = dict(job)
    source = dict(result.get("source") or {})
    source["key"] = item_key(source)
    result["source"] = source
    return result


def valid_vinted_item_url(value):
    try:
        parsed = urlparse(str(value or ""))
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    valid_host = host == "vinted.pl" or host.endswith(".vinted.pl") or host == "vinted.com" or host.endswith(".vinted.com")
    return parsed.scheme == "https" and valid_host and bool(re.search(r"/items/\d+", parsed.path))


def vinted_item_id(value):
    try:
        parsed = urlparse(str(value or ""))
    except ValueError:
        return ""
    host = (parsed.hostname or "").lower()
    valid_host = host == "vinted.pl" or host.endswith(".vinted.pl") or host == "vinted.com" or host.endswith(".vinted.com")
    if parsed.scheme != "https" or not valid_host:
        return ""
    match = re.search(r"/items/(\d+)(?:-|/|$)", parsed.path)
    return match.group(1) if match else ""


def same_vinted_item(left, right):
    left_id = vinted_item_id(left)
    right_id = vinted_item_id(right)
    return bool(left_id and right_id and left_id == right_id)


def valid_vinted_image_url(value):
    try:
        parsed = urlparse(str(value or ""))
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and (host == "vinted.net" or host.endswith(".vinted.net"))


def download_relist_photos(job_id, photo_urls):
    batch_id = f"relist-{secure_filename(job_id)}"
    batch_dir = UPLOAD_DIR / batch_id
    batch_dir.mkdir(parents=True, exist_ok=True)
    saved = []
    seen = set()

    for remote_url in photo_urls[:RELIST_MAX_PHOTOS]:
        remote_url = str(remote_url or "").strip()
        if not valid_vinted_image_url(remote_url) or remote_url in seen:
            continue
        seen.add(remote_url)
        response = requests.get(
            remote_url,
            headers={"User-Agent": "Mozilla/5.0 VintedListingAssistant/1.0"},
            timeout=30,
            stream=True,
        )
        response.raise_for_status()
        content_type = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if not content_type.startswith("image/"):
            continue

        body = BytesIO()
        for chunk in response.iter_content(64 * 1024):
            if not chunk:
                continue
            body.write(chunk)
            if body.tell() > RELIST_MAX_DOWNLOAD_BYTES:
                raise ValueError("relist_image_too_large")
        body.seek(0)

        with Image.open(body) as image:
            image = ImageOps.exif_transpose(image)
            if image.mode != "RGB":
                image = image.convert("RGB")
            filename = f"{len(saved) + 1:02d}.jpg"
            path = batch_dir / filename
            image.save(path, "JPEG", quality=94, optimize=True)
        photo_path = f"/uploads/{batch_id}/{filename}"
        optimized_photo_path(photo_path)
        saved.append(photo_path)
    return saved


def remove_wardrobe_item_by_key(key):
    data = load_wardrobe()
    before = len(data.get("items", []))
    data["items"] = [item for item in data.get("items", []) if item_key(item) != key]
    if len(data["items"]) != before:
        WARDROBE_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return True
    return False


def save_wardrobe_import(items, source_url):
    WARDROBE_FILE.parent.mkdir(parents=True, exist_ok=True)
    current = load_wardrobe()
    merged = {item_key(item): item for item in current.get("items", [])}
    imported_at = datetime.now(timezone.utc).isoformat()

    for item in items:
        if item_is_sold(item):
            continue
        normalized = {
            "id": str(item.get("id") or ""),
            "title": str(item.get("title") or "").strip(),
            "price_text": str(item.get("price_text") or "").strip(),
            "price": item.get("price"),
            "currency": str(item.get("currency") or "").strip(),
            "url": str(item.get("url") or "").strip(),
            "image": str(item.get("image") or "").strip(),
            "status": str(item.get("status") or "active").strip(),
            "imported_at": imported_at,
        }
        if normalized["title"] or normalized["url"]:
            merged[item_key(normalized)] = normalized

    data = {
        "items": sorted(merged.values(), key=lambda item: item.get("imported_at", ""), reverse=True),
        "last_imported_at": imported_at,
        "source_url": source_url,
    }
    WARDROBE_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


@app.get("/")
def index():
    mobile_url = f"{public_base_url()}/m/{SESSION_TOKEN}"
    latest = load_latest_listing()
    return render_template(
        "index.html",
        mobile_url=mobile_url,
        token=SESSION_TOKEN,
        initial_listing_id=latest.get("id", "") if latest else "",
    )


@app.get("/queue")
def queue_page():
    return render_template("queue.html", mobile_url=f"{public_base_url()}/m/{SESSION_TOKEN}")


@app.get("/dashboard")
def dashboard():
    return render_template("dashboard.html")


@app.get("/qr.png")
def qr_png():
    img = qrcode.make(f"{public_base_url()}/m/{SESSION_TOKEN}")
    buf = BytesIO()
    img.save(buf, format="PNG")
    return app.response_class(buf.getvalue(), mimetype="image/png")


@app.get("/m/<token>")
def mobile(token):
    if token != SESSION_TOKEN:
        return "Nieprawidlowy kod sesji.", 403
    return render_template("mobile.html", token=token)


@app.post("/api/upload/<token>")
def upload(token):
    if token != SESSION_TOKEN:
        return jsonify({"error": "bad_token"}), 403

    files = request.files.getlist("photos")
    notes = request.form.get("notes", "")
    if not files:
        return jsonify({"error": "no_files"}), 400

    batch_id = uuid.uuid4().hex[:10]
    batch_dir = UPLOAD_DIR / batch_id
    batch_dir.mkdir(parents=True, exist_ok=True)

    saved_paths = []
    for index, file in enumerate(files):
        if not file.filename or not allowed_image(file.filename):
            continue
        filename = f"{index + 1:02d}-{secure_filename(file.filename)}"
        path = batch_dir / filename
        file.save(path)
        optimized_photo_path(f"/uploads/{batch_id}/{path.name}")
        saved_paths.append(path)

    if not saved_paths:
        return jsonify({"error": "no_valid_images"}), 400

    listing = save_listing({
        "title": "",
        "description": "",
        "notes": notes,
        "status": "generating",
        "photos": [f"/uploads/{batch_id}/{p.name}" for p in saved_paths],
    })
    enqueue_generation(listing["id"])
    counts = queue_counts()
    return jsonify({
        **listing,
        "queue_waiting": GENERATION_QUEUE.qsize(),
        "counts": counts,
    })


@app.post("/api/batches/<token>")
def api_batch_create(token):
    if token != SESSION_TOKEN:
        return jsonify({"error": "bad_token"}), 403
    payload = request.get_json(silent=True) or {}
    batch_id = f"p{datetime.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6]}"
    (UPLOAD_DIR / batch_id).mkdir(parents=True, exist_ok=True)
    batch = write_batch({
        "id": batch_id,
        "status": "uploading",
        "mode": "single" if payload.get("mode") == "single" else "batch",
        "notes": str(payload.get("notes") or "").strip(),
        "photos": [],
        "created_at": utc_now(),
    })
    return jsonify({"id": batch["id"], "status": batch["status"]})


@app.post("/api/batches/<token>/<batch_id>/photos")
def api_batch_photos(token, batch_id):
    if token != SESSION_TOKEN:
        return jsonify({"error": "bad_token"}), 403
    files = request.files.getlist("photos")
    taken = request.form.getlist("taken_at")
    sequence = request.form.getlist("seq")
    with LISTING_LOCK:
        batch = read_batch(batch_id)
        if not batch:
            return jsonify({"error": "not_found"}), 404
        if batch.get("status") != "uploading":
            return jsonify({"error": "batch_closed"}), 409
        target_dir = UPLOAD_DIR / batch["id"]
        target_dir.mkdir(parents=True, exist_ok=True)
        added = 0
        for position, file in enumerate(files):
            if len(batch["photos"]) >= BATCH_MAX_PHOTOS:
                break
            seq = int(number_or_none(sequence[position]) or 0) if position < len(sequence) else len(batch["photos"])
            path = save_uploaded_photo(file, target_dir, seq)
            if not path:
                continue
            taken_at = number_or_none(taken[position]) if position < len(taken) else None
            batch["photos"].append({"path": f"/uploads/{batch['id']}/{path.name}", "seq": seq, "taken_at": taken_at})
            added += 1
        write_batch(batch)
    return jsonify({"added": added, "total": len(batch["photos"])})


@app.post("/api/batches/<token>/<batch_id>/finish")
def api_batch_finish(token, batch_id):
    if token != SESSION_TOKEN:
        return jsonify({"error": "bad_token"}), 403
    with LISTING_LOCK:
        batch = read_batch(batch_id)
        if not batch:
            return jsonify({"error": "not_found"}), 404
        if not batch.get("photos"):
            return jsonify({"error": "no_valid_images"}), 400
        if batch.get("mode") == "single":
            # Jeden przedmiot wyslany paczkami: od razu jedno ogloszenie, bez dzielenia.
            if batch.get("status") == "uploading":
                photos = sorted(batch["photos"], key=lambda photo: photo["seq"])
                listing = save_listing({
                    "title": "",
                    "description": "",
                    "notes": batch.get("notes", ""),
                    "status": "generating",
                    "photos": [photo["path"] for photo in photos],
                })
                batch.update({"status": "done", "split_method": "single", "listing_ids": [listing["id"]]})
                write_batch(batch)
                enqueue_generation(listing["id"])
            return jsonify({
                "id": batch["id"], "status": batch["status"], "photos": len(batch["photos"]),
                "items": 1, "counts": queue_counts(),
            })
        if batch.get("status") == "uploading":
            batch["status"] = "splitting"
            write_batch(batch)
    ensure_generation_worker()
    GENERATION_QUEUE.put(("split", batch["id"]))
    return jsonify({"id": batch["id"], "status": batch["status"], "photos": len(batch["photos"])})


@app.get("/api/batches/<token>/<batch_id>")
def api_batch_status(token, batch_id):
    if token != SESSION_TOKEN:
        return jsonify({"error": "bad_token"}), 403
    batch = read_batch(batch_id)
    if not batch:
        return jsonify({"error": "not_found"}), 404
    return jsonify({
        "id": batch["id"],
        "status": batch.get("status"),
        "photos": len(batch.get("photos", [])),
        "items": len(batch.get("listing_ids", [])),
        "split_method": batch.get("split_method", ""),
        "split_error": batch.get("split_error", ""),
    })


@app.post("/api/batches/<batch_id>/resplit")
def api_batch_resplit(batch_id):
    """Dzieli partie jeszcze raz (np. po naprawie klucza API). Usuwa z kolejki jej nieopublikowane karty."""
    with LISTING_LOCK:
        batch = read_batch(batch_id)
        if not batch or batch.get("mode") == "single":
            return jsonify({"error": "not_found"}), 404
        if batch.get("status") == "splitting":
            return jsonify({"error": "already_splitting"}), 409
        locked = [
            listing_id for listing_id in batch.get("listing_ids", [])
            if (read_listing(listing_id) or {}).get("status") in {"filled", "published"}
        ]
        if locked:
            return jsonify({"error": "batch_partly_published"}), 409
        for listing_id in batch.get("listing_ids", []):
            listing = read_listing(listing_id)
            if listing and listing.get("status") != "rejected":
                listing["status"] = "rejected"
                write_listing(listing)
        # zdjecia przeniesione do kart spoza partii tez wracaja do podzialu
        batch.update({"status": "splitting", "listing_ids": [], "split_error": ""})
        write_batch(batch)
    ensure_generation_worker()
    GENERATION_QUEUE.put(("split", batch_id))
    return jsonify({"ok": True})


@app.post("/api/listings/<listing_id>/move-photo")
def api_listing_move_photo(listing_id):
    payload = request.get_json(silent=True) or {}
    index = payload.get("index")
    target_id = str(payload.get("target") or "")
    blocked = {"generating", "filled", "published"}
    with LISTING_LOCK:
        source = read_listing(listing_id)
        if not source:
            return jsonify({"error": "not_found"}), 404
        photos = list(source.get("photos", []))
        if not isinstance(index, int) or not 0 <= index < len(photos):
            return jsonify({"error": "bad_index"}), 400
        if source.get("status") in blocked:
            return jsonify({"error": "source_locked"}), 409
        target = None
        if target_id != "new":
            target = read_listing(target_id)
            if not target or target_id == listing_id:
                return jsonify({"error": "bad_target"}), 400
            if target.get("status") in blocked:
                return jsonify({"error": "target_locked"}), 409

        photo = photos.pop(index)
        source["photos"] = photos
        if photos:
            source["needs_regeneration"] = True
        else:
            source["status"] = "rejected"
        write_listing(source)

        if target is None:
            target = save_listing({
                "title": "",
                "description": "",
                "notes": "",
                "status": "generating",
                "batch_id": source.get("batch_id", ""),
                "photos": [photo],
            })
            enqueue_generation(target["id"])
        else:
            target["photos"] = [*target.get("photos", []), photo]
            target["needs_regeneration"] = True
            write_listing(target)
    return jsonify({"ok": True, "source": source["id"], "target": target["id"]})


PHOTO_EDIT_LOCK = threading.Lock()


def photo_edit_variant(photo, enhance, white_bg):
    """Zwraca sciezke /uploads/... wersji zdjecia z podanymi poprawkami (tworzy ja w razie potrzeby)."""
    folder, name = photo.rsplit("/", 1)
    original = photo_tools.original_name(name)
    target_name = photo_tools.edited_name(original, enhance, white_bg)
    target_url = f"{folder}/{target_name}"
    if target_name == original:
        return target_url
    source_path = UPLOAD_DIR / f"{folder}/{original}".removeprefix("/uploads/")
    target_path = UPLOAD_DIR / target_url.removeprefix("/uploads/")
    if not source_path.exists():
        raise FileNotFoundError("Brak oryginalnego zdjęcia.")
    if not target_path.exists():
        with PHOTO_EDIT_LOCK:
            if not target_path.exists():
                photo_tools.render_edit(source_path, target_path, enhance, white_bg)
    optimized_photo_path(target_url)
    return target_url


def replace_listing_photo(listing_id, index, old_photo, new_photo):
    with LISTING_LOCK:
        listing = read_listing(listing_id)
        if not listing:
            return None
        photos = list(listing.get("photos", []))
        if index < len(photos) and photos[index] == old_photo:
            photos[index] = new_photo
        elif old_photo in photos:
            photos[photos.index(old_photo)] = new_photo
        listing["photos"] = photos
        return write_listing(listing)


@app.post("/api/listings/<listing_id>/photos/<int:index>/edit")
def api_photo_edit(listing_id, index):
    payload = request.get_json(silent=True) or {}
    listing = read_listing(listing_id)
    if not listing:
        return jsonify({"error": "not_found"}), 404
    photos = listing.get("photos", [])
    if not 0 <= index < len(photos):
        return jsonify({"error": "bad_index"}), 400
    if listing.get("status") in {"generating", "filled", "published"}:
        return jsonify({"error": "locked"}), 409
    photo = photos[index]
    flags = photo_tools.edit_flags(photo.rsplit("/", 1)[-1])
    enhance = bool(payload.get("enhance", flags["enhance"]))
    white_bg = bool(payload.get("white_bg", flags["white_bg"]))
    try:
        new_photo = photo_edit_variant(photo, enhance, white_bg)
    except photo_tools.BackgroundRemovalUnavailable as exc:
        return jsonify({"error": "rembg_missing", "message": str(exc)}), 501
    except Exception as exc:
        return jsonify({"error": "edit_failed", "message": str(exc)}), 500
    updated = replace_listing_photo(listing_id, index, photo, new_photo)
    return jsonify(listing_for_client(updated))


@app.post("/api/listings/<listing_id>/photos/enhance-all")
def api_photos_enhance_all(listing_id):
    payload = request.get_json(silent=True) or {}
    enhance = bool(payload.get("enhance", True))
    listing = read_listing(listing_id)
    if not listing:
        return jsonify({"error": "not_found"}), 404
    if listing.get("status") in {"generating", "filled", "published"}:
        return jsonify({"error": "locked"}), 409
    changed = 0
    try:
        for index, photo in enumerate(list(listing.get("photos", []))):
            flags = photo_tools.edit_flags(photo.rsplit("/", 1)[-1])
            if flags["enhance"] == enhance:
                continue
            new_photo = photo_edit_variant(photo, enhance, flags["white_bg"])
            replace_listing_photo(listing_id, index, photo, new_photo)
            changed += 1
    except photo_tools.BackgroundRemovalUnavailable as exc:
        return jsonify({"error": "rembg_missing", "message": str(exc)}), 501
    except Exception as exc:
        return jsonify({"error": "edit_failed", "message": str(exc)}), 500
    return jsonify({**listing_for_client(read_listing(listing_id)), "changed": changed})


@app.get("/api/queue")
def api_queue():
    listings = all_listings()
    include_done = request.args.get("all") == "1"
    visible = [
        listing_for_client(listing) for listing in listings
        if include_done or listing_status(listing) in ACTIVE_QUEUE_STATUSES
    ]
    response = make_response(jsonify({"listings": visible, "counts": queue_counts(listings)}))
    response.headers["Cache-Control"] = "no-store, max-age=0"
    return response


@app.get("/api/listings/<listing_id>")
def api_listing_get(listing_id):
    listing = read_listing(listing_id)
    if not listing:
        return jsonify({"error": "not_found"}), 404
    return jsonify(listing_for_client(listing))


@app.patch("/api/listings/<listing_id>")
def api_listing_update(listing_id):
    payload = request.get_json(silent=True) or {}
    with LISTING_LOCK:
        listing = read_listing(listing_id)
        if not listing:
            return jsonify({"error": "not_found"}), 404
        for field in EDITABLE_LISTING_FIELDS:
            if field in payload:
                listing[field] = str(payload[field] or "").strip()
        if "condition" in payload:
            listing["condition"] = normalize_condition(payload["condition"])
        if "category_path" in payload:
            listing["category_path"] = normalize_category_path(payload["category_path"])
            if listing["category_path"]:
                listing["category"] = listing["category_path"][-1]
            exact = catalogs.exact_match(listing["category_path"])
            if exact:
                listing["category_path"] = list(exact["path"])
                listing["catalog_id"] = exact["id"]
                listing["catalog_ids"] = list(exact.get("ids") or [])
            else:
                listing.pop("catalog_id", None)
                listing.pop("catalog_ids", None)
        if "price" in payload:
            listing["price"] = number_or_none(payload["price"])
            listing["price_manual"] = listing["price"] is not None
        if "status" in payload:
            status = str(payload["status"])
            if status not in QUEUE_STATUSES or status == "generating":
                return jsonify({"error": "bad_status"}), 400
            if listing.get("status") == "generating":
                return jsonify({"error": "still_generating"}), 409
            listing["status"] = status
            if status == "published":
                listing["published_at"] = utc_now()
        write_listing(listing)
    return jsonify(listing_for_client(listing))


@app.delete("/api/listings/<listing_id>")
def api_listing_reject(listing_id):
    with LISTING_LOCK:
        listing = read_listing(listing_id)
        if not listing:
            return jsonify({"error": "not_found"}), 404
        listing["status"] = "rejected"
        write_listing(listing)
    return jsonify({"ok": True, "id": listing["id"]})


@app.post("/api/listings/<listing_id>/regenerate")
def api_listing_regenerate(listing_id):
    payload = request.get_json(silent=True) or {}
    with LISTING_LOCK:
        listing = read_listing(listing_id)
        if not listing:
            return jsonify({"error": "not_found"}), 404
        if "notes" in payload:
            listing["notes"] = str(payload["notes"] or "").strip()
        listing["status"] = "generating"
        for key in ("price", "price_manual", "market_status", "needs_regeneration", "catalog_id", "catalog_ids", *MARKET_FIELDS):
            listing.pop(key, None)
        write_listing(listing)
    enqueue_generation(listing["id"])
    return jsonify(listing_for_client(listing))


@app.get("/api/pricing/pending")
def api_pricing_pending():
    pending = [
        {"id": listing["id"], "search_query": listing.get("search_query", ""), "title": listing.get("title", "")}
        for listing in all_listings()
        if listing_status(listing) in {"draft", "approved"}
        and listing.get("market_status") == "waiting"
        and str(listing.get("search_query") or "").strip()
    ]
    return jsonify({"pending": pending})


@app.post("/api/listings/<listing_id>/comparables")
def api_listing_comparables(listing_id):
    payload = request.get_json(silent=True) or {}
    raw_items = payload.get("items") if isinstance(payload.get("items"), list) else []
    items = []
    seen = set()
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").split("?")[0]
        if not valid_vinted_item_url(url) or url in seen:
            continue
        seen.add(url)
        price = number_or_none(item.get("price"))
        items.append({
            "title": str(item.get("title") or "")[:200],
            "price": price,
            "currency": str(item.get("currency") or "zł")[:5],
            "url": url,
            "image": str(item.get("image") or "") if valid_vinted_image_url(item.get("image")) else "",
            "details": [str(line)[:80] for line in (item.get("details") or [])[:6]],
        })
        if len(items) >= PRICING_MAX_COMPARABLES:
            break

    with LISTING_LOCK:
        listing = read_listing(listing_id)
        if not listing:
            return jsonify({"error": "not_found"}), 404
        if listing.get("status") == "generating":
            return jsonify({"error": "still_generating"}), 409
        listing["market_comparables"] = items
        listing["market_search_url"] = str(payload.get("search_url") or "")
        listing["market_status"] = "pricing" if items else "no_results"
        write_listing(listing)
    if items:
        enqueue_pricing(listing["id"])
    return jsonify({"ok": True, "count": len(items), "market_status": listing["market_status"]})


@app.post("/api/listings/<listing_id>/reprice")
def api_listing_reprice(listing_id):
    payload = request.get_json(silent=True) or {}
    with LISTING_LOCK:
        listing = read_listing(listing_id)
        if not listing:
            return jsonify({"error": "not_found"}), 404
        if "search_query" in payload:
            listing["search_query"] = str(payload["search_query"] or "").strip()[:80]
        if payload.get("reset_manual_price"):
            listing.pop("price_manual", None)
        listing["market_status"] = "waiting" if listing.get("search_query") else ""
        write_listing(listing)
    return jsonify(listing_for_client(listing))


@app.post("/api/queue/approve-all")
def api_queue_approve_all():
    approved = 0
    with LISTING_LOCK:
        for listing in all_listings():
            if listing.get("status") == "draft" and not listing.get("ai_error"):
                listing["status"] = "approved"
                write_listing(listing)
                approved += 1
    return jsonify({"approved": approved, "counts": queue_counts()})


@app.post("/api/queue/claim")
def api_queue_claim():
    """Bierze najstarszy zatwierdzony przedmiot i oznacza go jako wypelniany w formularzu Vinted."""
    with LISTING_LOCK:
        approved = [listing for listing in all_listings() if listing.get("status") == "approved"]
        if not approved:
            return jsonify({"error": "queue_empty", "counts": queue_counts()}), 404
        listing = approved[0]
        if not listing.get("catalog_id"):
            # starsze ogloszenia: dopasuj kategorie do prawdziwego drzewa Vinted przed wypelnieniem
            try:
                leaf = resolve_catalog(listing)
            except Exception as exc:
                leaf = None
                print(f"Nie dopasowano kategorii: {exc}")
            if leaf:
                listing["category_path"] = list(leaf["path"])
                listing["category"] = leaf["path"][-1]
                listing["catalog_id"] = leaf["id"]
                listing["catalog_ids"] = list(leaf.get("ids") or [])
        listing["status"] = "filled"
        listing["filled_at"] = utc_now()
        write_listing(listing)
        remaining = len(approved) - 1
    return jsonify({**listing_for_client(listing), "remaining": remaining})


@app.get("/api/latest")
def api_latest():
    listing = load_latest_listing()
    if not listing:
        return jsonify({"error": "no_listing"}), 404
    response = make_response(jsonify(listing_for_client(listing)))
    response.headers["Cache-Control"] = "no-store, max-age=0"
    return response


@app.delete("/api/latest")
def api_latest_delete():
    listing = load_latest_listing()
    if not listing:
        return jsonify({"deleted": False, "error": "no_listing"}), 404

    listing_id = secure_filename(str(listing.get("id") or ""))
    LISTING_CLEAR_FILE.touch()
    return jsonify({"deleted": True, "id": listing_id})


def photos_zip_response(listing, download_name="vinted-zdjecia.zip"):
    memory_file = BytesIO()
    with ZipFile(memory_file, "w", ZIP_DEFLATED) as archive:
        client_listing = listing_for_client(listing)
        for index, photo in enumerate(client_listing.get("photos", []), start=1):
            path = OPTIMIZED_DIR / photo.removeprefix("/optimized/")
            if path.exists():
                archive.write(path, f"{index:02d}-{path.name}")

    memory_file.seek(0)
    return send_file(
        memory_file,
        mimetype="application/zip",
        as_attachment=True,
        download_name=download_name,
    )


@app.get("/api/latest/photos.zip")
def latest_photos_zip():
    listing = load_latest_listing()
    if not listing:
        return jsonify({"error": "no_listing"}), 404
    return photos_zip_response(listing)


@app.get("/api/listings/<listing_id>/photos.zip")
def listing_photos_zip(listing_id):
    listing = read_listing(listing_id)
    if not listing:
        return jsonify({"error": "not_found"}), 404
    return photos_zip_response(listing, f"vinted-{secure_filename(listing_id)}.zip")


@app.get("/api/wardrobe")
def api_wardrobe():
    response = make_response(jsonify(load_wardrobe()))
    response.headers["Cache-Control"] = "no-store, max-age=0"
    return response


@app.post("/api/wardrobe/import")
def api_wardrobe_import():
    payload = request.get_json(silent=True) or {}
    items = payload.get("items") or []
    if not isinstance(items, list):
        return jsonify({"error": "items_must_be_list"}), 400
    active_items = [item for item in items if not item_is_sold(item)]
    data = save_wardrobe_import(active_items, str(payload.get("source_url") or ""))
    return jsonify({
        "imported": len(active_items),
        "skipped_sold": len(items) - len(active_items),
        "total": len(data["items"]),
        **data,
    })


@app.delete("/api/wardrobe/item")
def api_wardrobe_delete_item():
    payload = request.get_json(silent=True) or {}
    key = str(payload.get("key") or "").strip()
    if not key:
        return jsonify({"error": "missing_key"}), 400

    if not remove_wardrobe_item_by_key(key):
        return jsonify({"error": "not_found"}), 404
    return jsonify({"deleted": True, "total": len(load_wardrobe().get("items", []))})


@app.get("/api/relist/queue")
def api_relist_queue():
    data = load_relist_queue()
    response = make_response(jsonify({
        "jobs": [relist_job_for_client(job) for job in data.get("jobs", [])],
        "updated_at": data.get("updated_at"),
    }))
    response.headers["Cache-Control"] = "no-store, max-age=0"
    return response


@app.post("/api/relist/queue")
def api_relist_queue_add():
    payload = request.get_json(silent=True) or {}
    keys = payload.get("keys") or []
    if not isinstance(keys, list) or not keys:
        return jsonify({"error": "missing_keys"}), 400
    requested_list = list(dict.fromkeys(str(key).strip() for key in keys[:30] if str(key).strip()))
    requested = set(requested_list)
    available = {
        item_key(item): item
        for item in load_wardrobe().get("items", [])
        if not item_is_sold(item) and valid_vinted_item_url(item.get("url"))
    }
    missing = sorted(requested - set(available))
    if missing:
        return jsonify({"error": "items_not_found_or_inactive", "keys": missing}), 404

    data = load_relist_queue()
    active_keys = {
        item_key(job.get("source") or {})
        for job in data.get("jobs", [])
        if job.get("status") in {"queued", "prepared", "published"}
    }
    created = []
    for key in requested_list:
        if key in active_keys:
            continue
        job = {
            "id": datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S") + "-" + uuid.uuid4().hex[:8],
            "source": available[key],
            "status": "queued",
            "created_at": utc_now(),
            "prepared_at": None,
            "published_at": None,
            "deleted_at": None,
            "new_url": "",
            "listing_id": "",
            "photo_count": 0,
            "error": "",
        }
        data["jobs"].append(job)
        created.append(job)
    save_relist_queue(data)
    return jsonify({
        "created": len(created),
        "skipped_existing": len(requested) - len(created),
        "jobs": [relist_job_for_client(job) for job in data["jobs"]],
    })


@app.get("/api/relist/next")
def api_relist_next():
    job = next((job for job in load_relist_queue().get("jobs", []) if job.get("status") == "queued"), None)
    if not job:
        return jsonify({"error": "no_queued_relist"}), 404
    return jsonify(relist_job_for_client(job))


@app.post("/api/relist/capture/<job_id>")
def api_relist_capture(job_id):
    payload = request.get_json(silent=True) or {}
    data = load_relist_queue()
    job = relist_job(data, secure_filename(job_id))
    if not job:
        return jsonify({"error": "job_not_found"}), 404
    if job.get("status") != "queued":
        return jsonify({"error": "job_not_queued", "status": job.get("status")}), 409
    source = job.get("source") or {}
    page_url = str(payload.get("url") or source.get("url") or "")
    if not same_vinted_item(page_url, source.get("url")):
        return jsonify({"error": "captured_wrong_item"}), 400

    try:
        photos = download_relist_photos(job["id"], payload.get("photos") or [])
    except (OSError, ValueError, requests.RequestException) as exc:
        job["error"] = f"photo_download_failed: {exc}"
        save_relist_queue(data)
        return jsonify({"error": "photo_download_failed", "details": str(exc)}), 502
    if not photos:
        return jsonify({"error": "no_vinted_photos_detected"}), 400

    title = str(payload.get("title") or source.get("title") or "").strip()
    description = str(payload.get("description") or "").strip()
    if not title or not description:
        return jsonify({"error": "missing_title_or_description"}), 400
    details = payload.get("details") if isinstance(payload.get("details"), dict) else {}
    price = payload.get("price") if isinstance(payload.get("price"), (int, float)) else source.get("price")
    category_path = payload.get("category_path") if isinstance(payload.get("category_path"), list) else []
    listing = save_listing({
        "status": "relist",
        "title": title,
        "description": description,
        "category": str(payload.get("category") or details.get("category") or (category_path[-1] if category_path else "")).strip(),
        "category_path": category_path,
        "brand": str(payload.get("brand") or details.get("brand") or "").strip(),
        "size": str(payload.get("size") or details.get("size") or "").strip(),
        "condition": str(payload.get("condition") or details.get("condition") or "").strip(),
        "material": str(payload.get("material") or details.get("material") or "").strip(),
        "color": str(payload.get("color") or details.get("color") or "").strip(),
        "language": str(payload.get("language") or details.get("language") or details.get("language_book") or "").strip(),
        "author": str(payload.get("author") or details.get("author") or "").strip(),
        "book_title": str(payload.get("book_title") or details.get("book_title") or "").strip(),
        "isbn": str(payload.get("isbn") or details.get("isbn") or details.get("isbn_nav") or "").strip(),
        "price": price,
        "price_currency": str(payload.get("currency") or source.get("currency") or "PLN").strip(),
        "details": details,
        "notes": "",
        "photos": photos,
        "relist_job_id": job["id"],
        "relist_source_url": source.get("url", ""),
        "ai_provider": "copied_from_vinted",
        "ai_model": "none",
    })
    job.update({
        "status": "prepared",
        "prepared_at": utc_now(),
        "listing_id": listing["id"],
        "photo_count": len(photos),
        "error": "",
    })
    save_relist_queue(data)
    return jsonify({"job": relist_job_for_client(job), "listing": listing_for_client(listing)})


@app.post("/api/relist/job/<job_id>/published")
def api_relist_published(job_id):
    payload = request.get_json(silent=True) or {}
    new_url = str(payload.get("new_url") or "").split("?")[0].rstrip("/")
    data = load_relist_queue()
    job = relist_job(data, secure_filename(job_id))
    if not job:
        return jsonify({"error": "job_not_found"}), 404
    if job.get("status") not in {"prepared", "published"}:
        return jsonify({"error": "job_not_prepared", "status": job.get("status")}), 409
    if not valid_vinted_item_url(new_url) or same_vinted_item(new_url, (job.get("source") or {}).get("url")):
        return jsonify({"error": "invalid_or_old_listing_url"}), 400
    job.update({"status": "published", "published_at": utc_now(), "new_url": new_url})
    save_relist_queue(data)
    return jsonify({"job": relist_job_for_client(job)})


@app.post("/api/relist/job/<job_id>/source-deleted")
def api_relist_source_deleted(job_id):
    data = load_relist_queue()
    job = relist_job(data, secure_filename(job_id))
    if not job:
        return jsonify({"error": "job_not_found"}), 404
    if job.get("status") != "published":
        return jsonify({"error": "new_listing_not_confirmed", "status": job.get("status")}), 409
    removed = remove_wardrobe_item_by_key(item_key(job.get("source") or {}))
    job.update({"status": "deleted", "deleted_at": utc_now(), "removed_from_dashboard": removed})
    save_relist_queue(data)
    return jsonify({"job": relist_job_for_client(job)})


@app.post("/api/relist/job/<job_id>/error")
def api_relist_error(job_id):
    payload = request.get_json(silent=True) or {}
    data = load_relist_queue()
    job = relist_job(data, secure_filename(job_id))
    if not job:
        return jsonify({"error": "job_not_found"}), 404
    job["error"] = str(payload.get("error") or "unknown_error")[:500]
    save_relist_queue(data)
    return jsonify({"job": relist_job_for_client(job)})


@app.delete("/api/relist/job/<job_id>")
def api_relist_cancel(job_id):
    data = load_relist_queue()
    job = relist_job(data, secure_filename(job_id))
    if not job:
        return jsonify({"error": "job_not_found"}), 404
    if job.get("status") in {"published", "deleted"}:
        return jsonify({"error": "completed_job_cannot_be_cancelled"}), 409
    job.update({"status": "cancelled", "cancelled_at": utc_now()})
    save_relist_queue(data)
    return jsonify({"job": relist_job_for_client(job)})


@app.get("/uploads/<batch>/<filename>")
def uploads(batch, filename):
    return send_from_directory(UPLOAD_DIR / secure_filename(batch), filename)


@app.get("/optimized/<batch>/<filename>")
def optimized_uploads(batch, filename):
    path = OPTIMIZED_DIR / secure_filename(batch) / secure_filename(filename)
    if not path.exists():
        original_name = Path(filename).with_suffix("").name
        for candidate in (UPLOAD_DIR / secure_filename(batch)).glob(f"{original_name}.*"):
            optimized_photo_path(f"/uploads/{secure_filename(batch)}/{candidate.name}")
            break
    return send_from_directory(OPTIMIZED_DIR / secure_filename(batch), secure_filename(filename))


@app.post("/api/regenerate/<listing_id>")
def regenerate(listing_id):
    listing_path = LISTING_DIR / f"{secure_filename(listing_id)}.json"
    if not listing_path.exists():
        return jsonify({"error": "not_found"}), 404
    current = json.loads(listing_path.read_text(encoding="utf-8"))
    image_paths = [UPLOAD_DIR / photo.removeprefix("/uploads/") for photo in current.get("photos", [])]
    notes = request.json.get("notes", current.get("notes", "")) if request.is_json else current.get("notes", "")
    draft = generate_listing([p for p in image_paths if p.exists()], notes)
    updated = save_listing({**draft, "notes": notes, "photos": current.get("photos", [])})
    return jsonify(updated)


if __name__ == "__main__":
    ensure_generation_worker()
    print(f"Panel: http://127.0.0.1:{APP_PORT}")
    print(f"Kolejka: http://127.0.0.1:{APP_PORT}/queue")
    print(f"Telefon/QR: {public_base_url()}/m/{SESSION_TOKEN}")
    app.run(host=APP_HOST, port=APP_PORT, debug=False)
