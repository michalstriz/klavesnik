# Klávesník

**Klávesník** je nástroj pro Windows, který automaticky píše zadaný text do aktivního okna. Umožňuje nastavit rychlost psaní, přidat překlepy a načíst text přímo z obrazovky pomocí OCR.

🌐 **Webová stránka:** [klavesnik.lovable.app](https://klavesnik.lovable.app/)

## 🚀 Funkce

- **Automatické psaní textu** – aplikace zadává text do právě aktivního okna.
- **Nastavitelná rychlost** – rychlost lze určit v úhozech za minutu nebo nastavit celkovou dobu psaní.
- **Překlepy** – možnost nastavit počet chyb
- **Přirozenější průběh psaní** – možnost zapnout kolísání rychlosti a nepravidelné prodlevy mezi znaky.
- **Odpočet před začátkem** – čas na přepnutí do cílového okna.
- **Načtení textu z obrazovky (OCR)** – označ oblast obrazovky a aplikace se pokusí rozpoznat text.
- **Výběr OCR modelu** – k dispozici jsou modely TINY, SMALL a MEDIUM.
- **Světlý a tmavý motiv**.
- **Ukládání nastavení** – nastavení se ukládá do souboru `config.json`.
- **Automatické aktualizace** – aplikace kontroluje dostupné verze a umí stáhnout a nainstalovat aktualizaci.

## ✅ Požadavky

- Windows
- Python 3.11 - 3.14
- Připojení k internetu při instalaci závislostí, prvním načtení OCR modelu a kontrole aktualizací

## ▶️ Instalace a spuštění

1. Stáhni tento repozitář.
2. Rozbal projekt do složky.
3. Spusť soubor `start.bat`.

Spouštěcí skript automaticky vytvoří virtuální prostředí `venv`, nainstaluje balíčky z `requirements.txt` a spustí aplikaci.

> Při prvním spuštění může instalace závislostí a načítání OCR modelu chvíli trvat.

## ✨ Použití

1. Spusť Klávesník.
2. Vlož, napiš nebo načti pomocí OCR text, který chceš napsat.
3. Nastav rychlost nebo dobu psaní a požadovaný počet chyb.
4. Podle potřeby uprav další volby.
5. Klikni na **Start**.
6. Během odpočtu přepni do okna, do kterého chceš text napsat.

Psaní lze přerušit klávesou **ESC**.

### 📸 Načtení textu pomocí OCR

1. Klikni na **Načíst z obrazovky (OCR)**.
2. Tažením myši označ oblast obsahující text.
3. Aplikace se pokusí text rozpoznat a vloží ho do textového pole.

Rozpoznávání závisí na kvalitě a čitelnosti předlohy. Výsledek je vhodné před spuštěním zkontrolovat.

### ⚙️ Nastavení

V nabídce nastavení lze upravit:

- rozsah náhodně volené rychlosti při spuštění
- rozsah náhodně voleného počtu chyb
- světlý nebo tmavý motiv
- OCR model
- automatickou kontrolu aktualizací
- maximální velikost obrazu pro OCR
- debug režim s podrobnými výpisy do terminálu

## 📦 Závislosti

Závislosti jsou uvedeny v souboru [`requirements.txt`](requirements.txt) a instalují se automaticky při spuštění:

- [CustomTkinter](https://customtkinter.tomschimansky.com/)
- [pynput](https://pynput.readthedocs.io/)
- [mss](https://python-mss.readthedocs.io/)
- [Pillow](https://python-pillow.org/)
- [NumPy](https://numpy.org/)
- [RapidOCR](https://github.com/RapidAI/RapidOCR)
- [ONNX Runtime](https://onnxruntime.ai/)

## 📁 Struktura projektu

| Soubor | Popis |
| --- | --- |
| `gui.py` | Grafické rozhraní aplikace |
| `psani.py` | Plánování a simulace psaní textu |
| `ocr.py` | Rozpoznávání textu z obrázku |
| `updater.py` | Kontrola a stahování aktualizací |
| `apply_update.py` | Bezpečné použití stažené aktualizace |
| `start.bat` | Vytvoření prostředí, instalace závislostí a spuštění |
| `requirements.txt` | Seznam Python závislostí |
