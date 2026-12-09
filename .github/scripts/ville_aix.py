#!/usr/bin/env python3
"""Récupère les 6 derniers articles non archivés de la rubrique Luynes du site de la Ville d'Aix-en-Provence.

Le flux RSS ne dit pas si un article est archivé : la Ville l'indique sur la page de l'article
(mention « Archive » accolée au titre). Le script ouvre donc chaque article du flux, du plus récent
au plus ancien, jusqu’à en trouver 6 non archivés, puis écrit ville-aix.json à la racine du dépôt.
"""
import html, json, re, sys, urllib.request
import xml.etree.ElementTree as ET

FLUX = "https://www.aixenprovence.fr/spip.php?page=backend&id_rubrique=1642"
SORTIE = "ville-aix.json"
NB = 6  # la page en affiche 3, après avoir écarté les doublons avec l’agenda
NS = {"dc": "http://purl.org/dc/elements/1.1/", "content": "http://purl.org/rss/1.0/modules/content/"}
UA = {"User-Agent": "village.13080.fr (actualites de la Ville pour Luynes)"}


def lire(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
        return r.read().decode(r.headers.get_content_charset() or "utf-8", "replace")


def texte(fragment):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment or ""))).strip()


def titre_page(page):
    """Titre exact de l'article tel qu'affiché sur le site de la Ville (h1), sans reformulation."""
    m = re.search(r"<h1\b[^>]*>(.*?)</h1>", page, re.S | re.I)
    return texte(m.group(1)) if m else ""


def archive(page):
    """Vrai si le titre (h1) de l'article porte la mention « Archive »."""
    m = re.search(r"<h1\b[^>]*>(.*?)</h1>", page, re.S | re.I)
    if not m:
        return False
    bloc = m.group(1)
    return bool(re.search(r"\bArchiv(e|é)e?s?\b", texte(bloc), re.I) or re.search(r'class="[^"]*archiv', bloc, re.I))


def main():
    canal = ET.fromstring(lire(FLUX).encode("utf-8")).find("channel")
    articles = []
    for item in canal.findall("item"):
        titre = texte(item.findtext("title"))
        lien = (item.findtext("link") or "").strip()
        date = (item.findtext("dc:date", namespaces=NS) or "").strip()
        if not titre or not lien:
            continue
        try:
            page = lire(lien)
            arch = archive(page)
        except Exception as e:  # page injoignable : on ne la retient pas
            print(f"  ? {titre} : page illisible ({e})")
            continue
        print(f"  {'archivé ' if arch else 'retenu  '} {date[:10]} {titre}")
        if arch:
            continue
        # Le titre du flux RSS est parfois réécrit par la Ville (ex. « Luynes - … ») : on garde le vrai titre de l'article
        titre = titre_page(page) or titre
        corps = item.findtext("content:encoded", namespaces=NS) or item.findtext("description") or ""
        img = re.search(r'<img[^>]+src="([^"]+)"', corps)
        image = html.unescape(img.group(1)) if img else ""
        if image.startswith("/") or image.startswith("local/"):
            image = "https://www.aixenprovence.fr/" + image.lstrip("/")
        articles.append({"titre": titre, "lien": lien, "date": date, "image": image})
        if len(articles) == NB:
            break
    if not articles:
        print("Aucun article retenu : fichier inchangé.")
        return 0
    try:
        ancien = json.load(open(SORTIE, encoding="utf-8")).get("articles")
    except Exception:
        ancien = None
    if ancien == articles:
        print("Rien de nouveau.")
        return 0
    from datetime import datetime, timezone
    json.dump({"source": FLUX, "maj": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "articles": articles},
              open(SORTIE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"{SORTIE} mis à jour ({len(articles)} articles).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
