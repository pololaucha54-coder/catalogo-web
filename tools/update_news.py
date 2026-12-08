#!/usr/bin/env python3
"""Genera noticias.json a partir de feeds RSS/Atom públicos."""
import json
import re
from html.parser import HTMLParser
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from html import unescape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "noticias.json"
MAX_PER_FEED = 18
MAX_TOTAL = 70
USER_AGENT = "ArcadeNewsBot/1.0 (+GitHub Actions)"

FEEDS = [
    {
        "name": "Time Extension",
        "url": "https://www.timeextension.com/feeds/news",
        "category": "RETRO / CREATIVIDAD CASERA",
    },
    {
        "name": "GBAtemp",
        "url": "https://rss-index.gbatemp.net/official.rss",
        "category": "TRUCOS Y CREATIVIDAD CASERA",
    },
    {
        "name": "Indie Retro News",
        "url": "https://www.indieretronews.com/feeds/posts/default",
        "category": "RETRO / INDEPENDIENTES",
    },
    {
        "name": "RetroRGB",
        "url": "https://retrorgb.com/feed",
        "category": "HARDWARE / MODIFICACIONES",
    },
]

# Filtro temático: se descartan noticias generales sin relación con el proyecto.
KEYWORDS = re.compile(
    r"\b(retro|classic|homebrew|hack|hacking|modding|modded|modification|"
    r"firmware|custom firmware|cfw|jailbreak|exploit|emulat|rom hack|"
    r"romhack|translation patch|fan translation|preserv|playstation|"
    r"\bps[12345]\b|xbox|nintendo|sega|game boy|gameboy|gba|nds|"
    r"switch|wii|dreamcast|saturn|mega drive|genesis|super nintendo|"
    r"\bsnes\b|\bnes\b|arcade|amiga|commodore|atari|homebrew game|"
    r"recompil|decompil|bios|fpga|flashcart|flash cart|loader|"
    r"payload|brew|console mod|modchip|retroarch|pcsx2|rpcs3|"
    r"duckstation|dolphin emulator|vita|ps vita|3ds|wii u)\b",
    re.IGNORECASE,
)

def clean(value):
    if not value:
        return ""
    value = re.sub(r"<[^>]+>", " ", value)
    value = unescape(value)
    return re.sub(r"\s+", " ", value).strip()

def child_text(node, names):
    for name in names:
        found = node.find(name)
        if found is not None and found.text:
            return found.text.strip()
    return ""

def parse_date(value):
    if not value:
        return ""
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    except Exception:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()
        except Exception:
            return ""

def translate(text):
    """Traduce al español con Apertium y usa MyMemory como respaldo."""
    text = clean(text)
    if not text:
        return ""
    # Apertium ofrece traducción pública inglés -> español sin clave.
    try:
        params = urllib.parse.urlencode({
            "langpair": "eng|spa",
            "q": text[:1800],
        })
        req = urllib.request.Request(
            "https://apertium.org/apy/translate?" + params,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=20) as response:
            data = json.loads(response.read().decode("utf-8"))
        translated = data.get("responseData", {}).get("translatedText", "")
        if data.get("responseStatus") == 200 and translated.strip():
            return clean(translated)
    except Exception as exc:
        print("Apertium no disponible:", str(exc)[:180])

    # Respaldo: MyMemory limita cada consulta a unos 500 bytes.
    try:
        chunks = []
        remaining = text
        while remaining:
            piece = remaining[:450]
            if len(remaining) > 450:
                cut = piece.rfind(" ")
                if cut > 250:
                    piece = piece[:cut]
            params = urllib.parse.urlencode({
                "q": piece,
                "langpair": "en|es",
            })
            req = urllib.request.Request(
                "https://api.mymemory.translated.net/get?" + params,
                headers={"User-Agent": USER_AGENT, "Accept": "application/json"}
            )
            with urllib.request.urlopen(req, timeout=20) as response:
                data = json.loads(response.read().decode("utf-8"))
            translated = data.get("responseData", {}).get("translatedText", "")
            if data.get("responseStatus") != 200 or not translated.strip():
                return None
            chunks.append(clean(translated))
            remaining = remaining[len(piece):].lstrip()
            time.sleep(0.4)
        return " ".join(chunks).strip() or None
    except Exception as exc:
        print("MyMemory no disponible:", str(exc)[:180])
        return None

def fetch_feed(feed):
    req = urllib.request.Request(feed["url"], headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=25) as response:
        raw = response.read()
    root = ET.fromstring(raw)
    items = root.findall(".//item")
    if not items:
        # Atom feeds
        items = root.findall(".//{http://www.w3.org/2005/Atom}entry")
    parsed = []
    for item in items[:MAX_PER_FEED]:
        title = clean(child_text(item, ["title", "{http://www.w3.org/2005/Atom}title"]))
        link = child_text(item, ["link"])
        if not link:
            atom_link = item.find("{http://www.w3.org/2005/Atom}link")
            if atom_link is not None:
                link = atom_link.attrib.get("href", "")
        desc = child_text(item, [
            "description", "{http://www.w3.org/2005/Atom}summary",
            "{http://www.w3.org/2005/Atom}content"
        ])
        desc = clean(desc)[:900]
        published = child_text(item, ["pubDate", "published", "updated",
                                      "{http://www.w3.org/2005/Atom}published",
                                      "{http://www.w3.org/2005/Atom}updated"])
        image = ""
        enclosure = item.find("enclosure")
        if enclosure is not None and enclosure.attrib.get("type", "").startswith("image/"):
            image = enclosure.attrib.get("url", "")
        if not image:
            for tag in ["{http://search.yahoo.com/mrss/}thumbnail",
                        "{http://search.yahoo.com/mrss/}content"]:
                el = item.find(tag)
                if el is not None and el.attrib.get("url"):
                    image = el.attrib["url"]
                    break
        if not image:
            content = item.find("{http://purl.org/rss/1.0/modules/content/}encoded")
            if content is not None and content.text:
                match = re.search(r"<img[^>]+src=[\"']([^\"']+)", content.text, re.I)
                if match:
                    image = match.group(1)
        if not title or not link:
            continue
        if not KEYWORDS.search(title + " " + desc):
            continue
        parsed.append({
            "title_original": title,
            "description_original": desc,
            "url": link,
            "date": parse_date(published),
            "image": image,
            "source": feed["name"],
            "category": feed["category"],
        })
    return parsed

class RetroVaultParser(HTMLParser):
    """Extrae enlaces de artículos de la página pública de noticias."""
    def __init__(self):
        super().__init__()
        self.links = []
        self.current = None
    def handle_starttag(self, tag, attrs):
        if tag == "a":
            attrs = dict(attrs)
            href = attrs.get("href", "")
            if re.match(r"^/news/[a-z0-9-]+", href, re.I):
                self.current = {"url": urllib.parse.urljoin("https://retrovault.ch", href), "text": ""}
    def handle_data(self, data):
        if self.current is not None:
            self.current["text"] += " " + data
    def handle_endtag(self, tag):
        if tag == "a" and self.current is not None:
            title = clean(self.current["text"])
            if title and len(title) > 12:
                self.current["title"] = title
                self.links.append(self.current)
            self.current = None

def fetch_retrovault():
    """Lee la lista pública de noticias de RetroVault; no descarga ni replica artículos."""
    url = "https://retrovault.ch/news?lang=en"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=25) as response:
        html = response.read().decode("utf-8", errors="replace")
    parser = RetroVaultParser()
    parser.feed(html)
    parsed = []
    seen = set()
    for entry in parser.links:
        link = entry["url"].split("?")[0]
        title = entry["title"]
        if link in seen or not KEYWORDS.search(title):
            continue
        seen.add(link)
        parsed.append({
            "title_original": title,
            "description_original": "",
            "url": link,
            "date": "",
            "image": "",
            "source": "RetroVault",
            "category": "RETRO / ACTUALIDAD",
        })
        if len(parsed) >= MAX_PER_FEED:
            break
    if not parsed:
        raise RuntimeError("No se encontraron artículos; la estructura de la página puede haber cambiado.")
    return parsed

def main():
    all_items = []
    errors = []
    for feed in FEEDS:
        try:
            all_items.extend(fetch_feed(feed))
            print("OK:", feed["name"])
        except Exception as exc:
            errors.append(f'{feed["name"]}: {exc}')
            print("ERROR:", feed["name"], exc)

    try:
        retro_items = fetch_retrovault()
        all_items.extend(retro_items)
        print("OK: RetroVault")
    except Exception as exc:
        errors.append(f"RetroVault: {exc}")
        print("ERROR: RetroVault", exc)

    # Deduplicar por URL y ordenar por fecha.
    unique = {}
    for item in all_items:
        unique[item["url"]] = item
    items = sorted(unique.values(), key=lambda x: x["date"], reverse=True)[:MAX_TOTAL]

    translated_items = []
    translation_failures = 0
    for item in items:
        title_es = translate(item["title_original"])
        description_es = translate(item["description_original"][:650]) if item["description_original"] else ""
        # No publicar titulares ni descripciones que no hayan podido traducirse.
        if not title_es or (item["description_original"] and not description_es):
            translation_failures += 1
            continue
        item["title"] = title_es
        item["description"] = description_es
        translated_items.append(item)
        time.sleep(0.15)
    items = translated_items
    if translation_failures:
        errors.append(f"{translation_failures} noticia(s) omitida(s) porque no se pudieron traducir al español.")

    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "language": "es",
        "count": len(items),
        "sources_checked": len(FEEDS) + 1,
        "errors": errors,
        "news": items,
    }
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Generadas {len(items)} noticias en {OUTPUT}")

if __name__ == "__main__":
    main()
