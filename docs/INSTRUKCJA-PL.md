# Vinted Listing Assistant

Lokalny asystent do przygotowywania ogloszen Vinted.

Program dziala tak:

1. Na komputerze uruchamiasz lokalny panel.
2. Panel pokazuje kod QR.
3. Telefonem skanujesz QR i wysylasz zdjecia produktu.
4. AI przygotowuje roboczy tytul i opis ogloszenia.
5. W Chrome otwierasz formularz dodawania przedmiotu na Vinted.
6. Rozszerzenie Chrome wkleja najnowsze dane do formularza.
7. Sprawdzasz wszystko recznie i sam klikasz publikacje.

Program nie publikuje ogloszen samodzielnie i nie omija zabezpieczen Vinted.

## 1. Pierwsze uruchomienie

Otworz PowerShell w folderze projektu:

```text
C:\...\vinted-listing-assistant
```

Najprosciej:

1. Otworz folder `vinted bot` w Eksploratorze plikow.
2. Kliknij pasek adresu u gory.
3. Wpisz `powershell`.
4. Nacisnij Enter.

Potem wpisz po kolei:

```powershell
py -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
Copy-Item .env.example .env
notepad .env
```

Otworzy sie Notatnik z plikiem `.env`.

Wpisz tam swoj klucz OpenAI:

```env
OPENAI_API_KEY=tu_wklej_swoj_klucz
OPENAI_MODEL=gpt-4.1-mini
APP_HOST=0.0.0.0
APP_PORT=8765
```

Zapisz plik i zamknij Notatnik.

Bez klucza OpenAI aplikacja nadal sie uruchomi, ale zrobi tylko prosty opis testowy bez analizy zdjec.

## 2. Uruchomienie aplikacji

W PowerShell wpisz:

```powershell
.\.venv\Scripts\python app.py
```

Powinienes zobaczyc cos podobnego:

```text
Panel: http://127.0.0.1:8765
Telefon/QR: http://192.168.x.x:8765/m/xxxxxxxxxx
```

Nie zamykaj tego okna PowerShell. To jest uruchomiony serwer aplikacji.

Na komputerze otworz w przegladarce:

```text
http://127.0.0.1:8765
```

Zobaczysz panel z kodem QR.

## 3. Wysylanie zdjec z telefonu

Telefon i komputer musza byc w tej samej sieci Wi-Fi.

1. Otworz panel na komputerze: `http://127.0.0.1:8765`.
2. Zeskanuj kod QR telefonem.
3. Na telefonie wybierz zdjecia produktu.
4. W polu notatek wpisz informacje, ktorych AI moze nie odczytac ze zdjec, na przyklad:

```text
Zara, rozmiar M, zalozona 2 razy, bez wad
```

Jesli chcesz, zeby opis mial sekcje z wymiarami, dopisz je w notatkach:

```text
Nike, bluza vintage/Y2K, stan bardzo dobry.
Szerokosc pod pachami 51 cm, dlugosc calkowita 70 cm, rekaw od pachy 46 cm.
```

5. Kliknij `Wyslij i wygeneruj opis`.
6. Po chwili na telefonie i w panelu komputera pojawi sie wygenerowany szkic.

Najlepsze efekty beda, gdy dodasz:

- zdjecie przodu,
- zdjecie tylu,
- metke z marka i rozmiarem,
- zblizenia wad, jesli sa,
- notatke z rozmiarem, stanem i marka.

## 4. Instalacja rozszerzenia Chrome

Ten krok robisz raz.

1. Otworz Chrome.
2. Wejdz na:

```text
chrome://extensions
```

3. W prawym gornym rogu wlacz `Developer mode`.
4. Kliknij `Load unpacked` albo `Zaladuj rozpakowane`.
5. Wybierz folder:

```text
C:\...\vinted-listing-assistant\extension
```

6. Na pasku rozszerzen Chrome powinna pojawic sie ikonka `Vinted Listing Assistant`.

## 5. Wypelnianie ogloszenia na Vinted

1. Upewnij sie, ze lokalna aplikacja nadal dziala w PowerShell.
2. Wygeneruj ogloszenie przez telefon albo panel.
3. W Chrome otworz Vinted.
4. Przejdz do formularza dodawania przedmiotu.
5. Kliknij ikonke rozszerzenia `Vinted Listing Assistant`.
6. Kliknij `Fill active Vinted tab`.
7. Sprawdz formularz na Vinted.
8. Uzupelnij pola, ktorych nie udalo sie rozpoznac automatycznie.
9. Dopiero po sprawdzeniu kliknij publikacje recznie.

Rozszerzenie probuje wypelnic:

- zdjecia,
- tytul,
- opis,
- marke,
- kolor.

Niektore pola Vinted, na przyklad kategoria, rozmiar, stan albo cena, moga wymagac recznego klikniecia, bo Vinted czesto uzywa wlasnych kontrolek zamiast zwyklych pol formularza.

## 6. Codzienne korzystanie

Po pierwszej konfiguracji zwykle wystarczy:

```powershell
.\.venv\Scripts\python app.py
```

Potem:

1. Otwierasz `http://127.0.0.1:8765`.
2. Skanujesz QR telefonem.
3. Wysylasz zdjecia.
4. Otwierasz formularz Vinted.
5. Klikasz rozszerzenie.
6. Sprawdzasz i publikujesz.

## Kolejka – wystawianie wielu przedmiotow (od wersji 0.4)

To glowny tryb przy duzej ilosci rzeczy. Zdjecia wysylasz seriami, AI opisuje je w tle, a Ty tylko sprawdzasz i klikasz "Dodaj" na Vinted.

1. Uruchom aplikacje (`.\.venv\Scripts\python app.py`) i otworz kolejke:

```text
http://127.0.0.1:8765/queue
```

2. Zeskanuj QR telefonem. Kazde wyslanie to jeden przedmiot. Po wyslaniu formularz od razu czeka na nastepny, nie musisz czekac na AI.
3. W kolejce pojawiaja sie karty. AI uzupelnia tytul, opis, pelna sciezke kategorii, marke, rozmiar, stan, kolor, material i cene.
4. Popraw, co trzeba (zmiany zapisuja sie same), i kliknij `Zatwierdz` albo `Zatwierdz wszystkie szkice`.
   Szkice z bledem AI nie sa zatwierdzane hurtowo, sprawdz je recznie.
5. Na Vinted otworz formularz `Sprzedaj` (`vinted.pl/items/new`).
6. W rozszerzeniu kliknij `Wypelnij nastepny z kolejki`.
7. Sprawdz formularz i sam kliknij `Dodaj`.
8. W rozszerzeniu kliknij `Opublikowane → nowy formularz` i wroc do kroku 6.

Jesli nie chcesz teraz wystawiac przedmiotu z formularza, kliknij `Nie wystawiam – wroc do kolejki`.
Jesli Vinted nie przyjmie zdjec, rozszerzenie pokaze link do ZIP-a z ich zdjeciami (jest tez przycisk `Zdjecia ZIP` na karcie).

Stare ogloszenia sprzed wersji 0.4 nie trafiaja do kolejki.

## Poprawianie zdjec i biale tlo

Jednorazowo (po aktualizacji) zainstaluj nowe biblioteki:

```powershell
.\.venv\Scripts\pip install -r requirements.txt
```

W kolejce:
- `✨ Popraw zdjecia` na karcie albo `✨ Popraw zdjecia we wszystkich` na gorze: delikatna korekta jasnosci, kontrastu, balansu bieli i ostrosci. Przedmiot nie jest retuszowany.
- Przycisk `✨` na zdjeciu wlacza lub wylacza poprawe tylko tego zdjecia.
- Przycisk `⬜` na zdjeciu daje biale tlo (wyciecie przedmiotu, lokalnie, bez kosztow). Najlepiej dziala na zdjeciu calego przedmiotu, slabo na zblizeniach metek.
  Pierwsze uzycie pobiera model (~180 MB) i trwa okolo minuty, kolejne kilka sekund.
- `👁` otwiera oryginal. Oryginaly nigdy nie sa nadpisywane, poprawki mozna cofnac.

Zgodnie z zasadami Vinted zdjecia maja pokazywac rzeczywisty stan przedmiotu - nie ukrywaj wad.

## Tryb partii – wszystkie zdjecia naraz

Na telefonie (po zeskanowaniu QR) wybierz `Cala partia` i zaznacz zdjecia wielu przedmiotow naraz (do 200).
Telefon zmniejsza zdjecia i wysyla je paczkami, a potem AI dzieli je na osobne przedmioty.

- Z Claude (`AI_PROVIDER=claude` + klucz): Claude oglada miniatury i grupuje zdjecia po przedmiotach.
- Bez Claude: podzial po czasie zrobienia zdjec (przerwa ponad 60 s = nowy przedmiot).

Zeby podzial byl trafny: fotografuj przedmioty po kolei, zaznaczaj zdjecia w kolejnosci robienia,
a przy bardzo podobnych rzeczach zrob przed kazda zdjecie kartki z numerem (AI potraktuje je jako separator).

Jesli zdjecie trafilo do zlego przedmiotu, w kolejce uzyj listy `⇄ Przenies` na zdjeciu
(do innego przedmiotu albo `Nowy przedmiot`), a potem kliknij `Generuj ponownie` przy zmienionych kartach.

## Claude jako AI i wycena z ofert Vinted (od wersji 0.5)

### Wlaczenie Claude

1. Zaloz klucz API na https://console.anthropic.com (Settings > API Keys) i doladuj konto.
2. Dopisz do pliku `.env`:

```env
AI_PROVIDER=claude
ANTHROPIC_API_KEY=tu_wklej_klucz
ANTHROPIC_MODEL=claude-sonnet-5-5
```

Tanszy wariant: `ANTHROPIC_MODEL=claude-haiku-5-5`. Ollama i OpenAI nadal dzialaja jak wczesniej (`AI_PROVIDER=ollama` / `openai`).

### Wycena z rynku

Po wygenerowaniu szkicu AI zapisuje fraze wyszukiwania (np. `Nike Dunk Low 44`).

1. W rozszerzeniu kliknij `Wycen szkice z ofert Vinted`.
2. Rozszerzenie w karcie w tle wyszukuje kazda fraze na Vinted, spokojnym tempem (kilka sekund przerwy), maksymalnie 25 przedmiotow na raz.
3. Claude wybiera oferty naprawde podobne (ta sama marka, model, rozmiar), uwzglednia stan i ustawia cene. Bez klucza Claude liczona jest zwykla mediana.
4. Na karcie w kolejce widac, ile ofert pasowalo, link do wyszukiwania i liste pasujacych ofert.

Cena wpisana recznie nie jest nadpisywana. `Wycen ponownie` pozwala zmienic fraze wyszukiwania.
Pamietaj: to ceny wystawienia aktywnych ofert, nie ceny sprzedazy.

## Dashboard szafy Vinted

Dashboard dziala na podstawie Twojej aktualnej szafy Vinted zaimportowanej z otwartej strony przez rozszerzenie Chrome.

1. Uruchom lokalna aplikacje.
2. Otworz dashboard:

```text
http://127.0.0.1:8765/dashboard
```

3. W Chrome otworz swoja szafe/profil Vinted.
4. Przewin strone szafy, zeby Vinted zaladowal wszystkie przedmioty, ktore chcesz policzyc.
5. Kliknij ikonke rozszerzenia `Vinted Listing Assistant`.
6. Kliknij `Import visible wardrobe`.
7. Wroc do dashboardu i kliknij `Odswiez`.

Dashboard pokazuje srednia cene, laczna wartosc szafy, szacowana marze i praktyczne wskazowki. Marza jest szacunkiem z ustawien w dashboardzie, bo Vinted nie pokazuje w publicznej szafie Twojego realnego kosztu zakupu.

## Odswiezanie wybranych ogloszen

Funkcja kopiuje dane i zdjecia starego ogloszenia do nowego formularza. Publikacje oraz usuniecie starego ogloszenia zatwierdzasz osobno, zeby blad formularza nie spowodowal utraty oferty.

Po aktualizacji kodu przeladuj rozszerzenie:

1. Otworz `chrome://extensions`.
2. Przy `Vinted Listing Assistant` kliknij ikone przeladowania.
3. Uruchom ponownie lokalna aplikacje, zeby zaladowala nowe API.

Codzienny proces:

1. Otworz dashboard `http://127.0.0.1:8765/dashboard`.
2. Zaznacz checkboxy przy ogloszeniach, ktore chcesz odswiezyc.
3. Kliknij `Odswiez wybrane`.
4. Otworz rozszerzenie Chrome i kliknij `Przygotuj nastepne odswiezenie`.
5. Rozszerzenie otworzy stare ogloszenie, skopiuje dane i zdjecia, a nastepnie otworzy nowy formularz Vinted.
6. Sprawdz tytul, opis, zdjecia, kategorie, rozmiar, stan, material, kolor oraz cene.
7. Opublikuj nowe ogloszenie recznie i pozostaw otwarta jego strone.
8. Otworz rozszerzenie i kliknij `Po publikacji: usun stare`.
9. Potwierdz komunikat. Rozszerzenie sprawdzi, czy otwarta jest inna, nowa oferta, i dopiero wtedy sprobuje usunac stara.
10. Dla kolejnych zaznaczonych ofert ponownie klikaj `Przygotuj nastepne odswiezenie`.

Jesli Vinted zmieni nazwe lub polozenie przycisku usuwania, rozszerzenie zatrzyma proces i otworzy stare ogloszenie. Wtedy usun je recznie, zamiast klikac przypadkowy element strony.
Po recznym usunieciu w dashboardzie kliknij `Stare usuniete recznie`, aby zamknac zadanie i usunac stara pozycje z tabeli.

## Jesli Vinted nie przyjmie zdjec z rozszerzenia

Vinted czasem blokuje programowe dodawanie zdjec, mimo ze opis i tytul wypelniaja sie poprawnie.

Wtedy:

1. W panelu bota kliknij `Pobierz zdjecia`.
2. Rozpakuj pobrany plik ZIP.
3. Na Vinted kliknij `Dodaj zdjecia`.
4. Wybierz rozpakowane zdjecia recznie.

Opis, tytul i hashtagi nadal mozesz wklejac rozszerzeniem.

## 7. Najczestsze problemy

### Telefon nie otwiera strony z QR

Sprawdz:

- czy telefon i komputer sa w tej samej sieci Wi-Fi,
- czy PowerShell z aplikacja nadal jest wlaczony,
- czy Windows Firewall nie blokuje Pythona,
- czy uzywasz aktualnego kodu QR po restarcie aplikacji.

Po kazdym restarcie aplikacji link z QR moze miec nowy kod na koncu.

### AI nie generuje opisu ze zdjec

Sprawdz plik `.env`:

```env
OPENAI_API_KEY=...
```

Jesli klucza nie ma, aplikacja robi tylko prosty opis awaryjny.

### Rozszerzenie nie wypelnia formularza

Sprawdz:

- czy aplikacja dziala pod `http://127.0.0.1:8765`,
- czy najpierw wygenerowales ogloszenie,
- czy jestes na stronie formularza dodawania przedmiotu Vinted,
- czy rozszerzenie zostalo zaladowane z folderu `extension`.

Vinted moze zmieniac wyglad formularza. Wtedy czesc pol trzeba uzupelnic recznie albo poprawic selektory w `extension/content.js`.

### Port jest zajety

Jesli port `8765` jest zajety, zmien w `.env`:

```env
APP_PORT=8766
```

Potem uruchom aplikacje ponownie.

## 8. Bezpieczenstwo

- Nie wrzucaj pliku `.env` publicznie, bo zawiera klucz API.
- Opisy AI traktuj jako szkic, nie jako gotowa prawde.
- Sprawdz marke, rozmiar, stan, wady i cene przed publikacja.
- Uzywaj narzedzia zgodnie z regulaminem Vinted.
