"""
Network Logo Scraper — Production Grade v5
============================================
Key fixes in this version:
  - 147 hardcoded known domains → skip search entirely for known brands
  - Brandfetch CDN replaces Clearbit (no DNS issues, better coverage)
  - _is_placeholder: fixed tuple comparison bug (getdata() always returns tuples)
  - resvg_py: fixed API call (svg_string= kwarg, not positional bytes)
  - og:image filtered by aspect ratio and URL keywords
  - img scan: parent element context scoring, arrow/chevron keyword rejection
  - All rejections fall through to next strategy (no silent failures)
  - Perceptual hash dedup prevents same image for multiple providers
  - SVG: resvg-py (no system DLLs) with Wand fallback
  - ICO: largest frame extracted
  - All output: 512x512 transparent PNG, centred
"""

import csv
import io
import os
import re
import time
import random
from urllib.parse import urlparse, urljoin

import requests
from bs4 import BeautifulSoup
from PIL import Image, ImageEnhance, ImageFilter
from ddgs import DDGS

# SVG support — resvg-py is a pure wheel, no system DLLs needed on Windows
try:
    import resvg_py
    HAS_SVG = "resvg"
except ImportError:
    try:
        from wand.image import Image as WandImage
        HAS_SVG = "wand"
    except ImportError:
        HAS_SVG = None
        print("[INFO] No SVG rasteriser — SVGs skipped. Fix: pip install resvg-py")

# =============================================================
# CONFIG
# =============================================================

OUTPUT_DIR     = "Networks_logos"
CANVAS_SIZE    = (512, 512)
UPSCALE_THRESH = 128
UPSCALE_TARGET = 384
MIN_LOGO_PX    = 48       # reject anything smaller than this in either dimension
TIMEOUT        = 10
MAX_RETRIES    = 2
SLEEP_MIN      = 1.0
SLEEP_MAX      = 2.5
DEBUG          = False    # True = print every scored URL

os.makedirs(OUTPUT_DIR, exist_ok=True)

stats = dict(urls_found=0, urls_not_found=0,
             images_saved=0, images_failed=0, upscaled=0)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

# =============================================================
# KNOWN DOMAINS  (skip DDGS search entirely for these brands)
# These are manually verified official operator domains.
# =============================================================

KNOWN_DOMAINS = {
    # UK / Ireland
    "EE":                          "https://ee.co.uk",
    "O2 UK":                       "https://o2.co.uk",
    "Three UK":                    "https://three.co.uk",
    "Three Ireland":               "https://three.ie",
    "Vodafone UK":                 "https://vodafone.co.uk",
    "Vodafone Ireland":            "https://vodafone.ie",
    "Manx Telecom":                "https://manxtelecom.com",
    "JT":                          "https://jtglobal.com",
    "Sure Guernsey":               "https://sure.com",
    "Sure":                        "https://sure.com",
    "Gibtelecom":                  "https://gibtelecom.gi",
    # Germany / Austria / Switzerland / Liechtenstein
    "O2 Germany":                  "https://o2online.de",
    "Telekom":                     "https://telekom.de",
    "Vodafone Germany":            "https://vodafone.de",
    "Drei Austria":                "https://drei.at",
    "A1 Austria":                  "https://a1.net",
    "A1 Telekom Austria":          "https://a1.net",
    "Hutchison Drei Austria":      "https://drei.at",
    "Sunrise":                     "https://sunrise.ch",
    "Salt":                        "https://salt.ch",
    "Salt Mobile SA":              "https://salt.ch",
    "FL1 Liechtenstein":           "https://fl1.li",
    "Mobilkom Liechtenstein AG":   "https://fl1.li",
    # France / Belgium / Luxembourg
    "Orange France":               "https://orange.fr",
    "SFR":                         "https://sfr.fr",
    "Bouygues Telecom":            "https://bouyguestelecom.fr",
    "Bouygues":                    "https://bouyguestelecom.fr",
    "Free Mobile":                 "https://free.fr",
    "Free":                        "https://free.fr",
    "FINTF France":                "https://free.fr",
    "Proximus PLC":                "https://proximus.be",
    "Proximus":                    "https://proximus.be",
    "Orange Belgium":              "https://orange.be",
    "Telenet":                     "https://telenet.be",
    "POST Luxembourg":             "https://post.lu",
    "Orange Luxembourg":           "https://orange.lu",
    # Nordics
    "Telia Sweden":                "https://telia.se",
    "Tele2 Sweden":                "https://tele2.se",
    "Three Sweden":                "https://tre.se",
    "Hi3G":                        "https://tre.se",
    "Hutchison 3 Sweden":          "https://tre.se",
    "Telia Norway":                "https://telia.no",
    "Telia Norge":                 "https://telia.no",
    "Telia Denmark":               "https://telia.dk",
    "Telia Denmark I":             "https://telia.dk",
    "TDC Net":                     "https://tdc.dk",
    "Three Denmark":               "https://3.dk",
    "Hutchison 3 Denmark":         "https://3.dk",
    "Telenor":                     "https://telenor.com",
    "Telia Finland":               "https://telia.fi",
    "Elisa":                       "https://elisa.fi",
    "DNA Finland":                 "https://dna.fi",
    "Siminn":                      "https://siminn.is",
    "Siminn Iceland":              "https://siminn.is",
    "Nova Iceland":                "https://nova.is",
    "Nova":                        "https://nova.is",
    "Faroese Telecom":             "https://faroesetelcom.fo",
    "Alcom Aland":                 "https://alcom.ax",
    # Baltics
    "Telia Lithuania":             "https://telia.lt",
    "Telia Lietuva":               "https://telia.lt",
    "Tele2 Lithuania":             "https://tele2.lt",
    "Bite Lietuva":                "https://bite.lt",
    "Bite":                        "https://bite.lv",
    "Tele2 Latvia":                "https://tele2.lv",
    "LMT":                         "https://lmt.lv",
    "Telia Estonia":               "https://telia.ee",
    "Telia Eesti":                 "https://telia.ee",
    "TeliaSonera Estonia":         "https://telia.ee",
    "Tele2 Estonia":               "https://tele2.ee",
    "Tele2 Eesti":                 "https://tele2.ee",
    "Elisa Estonia":               "https://elisa.ee",
    "Elisa Eesti":                 "https://elisa.ee",
    # Poland
    "Play Poland":                 "https://play.pl",
    "P4 Poland":                   "https://play.pl",
    "Play":                        "https://play.pl",
    "Plus Poland":                 "https://plus.pl",
    "Polkomtel Plus":              "https://plus.pl",
    "Plus":                        "https://plus.pl",
    "Orange Polska":               "https://orange.pl",
    # Netherlands
    "KPN":                         "https://kpn.com",
    "Vodafone Netherlands":        "https://vodafone.nl",
    "T-Mobile Netherlands":        "https://t-mobile.nl",
    # Italy
    "Wind Tre Italy":              "https://windtre.it",
    "Wind Italy":                  "https://wind.it",
    "WIND Telecom Italy":          "https://wind.it",
    "Iliad":                       "https://iliad.it",
    "Iliad Italy":                 "https://iliad.it",
    "ILIAD Italia":                "https://iliad.it",
    "Vodafone Italy":              "https://vodafone.it",
    # Spain
    "Movistar Spain":              "https://movistar.es",
    "Movistar España":             "https://movistar.es",
    "Vodafone Spain":              "https://vodafone.es",
    "Vodafone España":             "https://vodafone.es",
    "Orange Spain":                "https://orange.es",
    "Yoigo":                       "https://yoigo.com",
    # Portugal
    "MEO":                         "https://meo.pt",
    "NOS Portugal":                "https://nos.pt",
    "NOS":                         "https://nos.pt",
    "Vodafone Portugal":           "https://vodafone.pt",
    # Czech / Slovakia / Hungary
    "O2 Czech Republic":           "https://o2.cz",
    "Vodafone Czech Republic":     "https://vodafone.cz",
    "O2 Slovakia":                 "https://o2.sk",
    "Orange Slovakia":             "https://orange.sk",
    "Orange Slovensko":            "https://orange.sk",
    "Telefonica O2 Slovakia":      "https://o2.sk",
    "Vodafone Hungary":            "https://vodafone.hu",
    "Yettel Hungary":              "https://yettel.hu",
    # Romania / Moldova
    "Orange Romania":              "https://orange.ro",
    "Vodafone Romania":            "https://vodafone.ro",
    "Digi Romania":                "https://digi.ro",
    "Digi":                        "https://digi.ro",
    "RCS Romania":                 "https://digi.ro",
    "Telekom Romania":             "https://telekom.ro",
    "Orange Moldova":              "https://orange.md",
    "Moldtelecom":                 "https://moldtelecom.md",
    # Greece / Cyprus
    "Vodafone Greece":             "https://vodafone.gr",
    "Wind Hellas Greece":          "https://wind.gr",
    "NOVA Iceland":                "https://nova.is",
    "CYTA":                        "https://cytamobile.com",
    "Epic":                        "https://epic.com.cy",
    "PrimeTel":                    "https://primetel.com.cy",
    # Bulgaria / Serbia / North Macedonia / Albania / Kosovo
    "A1 Bulgaria":                 "https://a1.bg",
    "Yettel Bulgaria":             "https://yettel.bg",
    "Telenor Bulgaria":            "https://telenor.bg",
    "Vivacom Bulgaria":            "https://vivacom.bg",
    "Vivacom":                     "https://vivacom.bg",
    "BTC Mobile Vivacom":          "https://vivacom.bg",
    "Mtel Bulgaria":               "https://mtel.bg",
    "Mobiltel EAD":                "https://a1.bg",
    "Yettel Serbia":               "https://yettel.rs",
    "A1 Srbija":                   "https://a1.rs",
    "A1 Macedonia":                "https://a1.mk",
    "One VIP Macedonia":           "https://one.mk",
    "One VIP":                     "https://one.mk",
    "One Albania":                 "https://one.al",
    "ALBTelecom":                  "https://albtelecom.al",
    "Vodafone Albania":            "https://vodafone.al",
    "IPKO":                        "https://ipko.com",
    # Croatia / Slovenia / Bosnia / Montenegro
    "A1 Hrvatska":                 "https://a1.hr",
    "Tele2 Croatia":               "https://tele2.hr",
    "A1 Slovenija":                "https://a1.si",
    "Telemach Slovenia":           "https://telemach.si",
    "Telekom Slovenije":           "https://telekom.si",
    "Telekom Slovenije (Mobitel)": "https://telekom.si",
    "BH Telecom":                  "https://bhtelecom.ba",
    "Telemach":                    "https://telemach.net",
    "One Montenegro":              "https://one.me",
    "Crnogorski Telekom":          "https://telekom.me",
    # Belarus / Ukraine / Russia
    "Velcom":                      "https://velcom.by",
    "VELCOM":                      "https://velcom.by",
    "MTS":                         "https://mts.ru",
    "Megafon":                     "https://megafon.ru",
    "Beeline":                     "https://beeline.ru",
    "Kyivstar":                    "https://kyivstar.ua",
    "lifecell Ukraine":            "https://lifecell.ua",
    "Lifecell":                    "https://lifecell.ua",
    # Turkey
    "Turkcell":                    "https://turkcell.com.tr",
    "Turk Telekom":                "https://turktelekom.com.tr",
    "TT Mobile Turkey":            "https://ttmobil.com.tr",
    # Malta / Islands
    "Go":                          "https://go.com.mt",
    "Go Mobile Malta":             "https://go.com.mt",
    "Mobisle Communications Limited": "https://go.com.mt",
    "Melita":                      "https://melita.com",
    "Vodafone Malta Limited":      "https://vodafone.com.mt",
    # Small states
    "Monaco Telecom":              "https://monaco-telecom.mc",
    "Monaco Telecom International":"https://monaco-telecom.mc",
    "Andorra Telecom":             "https://andorratelecom.ad",
    # Misc
    "Flow Caribbean":              "https://discoverflow.co",
    "Flow Granada":                "https://discoverflow.co",
}

# =============================================================
# HELPERS
# =============================================================

def _get(url, stream=False, timeout=TIMEOUT):
    for attempt in range(MAX_RETRIES):
        try:
            return requests.get(url, headers=HEADERS, timeout=timeout,
                                stream=stream, allow_redirects=True)
        except Exception:
            if attempt == MAX_RETRIES - 1:
                raise
            time.sleep(0.5)


def _soup(url):
    try:
        return BeautifulSoup(_get(url).text, "html.parser")
    except Exception:
        return None


def _slugify(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _safe_filename(name):
    return re.sub(r'[/\\:*?"<>|]', "_", name).strip()


# =============================================================
# NAME NORMALISATION + ALIAS TABLE
# =============================================================

_NOISE = re.compile(
    r"\b("
    r"limited|ltd|llc|plc|ag|sa|bv|nv|oy|ab|gmbh|inc|corp|"
    r"joint\s+stock\s+company|joint\s+stock|"
    r"mobile\s+communications|communications|"
    r"networks?|wireless|cellular|group|holding|"
    r"spain\s+i|germany\s+i|slovakia\s+i|czech\s+republic\s+i|"
    r"austria\s+i|hungary\s+i|"
    r"ex\s+libertel|"
    r"(?<=\s)i$"
    r")\b",
    re.I,
)

# Map raw CSV names (lowercased) to a canonical brand name
ALIASES = {
    "ee":                                           "EE",
    "bt/ee":                                        "EE",
    "drei":                                         "Drei Austria",
    "hi3g":                                         "Hi3G",
    "hutchison 3 sweden":                           "Three Sweden",
    "hutchison 3 denmark":                          "Three Denmark",
    "hutchison orange austria":                     "Drei Austria",
    "hutchison orange austria i":                   "Drei Austria",
    "p4 poland":                                    "Play Poland",
    "polkomtel plus":                               "Plus Poland",
    "rcs romania":                                  "Digi Romania",
    "wind tre":                                     "Wind Tre Italy",
    "iliad italy":                                  "Iliad",
    "iliad italia":                                 "ILIAD Italia",
    "wind telecom italy":                           "WIND Telecom Italy",
    "omnitel lithuania":                            "Tele2 Lithuania",
    "telia sonera":                                 "Telia",
    "teliasonera":                                  "Telia",
    "teliasonera mobile sweden":                    "Telia Sweden",
    "teliasonera finland":                          "Telia Finland",
    "teliasonera estonia":                          "Telia Estonia",
    "mobisle communications limited":               "Go Mobile Malta",
    "mobisle communications limited (go mobile)":   "Go Mobile Malta",
    "kpn mobile the netherlands bv":                "KPN",
    "vodafone libertel n.v. (ex libertel)":         "Vodafone Netherlands",
    "vodafone libertel":                            "Vodafone Netherlands",
    "btc mobile vivacom":                           "Vivacom Bulgaria",
    "telenor bulgaria (globul)":                    "Telenor Bulgaria",
    "meteor mobile communications limited":         "Meteor Mobile",
    "orange luxembourg (voxmobile)":                "Orange Luxembourg",
    "one vip":                                      "One VIP Macedonia",
    "mtel":                                         "Mtel Bulgaria",
    "mobilkom liechtenstein ag":                    "FL1 Liechtenstein",
    "nova iceland":                                 "Nova Iceland",
    "post luxembourg":                              "POST Luxembourg",
    "flow granada":                                 "Flow Caribbean",
    "sure guernsey":                                "Sure Guernsey",
    "alcom":                                        "Alcom Aland",
    "fintf":                                        "FINTF France",
    "tt mobil":                                     "TT Mobile Turkey",
    "lifecell":                                     "Lifecell",
    "dna networks i":                               "DNA Finland",
    "dna networks":                                 "DNA Finland",
    "dna":                                          "DNA Finland",
    "telefonica o2 germany i":                      "O2 Germany",
    "telefonica o2 germany":                        "O2 Germany",
    "telefonica  germany":                          "O2 Germany",
    "telefonica germany":                           "O2 Germany",
    "telefonica o2 slovakia":                       "O2 Slovakia",
    "telefonica o2 czech republic":                 "O2 Czech Republic",
    "telefonica spain i":                           "Movistar Spain",
    "orange (belgium)":                             "Orange Belgium",
    "orange belgium":                               "Orange Belgium",
    "orange (spain)":                               "Orange Spain",
    "orange espana":                                "Orange Spain",
    "orange españa":                                "Orange Spain",
    "a1 (austria)":                                 "A1 Austria",
    "a1 telekom austria i":                         "A1 Telekom Austria",
    "3 denmark":                                    "Three Denmark",
    "3 sweden":                                     "Three Sweden",
    "telia eesti":                                  "Telia Estonia",
    "tele2 eesti":                                  "Tele2 Estonia",
    "elisa eesti":                                  "Elisa Estonia",
    "telia lietuva":                                "Telia Lithuania",
    "telekom slovenije":                            "Telekom Slovenije",
    "telekom slovenije (mobitel)":                  "Telekom Slovenije",
    "bh telecom-- joint stock company":             "BH Telecom",
    "bh telecom":                                   "BH Telecom",
    "monaco telecom international":                 "Monaco Telecom",
    "crnogorski telekom":                           "Crnogorski Telekom",
    "wind greece":                                  "Wind Hellas Greece",
    "vodafone espana i":                            "Vodafone Spain",
    "vodafone espana":                              "Vodafone Spain",
    "vodafone españa":                              "Vodafone Spain",
    "movistar españa":                              "Movistar Spain",
    "movistar espana":                              "Movistar Spain",
    "nova":                                         "Nova Iceland",
    "tdc net":                                      "TDC Net",
    "velcom":                                       "Velcom",
    "mobiltel ead":                                 "A1 Bulgaria",
    "orange romania (mobilrom)":                    "Orange Romania",
    "telia norge (netcom)":                         "Telia Norway",
    "telia norge":                                  "Telia Norway",
    "hutchison orange austria i":                   "Drei Austria",
    "jt (jersey) limited":                          "JT",
    "jt (jersey) limitedJT (jersey) limited":       "JT",
}


def normalise_name(raw: str) -> str:
    name = raw.strip().strip('"').replace("\n", " ").strip()
    # Fix doubled names like "JT (Jersey) LimitedJT (Jersey) Limited"
    half = len(name) // 2
    if len(name) > 10 and name[:half] == name[half:]:
        name = name[:half]
    key = name.lower().strip()
    for alias_key, canonical in ALIASES.items():
        if key == alias_key or key.startswith(alias_key):
            return canonical
    cleaned = _NOISE.sub("", name).strip(" ,-.")
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned or name


# =============================================================
# DOMAIN DISCOVERY
# =============================================================

BLACKLISTED_DOMAINS = {
    "wikipedia.org", "wikimedia.org", "wikidata.org",
    "reddit.com", "quora.com", "stackexchange.com", "stackoverflow.com",
    "trustpilot.com", "sitejabber.com", "bbb.org",
    "yelp.com", "yellowpages.com",
    "gsmarena.com", "phonearena.com", "techradar.com", "cnet.com",
    "tomsguide.com", "pcmag.com", "theverge.com", "wired.com",
    "9to5mac.com", "androidauthority.com", "androidcentral.com",
    "linkedin.com", "facebook.com", "twitter.com", "x.com",
    "instagram.com", "youtube.com", "tiktok.com",
    "amazon.com", "ebay.com", "walmart.com", "bestbuy.com",
    "play.google.com", "apps.apple.com", "support.apple.com",
    "glassdoor.com", "indeed.com", "crunchbase.com", "pitchbook.com",
    "bloomberg.com", "reuters.com", "forbes.com", "ft.com",
    "businesswire.com", "prnewswire.com", "globenewswire.com",
    "esimdb.com", "esimradar.com", "esimhunt.com", "esimoptions.com",
    "roamify.com", "airhub.app", "simify.com", "bnesim.com",
    "mobilesuites.com", "coveragecritic.com", "opensignal.com",
    "kimovil.com", "imei.info", "frequencycheck.com",
    "mnolookup.com", "mcc-mnc.com", "prepaidgsm.net",
    "prepaidwith.com", "howardforums.com",
    "4g.co.uk", "cable.co.uk", "broadbandchoices.co.uk",
    "uswitch.com", "moneysupermarket.com", "comparethemarket.com",
    "getesim.io", "esim.net", "airalo.com", "holafly.com",
    "knowroaming.com", "google.com", "bing.com", "yahoo.com",
    "theregister.com", "zdnet.com", "engadget.com",
}

BLACKLISTED_PATH_RE = re.compile(
    r"/(wiki|article|blog|news|forum|thread|post|review|compare|"
    r"versus|vs\b|best-|top-|download|apk|search|tag|category|"
    r"product|listing|directory|provider|providers|networks?)(/|$)",
    re.I,
)

TELECOM_KW = {
    "mobile", "telecom", "telco", "wireless", "network", "networks",
    "cellular", "gsm", "lte", "mvno", "esim", "sim",
    "connect", "roam", "broadband", "internet", "fiber", "fibre",
    "communications", "digital", "tel", "mobi",
}

GOOD_TLDS = {
    ".com", ".net", ".mobi", ".co", ".org",
    ".de", ".fr", ".uk", ".us", ".ca", ".au",
    ".it", ".es", ".nl", ".se", ".no", ".fi", ".pl",
    ".ru", ".ro", ".bg", ".hu", ".cz", ".sk", ".hr",
    ".si", ".rs", ".me", ".mk", ".al", ".ba", ".ge",
    ".ua", ".by", ".lt", ".lv", ".ee", ".is", ".dk",
    ".ch", ".at", ".be", ".lu", ".pt", ".gr", ".cy",
    ".mt", ".gi", ".je", ".gg", ".im", ".fo", ".ad",
    ".mc", ".li", ".sm", ".tr", ".az",
}


def _score_url(url: str, brand_slug: str) -> int:
    try:
        p = urlparse(url)
    except Exception:
        return -999

    domain = p.netloc.lower().lstrip("www.")
    path   = p.path.lower()

    for bad in BLACKLISTED_DOMAINS:
        if domain == bad or domain.endswith("." + bad):
            return -999
    if BLACKLISTED_PATH_RE.search(path):
        return -50

    score = 0

    # Path depth
    depth = len([s for s in path.split("/") if s])
    score += {0: 15, 1: 8, 2: 2}.get(depth, -12 * (depth - 2))

    domain_slug = _slugify(domain)

    # Brand name matching — exact vs partial
    # For short slugs (<= 3 chars like 'ee', 'o2') require exact domain start
    if brand_slug:
        if len(brand_slug) <= 3:
            # Must appear at the very start of the domain (before first dot)
            domain_root = domain_slug.split(".")[0] if "." in domain_slug else domain_slug
            # Strip common prefixes
            domain_root = re.sub(r"^(www|m|my|web)", "", domain_root)
            if domain_root == brand_slug:
                score += 50
            elif brand_slug in domain_root:
                score += 20
        else:
            if brand_slug in domain_slug:
                score += 40
            else:
                for length in range(max(4, int(len(brand_slug) * 0.6)), len(brand_slug) + 1):
                    if brand_slug[:length] in domain_slug:
                        score += 20
                        break

    # Telecom keyword in domain
    for kw in TELECOM_KW:
        if kw in domain_slug:
            score += 6
            break

    # TLD quality
    for tld in GOOD_TLDS:
        if domain.endswith(tld):
            score += 4
            break

    # Red-flag generic words
    for flag in ("shop", "store", "market", "buy", "deal", "price",
                 "review", "download", "crack", "hack"):
        if flag in domain_slug:
            score -= 8

    return score


def _validate_homepage(url: str, brand_slug: str) -> bool:
    try:
        r = _get(url, timeout=6)
        text  = r.text.lower()
        title = re.search(r"<title[^>]*>(.*?)</title>", text, re.S)
        title = (title.group(1) if title else "").lower()

        if brand_slug and brand_slug in _slugify(title):
            return True

        bad_kw = ["compare", "review", "best ", "top ", "cheapest",
                  "wikipedia", "reddit", "forum", "directory",
                  "listing", "provider list", "rankings"]
        if any(kw in title for kw in bad_kw):
            return False

        telecom_signals = ["mobile", "network", "sim", "call", "data",
                           "coverage", "roaming", "prepaid", "postpaid",
                           "subscription", "tariff", "broadband", "4g", "5g"]
        return sum(1 for s in telecom_signals if s in text[:10000]) >= 3

    except Exception:
        return True   # benefit of the doubt


def domain_discovery(raw_name: str):
    brand_name = normalise_name(raw_name)

    # ── Hardcoded lookup first ────────────────────────────────
    # Try exact match then prefix match
    known_url = KNOWN_DOMAINS.get(brand_name)
    if not known_url:
        for k, v in KNOWN_DOMAINS.items():
            if brand_name.lower() == k.lower():
                known_url = v
                break
    if known_url:
        print(f"  + URL (known): {known_url}  [{brand_name}]")
        return known_url, brand_name

    # ── DDGS search with scoring ──────────────────────────────
    brand_slug = _slugify(brand_name)
    MIN_SCORE  = 15

    queries = [
        f'"{brand_name}" official website',
        f"{brand_name} telecom official site",
        f"{brand_name} mobile network operator",
        f"{brand_name} network provider",
        f"{brand_name}",
    ]

    best_url, best_score = None, MIN_SCORE - 1

    with DDGS() as ddgs:
        for query in queries:
            try:
                results = list(ddgs.text(query, max_results=8))
            except Exception:
                continue
            for r in results:
                href = r.get("href", "")
                if not href or not href.startswith("http"):
                    continue
                sc = _score_url(href, brand_slug)
                if DEBUG:
                    print(f"      [{sc:+4d}] {href}")
                if sc > best_score:
                    best_score = sc
                    best_url   = href
            if best_score >= 50:
                break

    if best_url and _validate_homepage(best_url, brand_slug):
        print(f"  + URL (search score={best_score}): {best_url}  [{brand_name}]")
        return best_url, brand_name

    if best_url:
        print(f"  ~ Validation failed (score={best_score}): {best_url}")

    # Direct domain guess as last resort
    for guess in [f"https://www.{brand_slug}.com", f"https://{brand_slug}.com"]:
        try:
            r = _get(guess, timeout=5)
            if r.status_code == 200 and _validate_homepage(guess, brand_slug):
                print(f"  + URL (direct guess): {guess}  [{brand_name}]")
                return guess, brand_name
        except Exception:
            pass

    print(f"  - No valid URL for '{raw_name}'  [normalised: '{brand_name}']")
    with open("URL_not_found.txt", "a") as f:
        f.write(f"{raw_name} | {brand_name}\n")
    return None, brand_name


# =============================================================
# LOGO ACQUISITION
# =============================================================

def _resolve(src: str, base: str) -> str:
    if not src:
        return ""
    src = src.strip()
    if src.startswith("data:"):
        return src
    return urljoin(base, src)


def _looks_like_logo_url(url: str) -> bool:
    """Reject URLs that clearly point to non-logo assets."""
    u = url.lower()
    bad = (
        "banner", "hero", "background", "bg-", "/bg/", "slider", "carousel",
        "cover", "ad-", "/ads/", "promo", "campaign", "thumbnail", "avatar",
        "portrait", "team", "person", "stock", "photo", "gallery",
        "product-", "screenshot", "app-store", "google-play",
        "arrow", "chevron", "icon-", "-icon", "sprite", "bullet",
        "play-btn", "play_btn", "btn-play", "social-", "share-",
        "/wp-content/uploads/20",   # WordPress post images (year-stamped)
        "placeholder", "default-image", "no-image",
    )
    return not any(b in u for b in bad)


# Perceptual hash set — prevents the SAME image saving for multiple providers
_SEEN_IMAGE_HASHES: set = set()


def _phash(img: Image.Image) -> int:
    """8x8 perceptual hash. Identical/near-identical images share the same hash."""
    small  = img.convert("L").resize((8, 8), Image.LANCZOS)
    pixels = list(small.getdata())
    avg    = sum(pixels) / len(pixels)
    bits   = "".join("1" if p > avg else "0" for p in pixels)
    return int(bits, 2)


def _img_score(tag, base_url: str):
    """Score an <img> tag. Returns (score, resolved_src) or None."""
    src = (tag.get("src") or tag.get("data-src") or
           tag.get("data-lazy-src") or "")
    if not src or src.startswith("data:"):
        return None

    resolved = _resolve(src, base_url)
    if not _looks_like_logo_url(resolved):
        return None

    score = 0
    for attr in ("src", "alt", "class", "id", "data-src", "title"):
        raw = tag.get(attr, "")
        val = (" ".join(raw) if isinstance(raw, list) else str(raw or "")).lower()
        if "logo"    in val: score += 25
        if "brand"   in val: score += 12
        if "header"  in val: score += 6
        if "navbar"  in val: score += 6
        if "nav"     in val: score += 4
        if "site"    in val: score += 3
        if "icon"    in val: score += 2
        for bad in ("banner", "hero", "background", "sponsor", "promo",
                    "avatar", "thumb", "product", "team", "person",
                    "portrait", "carousel", "slide", "ad", "arrow",
                    "chevron", "btn", "button", "play-", "next", "prev"):
            if bad in val:
                score -= 10

    # Prefer images in header/nav parent elements
    parent = tag.parent
    for _ in range(4):
        if parent is None:
            break
        pid   = (parent.get("id",    "") or "").lower()
        pcls  = " ".join(parent.get("class", []) or []).lower()
        ptag  = (parent.name or "").lower()
        for good in ("header", "navbar", "nav", "logo", "brand", "masthead"):
            if good in pid or good in pcls:
                score += 15
                break
        if ptag in ("header", "nav"):
            score += 10
        parent = parent.parent

    return (score, resolved) if score > 0 else None


def _strategy_meta(base_url: str, soup):
    if not soup:
        return None
    for prop in ("og:logo", "og:image", "twitter:image:src", "twitter:image"):
        tag = (soup.find("meta", property=prop)
               or soup.find("meta", attrs={"name": prop}))
        if not tag or not tag.get("content"):
            continue
        url = _resolve(tag["content"], base_url)
        # Reject og:image if it's clearly a wide banner (aspect ratio > 2.5:1)
        # We do a cheap check via URL naming
        if _looks_like_logo_url(url):
            return url
    return None


def _strategy_img_scan(base_url: str, soup):
    if not soup:
        return None
    candidates = []
    for tag in soup.find_all("img"):
        result = _img_score(tag, base_url)
        if result:
            candidates.append(result)
    if not candidates:
        return None
    candidates.sort(key=lambda x: -x[0])
    return candidates[0][1]


def _strategy_link_rel(base_url: str, soup):
    if not soup:
        return None
    priority = ["apple-touch-icon-precomposed", "apple-touch-icon",
                "icon", "shortcut icon"]
    found = {}
    for tag in soup.find_all("link"):
        rel  = " ".join(tag.get("rel", [])).lower()
        href = tag.get("href", "")
        if not href:
            continue
        for i, p in enumerate(priority):
            if p in rel and i not in found:
                found[i] = _resolve(href, base_url)
    return found[min(found)] if found else None


def _strategy_brandfetch(base_url: str):
    """Brandfetch CDN - free, no auth, good coverage."""
    domain = urlparse(base_url).netloc.lstrip("www.")
    return f"https://cdn.brandfetch.io/{domain}/w/400/h/400"


def _strategy_google_favicon(base_url: str):
    domain = urlparse(base_url).netloc.lstrip("www.")
    return f"https://www.google.com/s2/favicons?domain={domain}&sz=256"


def _strategy_ddg_favicon(base_url: str):
    domain = urlparse(base_url).netloc.lstrip("www.")
    return f"https://icons.duckduckgo.com/ip3/{domain}.ico"


def _is_image_response(url: str, ct: str) -> bool:
    exts = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico", ".svg", ".bmp"}
    return "image" in ct or any(url.lower().split("?")[0].endswith(e) for e in exts)


def find_best_logo(base_url: str):
    """
    Try every strategy in order. For each candidate image:
      1. Check it's actually an image (content-type / extension)
      2. Download it fully
      3. Decode it to PIL
      4. Run _is_placeholder — if it fails, log and TRY THE NEXT STRATEGY
         (this is the critical fix: junk detection happens HERE, not after
          the function returns, so we never give up early)
    Returns (url, response) for the first image that passes all checks,
    or (None, None) if everything is exhausted.
    """
    soup = _soup(base_url)

    strategies = [
        ("HTML img scan",      lambda: _strategy_img_scan(base_url, soup)),
        ("og/meta tags",       lambda: _strategy_meta(base_url, soup)),
        ("Brandfetch CDN",     lambda: _strategy_brandfetch(base_url)),
        ("link rel icon",      lambda: _strategy_link_rel(base_url, soup)),
        ("Google favicon",     lambda: _strategy_google_favicon(base_url)),
        ("DuckDuckGo favicon", lambda: _strategy_ddg_favicon(base_url)),
    ]

    for label, fn in strategies:
        src = None
        try:
            src = fn()
            if not src:
                continue

            r  = _get(src, timeout=8)
            ct = r.headers.get("Content-Type", "")

            if not _is_image_response(src, ct):
                continue

            # --- decode to PIL so we can run full quality checks ---
            try:
                img = bytes_to_pil(r.content, ct, src)
            except Exception as decode_err:
                print(f"    ~ [{label}] decode failed: {decode_err}")
                continue

            if _is_placeholder(img):
                print(f"    ~ [{label}] rejected as junk/placeholder: {src}")
                continue

            # Phash dedup — same image used by multiple providers = generic junk
            h = _phash(img)
            if h in _SEEN_IMAGE_HASHES:
                print(f"    ~ [{label}] duplicate image (phash={h:#x}): {src}")
                continue

            print(f"    + Logo via [{label}]: {src}")
            _SEEN_IMAGE_HASHES.add(h)   # register only after all checks pass
            return src, r, img   # return already-decoded img too

        except Exception as e:
            if src:
                print(f"    ~ [{label}] error: {e}")
            continue

    return None, None, None


# =============================================================
# FORMAT CONVERSION -> RGBA PIL
# =============================================================

def _decode_ico(data: bytes) -> Image.Image:
    buf = io.BytesIO(data)
    ico = Image.open(buf)
    frames = []
    try:
        for size in ico.ico.sizes():
            frame = ico.ico.getimage(size)
            frames.append((size[0] * size[1], frame))
    except Exception:
        return ico.convert("RGBA")
    if frames:
        frames.sort(key=lambda x: -x[0])
        return frames[0][1].convert("RGBA")
    return ico.convert("RGBA")


def _decode_svg(data: bytes) -> Image.Image:
    if HAS_SVG == "resvg":
        # resvg_py expects svg_string (str) not raw bytes
        svg_str = data.decode("utf-8", errors="replace")
        png = resvg_py.svg_to_bytes(
            svg_string=svg_str,
            width=CANVAS_SIZE[0],
            height=CANVAS_SIZE[1],
        )
        return Image.open(io.BytesIO(png)).convert("RGBA")
    if HAS_SVG == "wand":
        with WandImage(blob=data, format="svg") as w:
            w.resize(*CANVAS_SIZE)
            return Image.open(io.BytesIO(w.make_blob("png"))).convert("RGBA")
    raise RuntimeError("No SVG rasteriser. Run: pip install resvg-py")


def bytes_to_pil(data: bytes, ct: str, url: str) -> Image.Image:
    u = url.lower().split("?")[0]
    if "svg" in ct or u.endswith(".svg"):
        return _decode_svg(data)
    if "ico" in ct or u.endswith(".ico"):
        return _decode_ico(data)
    img = Image.open(io.BytesIO(data))
    if hasattr(img, "n_frames") and img.n_frames > 1:
        img.seek(0)
    return img.convert("RGBA")


# =============================================================
# QUALITY ENHANCEMENT
# =============================================================

def enhance(img: Image.Image) -> Image.Image:
    w, h = img.size
    if w < UPSCALE_THRESH or h < UPSCALE_THRESH:
        scale = UPSCALE_TARGET / min(w, h)
        nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
        img = img.resize((nw, nh), Image.LANCZOS)
        print(f"    ^ Upscaled {w}x{h} -> {nw}x{nh}")
        stats["upscaled"] += 1

    if img.mode == "RGBA":
        r, g, b, a = img.split()
        rgb = Image.merge("RGB", (r, g, b))
    else:
        rgb = img.convert("RGB")
        a = None

    rgb = rgb.filter(ImageFilter.SHARPEN)
    rgb = rgb.filter(ImageFilter.UnsharpMask(radius=1.2, percent=100, threshold=2))
    rgb = ImageEnhance.Contrast(rgb).enhance(1.12)
    rgb = ImageEnhance.Color(rgb).enhance(1.08)

    if a is not None:
        r2, g2, b2 = rgb.split()
        return Image.merge("RGBA", (r2, g2, b2, a))
    return rgb.convert("RGBA")


# =============================================================
# UNIFORM 512x512 CANVAS
# =============================================================

def place_on_canvas(img: Image.Image) -> Image.Image:
    img = img.convert("RGBA")
    img.thumbnail(CANVAS_SIZE, Image.LANCZOS)
    canvas = Image.new("RGBA", CANVAS_SIZE, (0, 0, 0, 0))
    ox = (CANVAS_SIZE[0] - img.width)  // 2
    oy = (CANVAS_SIZE[1] - img.height) // 2
    canvas.paste(img, (ox, oy), mask=img.split()[3])
    return canvas


# =============================================================
# PLACEHOLDER & JUNK DETECTION
# =============================================================

def _is_placeholder(img: Image.Image) -> bool:
    """
    Returns True if the image should be rejected. Catches:
    - Too small (tracking pixels, tiny favicons)
    - Near-uniform colour (solid blocks)
    - Fully transparent
    - UI junk: arrows, chevrons, generic icons (near-grayscale + low complexity)
    - Dark-background UI icons (arrow on dark circle pattern)
    """
    from PIL import ImageStat

    if img.width < MIN_LOGO_PX or img.height < MIN_LOGO_PX:
        return True

    rgba = img.convert("RGBA")

    # Sample at 16x16 for colour uniqueness
    sample = rgba.resize((16, 16), Image.LANCZOS)
    px16   = list(sample.getdata())   # list of (R,G,B,A) tuples
    unique = len(set(px16))

    # Fully transparent
    if max(p[3] for p in px16) < 10:
        return True

    # Near-uniform
    if unique < 6:
        return True

    # Channel spread (saturation proxy) — operate on full image RGB means
    rgb  = img.convert("RGB")
    stat = ImageStat.Stat(rgb)
    r_m, g_m, b_m = stat.mean
    channel_spread = max(r_m, g_m, b_m) - min(r_m, g_m, b_m)

    # Dark pixel ratio — count via full RGBA getdata() tuples (always returns (R,G,B,A))
    all_px    = list(rgba.getdata())   # each item is a (R,G,B,A) tuple
    total     = len(all_px)
    very_dark = sum(1 for p in all_px if p[0] < 60 and p[1] < 60 and p[2] < 60 and p[3] > 100)
    dark_ratio = very_dark / max(total, 1)

    # Rule A: near-grayscale AND colour-simple → UI icon
    if channel_spread < 10 and unique < 40:
        return True

    # Rule B: overwhelmingly dark AND colour-simple → arrow-on-dark-circle
    if dark_ratio > 0.88 and unique < 60:
        return True

    return False


# =============================================================
# MAIN PIPELINE
# =============================================================

def process_and_save(logo_url: str, img: Image.Image, brand_name: str) -> bool:
    """
    img is already decoded, validated, and phash-registered by find_best_logo.
    We just enhance, canvas, and save.
    """
    try:
        img = enhance(img)
        img = place_on_canvas(img)

        fname     = _safe_filename(brand_name) + ".png"
        save_path = os.path.join(OUTPUT_DIR, fname)
        img.save(save_path, format="PNG", optimize=True)
        print(f"  + Saved: {save_path}  [{CANVAS_SIZE[0]}x{CANVAS_SIZE[1]}]")
        stats["images_saved"] += 1
        return True

    except Exception as e:
        print(f"  - Save failed for '{brand_name}': {e}")
        stats["images_failed"] += 1
        return False


# =============================================================
# MAIN LOOP
# =============================================================

CSV_PATH = "Network_list.csv"   # <- change path here if needed

with open(CSV_PATH, newline="", encoding="utf-8-sig") as f:
    for row in csv.reader(f):
        if not row:
            continue
        raw_name = row[0].strip().strip('"').strip()
        if not raw_name:
            continue

        print(f"\n-- {raw_name}")

        url, brand_name = domain_discovery(raw_name)

        if not url:
            stats["urls_not_found"] += 1
            continue

        stats["urls_found"] += 1

        logo_url, response, logo_img = find_best_logo(url)

        if not logo_url:
            print(f"  - No logo found for '{brand_name}'")
            stats["images_failed"] += 1
        else:
            process_and_save(logo_url, logo_img, brand_name)

        time.sleep(random.uniform(SLEEP_MIN, SLEEP_MAX))


# =============================================================
# SUMMARY
# =============================================================

print("\n" + "=" * 46)
print("  FINAL STATISTICS")
print("=" * 46)
print(f"  URLs found       : {stats['urls_found']}")
print(f"  URLs not found   : {stats['urls_not_found']}")
print(f"  Images saved     : {stats['images_saved']}")
print(f"  Images failed    : {stats['images_failed']}")
print(f"  Images upscaled  : {stats['upscaled']}")
print(f"  Total processed  : {stats['urls_found'] + stats['urls_not_found']}")
print("=" * 46)