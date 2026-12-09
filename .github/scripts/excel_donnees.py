#!/usr/bin/env python3
"""Classeur Excel des données de village.13080.fr  <->  fichiers JSON du site.

  python3 excel_donnees.py lire          : télécharge le classeur (lien de partage dans la variable
                                            EXCEL_DONNEES_URL) et réécrit agenda/evenements.json et
                                            annuaire/annuaire.json s'ils ont changé.
  python3 excel_donnees.py lire FICHIER  : même chose à partir d'un classeur déjà téléchargé.
  python3 excel_donnees.py modele SORTIE : fabrique un classeur prérempli avec les données actuelles.

Le classeur a trois onglets : « Mode d'emploi », « Agenda » et « Annuaire ». Les colonnes sont
reconnues par leur titre (l'ordre peut changer). Une ligne illisible est écartée et signalée
dans le journal de la tâche GitHub, sans bloquer les autres.
"""
import io, json, os, re, sys, unicodedata, urllib.error, urllib.request
from datetime import date, datetime, time

AGENDA = "agenda/evenements.json"
ANNUAIRE = "annuaire/annuaire.json"
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
THEMES = {"Musique": "musique", "Spectacles": "spectacles", "Marchés et brocantes": "marches", "En famille": "famille",
          "Sport et nature": "sport", "Expos et culture": "culture", "Fêtes et traditions": "fetes"}
TYPES = {"Commerce": "commerce", "Professionnel": "professionnel", "Association": "association"}
FONCT = {"Horaires fixes": "horaires_fixes", "Sur rendez-vous": "sur_rendez_vous", "Planning d'activités": "planning_hebdomadaire"}
STATUTS = ["", "annulé", "reporté", "complet"]
RESEAUX = ["Facebook", "Instagram", "LinkedIn", "YouTube", "TikTok"]

COL_AGENDA = ["ID", "Publié", "Titre", "Description courte", "Description longue", "Début", "Fin", "Autres dates",
              "Statut", "Lieu", "Adresse", "Latitude", "Longitude", "Thème", "Catégorie", "Gratuit", "Tarif",
              "Organisateur", "Site web", "Réservation", "Téléphone", "E-mail", "Image", "Crédit image", "Mis à jour le"]
COL_ANNUAIRE = ["ID", "Publié", "Type", "Nom", "Catégorie", "Sous-catégorie", "Adhérent CIQ", "Description courte",
                "Présentation", "Fonctionnement"] + [j.capitalize() for j in JOURS] + [
                "Adresse", "Complément d'adresse", "Zone d'intervention", "Latitude", "Longitude", "Téléphone", "E-mail",
                "Site web"] + RESEAUX + ["Année de création", "Logo", "Photo", "Sources (interne)"]


# ---------- petites conversions ----------
def cle(s):
    s = unicodedata.normalize("NFD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def slug(s):
    return re.sub(r"\s+", "-", cle(s))[:80] or "fiche"


def txt(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def oui(v):
    return cle(txt(v)) in ("oui", "o", "x", "vrai", "true", "1", "yes")


def url(v):
    v = txt(v)
    if v and not re.match(r"^https?://", v, re.I) and re.match(r"^[\w.-]+\.[a-z]{2,}(/|$)", v, re.I):
        v = "https://" + v
    return v if re.match(r"^https?://\S+$", v, re.I) else ""


def nombre(v):
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return ""


def heure(s):
    """« 9h », « 9h30 », « 09:00 », « 9 » -> « 09:00 »."""
    if cle(s) in ("midi", "minuit"):
        return "12:00" if cle(s) == "midi" else "24:00"
    m = re.fullmatch(r"\s*(\d{1,2})\s*(?:[h:.]\s*(\d{2})?)?\s*", s or "", re.I)
    if not m or int(m.group(1)) > 24 or int(m.group(2) or 0) > 59:
        raise ValueError(f"heure illisible « {s} »")
    return f"{int(m.group(1)):02d}:{m.group(2) or '00'}"


def hfr(h):
    """« 09:00 » -> « 9h », « 14:30 » -> « 14h30 »."""
    a, b = h.split(":")
    return f"{int(a)}h" + ("" if b == "00" else b)


TIRET = r"\s*(?:-|–|—|à|a)\s*"


def plages(v):
    """« 9h-12h, 14h-19h » -> [{ouverture, fermeture}, ...] ; vide ou « Fermé » -> []."""
    v = txt(v)
    if not v or cle(v) in ("ferme", "fermee", "non", "-"):
        return []
    out = []
    for p in re.split(r"\s*(?:[,;/+]|\bet\b)\s*", v):
        if not p:
            continue
        m = re.fullmatch(r"(.+?)" + TIRET + r"(.+)", p, re.I)
        if not m:
            raise ValueError(f"plage horaire illisible « {p} » (exemple attendu : 9h-12h)")
        out.append({"ouverture": heure(m.group(1)), "fermeture": heure(m.group(2))})
    return out


def activites(v):
    """« 18h-19h30 Yoga (Salle des fêtes) ; 20h-21h Pilates » -> [{debut, fin, activite, lieu}]."""
    v = txt(v)
    if not v:
        return []
    out = []
    for p in re.split(r"\s*;\s*|\n+", v):
        if not p:
            continue
        m = re.fullmatch(r"(\d{1,2}\s*(?:[h:.]\s*\d{0,2})?)" + TIRET + r"(\d{1,2}\s*(?:[h:.]\s*\d{0,2})?)\s+(.+?)(?:\s*\(([^)]*)\))?", p.strip(), re.I)
        if not m:
            raise ValueError(f"activité illisible « {p} » (exemple attendu : 18h-19h30 Yoga (Salle des fêtes))")
        a = {"debut": heure(m.group(1)), "fin": heure(m.group(2)), "activite": m.group(3).strip()}
        if m.group(4):
            a["lieu"] = m.group(4).strip()
        out.append(a)
    return out


def quand(v):
    """Cellule date (Excel) ou texte « 20/12/2026 14h » / « 2026-12-20T14:00 » -> « 2026-12-20T14:00 » ou « 2026-12-20 »."""
    if v is None or v == "":
        return ""
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d") if v.time() == time(0, 0) else v.strftime("%Y-%m-%dT%H:%M")
    if isinstance(v, date):
        return v.strftime("%Y-%m-%d")
    s = txt(v)
    m = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})(?:\s*(?:à\s*)?(.+))?", s, re.I) or None
    if m:
        a = int(m.group(3)) + (2000 if len(m.group(3)) == 2 else 0)
        d = date(a, int(m.group(2)), int(m.group(1)))
    else:
        m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})(?:[T\s](.+))?", s)
        if not m:
            raise ValueError(f"date illisible « {s} » (exemple attendu : 20/12/2026 14h)")
        d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return d.isoformat() + ("T" + heure(m.group(4)) if m.group(4) else "")


def autres_dates(v):
    """« 21/12/2026 14h-18h ; 22/12/2026 10h » -> [{debut, fin}]."""
    out = []
    for p in re.split(r"\s*;\s*|\n+", txt(v)):
        if not p:
            continue
        m = re.fullmatch(r"(\S+)(?:\s+(?:à\s*)?(\S+?)(?:" + TIRET + r"(\S+))?)?", p.strip(), re.I)
        if not m:
            raise ValueError(f"date illisible « {p} »")
        jour = quand(m.group(1))
        out.append({"debut": jour + ("T" + heure(m.group(2)) if m.group(2) else ""),
                    "fin": (jour + "T" + heure(m.group(3))) if m.group(3) else ""})
    return out


# ---------- Excel -> JSON ----------
def lignes(ws):
    """Lignes de l'onglet sous forme de dictionnaires indexés par titre de colonne (sans accents)."""
    it = ws.iter_rows(values_only=True)
    entetes = [cle(h) for h in next(it, [])]
    for n, row in enumerate(it, start=2):
        d = {h: v for h, v in zip(entetes, row) if h}
        if any(txt(v) for v in d.values()):
            yield n, d


def g(d, nom):
    return d.get(cle(nom))


def evenement(d):
    titre = txt(g(d, "Titre"))
    if not titre:
        raise ValueError("titre manquant")
    debut = quand(g(d, "Début"))
    if not debut:
        raise ValueError("date de début manquante")
    th = txt(g(d, "Thème"))
    st = cle(g(d, "Statut"))
    return {
        "id": txt(g(d, "ID")) or slug(titre) + "-" + debut[:10],
        "publie": oui(g(d, "Publié")),
        "titre": titre,
        "description_courte": txt(g(d, "Description courte")),
        "description_longue": txt(g(d, "Description longue")),
        "debut": debut,
        "fin": quand(g(d, "Fin")),
        "autres_dates": autres_dates(g(d, "Autres dates")),
        "statut": {"annule": "annulé", "reporte": "reporté", "complet": "complet"}.get(st, ""),
        "lieu": txt(g(d, "Lieu")),
        "adresse": txt(g(d, "Adresse")),
        "latitude": nombre(g(d, "Latitude")),
        "longitude": nombre(g(d, "Longitude")),
        "theme": THEMES.get(th, th if th in THEMES.values() else ""),
        "categorie": txt(g(d, "Catégorie")),
        "gratuit": oui(g(d, "Gratuit")),
        "tarif": txt(g(d, "Tarif")),
        "organisateur": txt(g(d, "Organisateur")),
        "site_web": url(g(d, "Site web")),
        "reservation": url(g(d, "Réservation")),
        "telephone": txt(g(d, "Téléphone")),
        "email": txt(g(d, "E-mail")),
        "image": url(g(d, "Image")),
        "credit_image": txt(g(d, "Crédit image")),
        "mis_a_jour": quand(g(d, "Mis à jour le"))[:10],
    }


def structure(d):
    nom = txt(g(d, "Nom"))
    if not nom:
        raise ValueError("nom manquant")
    typ = TYPES.get(txt(g(d, "Type")), cle(g(d, "Type")))
    if typ not in TYPES.values():
        raise ValueError("type manquant (Commerce, Professionnel ou Association)")
    jours = {j: txt(g(d, j.capitalize())) for j in JOURS}
    fct = FONCT.get(txt(g(d, "Fonctionnement")), "")
    if not fct and any(jours.values()):
        fct = "horaires_fixes"
    s = {"id": txt(g(d, "ID")) or slug(nom), "type": typ, "nom": nom,
         "categorie": txt(g(d, "Catégorie")), "sous_categorie": txt(g(d, "Sous-catégorie")),
         "adherent": oui(g(d, "Adhérent CIQ")),
         "description_courte": txt(g(d, "Description courte")), "presentation": txt(g(d, "Présentation")),
         "fonctionnement": fct, "horaires": {}}
    if fct == "horaires_fixes":
        s["horaires"] = {j: plages(v) for j, v in jours.items()}
    elif fct == "planning_hebdomadaire":
        s["planning_activites"] = {j: activites(v) for j, v in jours.items() if v}
    an = txt(g(d, "Année de création"))
    if an:
        s["annee_creation"] = int(an) if an.isdigit() else an
    s["logo"] = url(g(d, "Logo"))
    s["photo"] = url(g(d, "Photo"))
    s["localisation"] = {"adresse": txt(g(d, "Adresse")), "complement": txt(g(d, "Complément d'adresse"))}
    for k, col in (("zone_intervention", "Zone d'intervention"), ("latitude", "Latitude"), ("longitude", "Longitude")):
        v = nombre(g(d, col)) if k != "zone_intervention" else txt(g(d, col))
        if v != "":
            s["localisation"][k] = v
    co = {}
    for k, col in (("telephone", "Téléphone"), ("email", "E-mail")):
        if txt(g(d, col)):
            co[k] = txt(g(d, col))
    if url(g(d, "Site web")):
        co["site_web"] = url(g(d, "Site web"))
    rs = [{"nom": r, "url": url(g(d, r))} for r in RESEAUX if url(g(d, r))]
    if rs:
        co["reseaux_sociaux"] = rs
    s["coordonnees"] = co
    s["sources"] = [x for x in re.split(r"\s+", txt(g(d, "Sources (interne)"))) if x]
    return s, oui(g(d, "Publié")) or txt(g(d, "Publié")) == ""


def ecrire(chemin, donnees):
    neuf = json.dumps(donnees, ensure_ascii=False, indent=1) + "\n"
    try:
        ancien = open(chemin, encoding="utf-8").read()
    except OSError:
        ancien = ""
    if neuf == ancien:
        print(f"{chemin} : rien de changé.")
        return
    open(chemin, "w", encoding="utf-8").write(neuf)
    print(f"{chemin} : mis à jour.")


def telecharger(lien):
    lien = lien.strip()
    if "download=1" not in lien:
        lien += ("&" if "?" in lien else "?") + "download=1"
    # SharePoint répond au lien de partage par une redirection qui pose un cookie d'accès :
    # sans ce cookie, la page suivante répond « 403 Forbidden ».
    import http.cookiejar
    ouvreur = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    req = urllib.request.Request(lien, headers={"User-Agent": "Mozilla/5.0 (village.13080.fr, lecture du classeur des donnees)"})
    try:
        with ouvreur.open(req, timeout=60) as r:
            b = r.read()
    except urllib.error.HTTPError as e:
        sys.exit(f"::error::Le classeur n'a pas pu être téléchargé (erreur {e.code}). Vérifiez que le lien de partage est bien "
                 "« Tout le monde » / « Toute personne disposant du lien », en lecture, sans date d'expiration.")
    if not b.startswith(b"PK"):
        sys.exit("::error::Le lien ne renvoie pas un fichier Excel. Vérifiez que le partage est « Toute personne disposant du lien » "
                 "(lecture seule) et que le lien n'a pas expiré.")
    return io.BytesIO(b)


def anciens(chemin, liste, nom):
    """Version actuelle des fiches, par identifiant : une ligne devenue illisible garde son ancienne version."""
    try:
        return {x.get("id"): x for x in json.load(open(chemin, encoding="utf-8")).get(liste, [])}
    except (OSError, ValueError):
        return {}


def ident(d, nom):
    return txt(g(d, "ID")) or slug(txt(g(d, nom)))


def lire(source):
    from openpyxl import load_workbook
    wb = load_workbook(source, data_only=True)
    onglets = {cle(n): wb[n] for n in wb.sheetnames}
    erreurs = 0

    if "agenda" in onglets:
        evts, old = [], anciens(AGENDA, "evenements", "titre")
        for n, d in lignes(onglets["agenda"]):
            try:
                evts.append(evenement(d))
            except ValueError as e:
                erreurs += 1
                prev = old.get(txt(g(d, "ID")))
                if prev:
                    evts.append(prev)
                print(f"::warning::Onglet Agenda, ligne {n} ({txt(g(d, 'Titre')) or 'sans titre'}) : {e}"
                      + (" ; l'ancienne version reste en ligne." if prev else " ; ligne écartée."))
        try:
            base = json.load(open(AGENDA, encoding="utf-8"))
        except (OSError, ValueError):
            base = {}
        base = {k: v for k, v in base.items() if k.startswith("_")}
        base["_attention"] = "Fichier rempli automatiquement depuis le classeur Excel (onglet Agenda) : toute modification faite ici sera remplacée."
        base["evenements"] = evts
        ecrire(AGENDA, base)
    else:
        print("::warning::Onglet « Agenda » introuvable : agenda inchangé.")

    if "annuaire" in onglets:
        fiches, old = [], anciens(ANNUAIRE, "structures", "nom")
        for n, d in lignes(onglets["annuaire"]):
            try:
                s, pub = structure(d)
                if pub:
                    fiches.append(s)
            except ValueError as e:
                erreurs += 1
                prev = old.get(ident(d, "Nom")) if cle(g(d, "Publié")) != "non" else None
                if prev:
                    fiches.append(prev)
                print(f"::warning::Onglet Annuaire, ligne {n} ({txt(g(d, 'Nom')) or 'sans nom'}) : {e}"
                      + (" ; l'ancienne version reste en ligne." if prev else " ; ligne écartée."))
        try:
            avant = len(json.load(open(ANNUAIRE, encoding="utf-8")).get("structures", []))
        except (OSError, ValueError):
            avant = 0
        if not fiches and avant:
            print("::warning::Onglet Annuaire vide alors que le site a des fiches : annuaire inchangé par sécurité.")
        else:
            ecrire(ANNUAIRE, {"_attention": "Fichier rempli automatiquement depuis le classeur Excel (onglet Annuaire) : "
                                            "toute modification faite ici sera remplacée.", "structures": fiches})
    else:
        print("::warning::Onglet « Annuaire » introuvable : annuaire inchangé.")
    if erreurs:
        print(f"{erreurs} ligne(s) à corriger dans le classeur : voir les avertissements ci-dessus.")


# ---------- JSON -> Excel (classeur de départ) ----------
def modele(sortie):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation
    from openpyxl.worksheet.table import Table, TableStyleInfo

    NAVY, GOLD = "242E63", "FFC500"
    wb = Workbook()
    doc = wb.active
    doc.title = "Mode d'emploi"
    texte = [
        ("Données de village.13080.fr", "titre"),
        ("Ce classeur alimente l'agenda (événements en plus d'Apidae) et l'annuaire du site. Le site relit ce classeur tous les quarts d'heure : une modification enregistrée ici apparaît en ligne en 15 à 20 minutes.", ""),
        ("", ""),
        ("Les règles", "sous"),
        ("• Une ligne = un événement (onglet Agenda) ou une fiche (onglet Annuaire).", ""),
        ("• Ne pas renommer les onglets ni les titres de colonnes. L'ordre des colonnes, lui, peut changer.", ""),
        ("• Colonne « Publié » : Oui pour mettre en ligne, Non pour garder un brouillon. Pour retirer une fiche, mettez Non (ou supprimez la ligne).", ""),
        ("• Les listes déroulantes (Oui/Non, Type, Thème…) évitent les fautes : utilisez-les.", ""),
        ("• Une ligne mal remplie est simplement ignorée, les autres sont publiées quand même.", ""),
        ("• Un événement disparaît tout seul du site une fois sa date de fin passée.", ""),
        ("", ""),
        ("Agenda", "sous"),
        ("Début / Fin : date et heure, par exemple 20/12/2026 14:00. Fin peut rester vide.", ""),
        ("Autres dates : séances supplémentaires, séparées par un point-virgule. Ex. : 21/12/2026 14h-18h ; 22/12/2026 10h-12h", ""),
        ("Statut : vide en temps normal, sinon annulé, reporté ou complet (affiché en évidence).", ""),
        ("Latitude / Longitude : facultatives (clic droit sur le lieu dans Google Maps, puis cliquer sur les chiffres pour les copier). Elles ajoutent la carte, la météo et les bus proches.", ""),
        ("Site web, Réservation, Image : adresses complètes (https://…).", ""),
        ("", ""),
        ("Annuaire", "sous"),
        ("Fonctionnement : Horaires fixes (commerce ouvert à heures fixes), Sur rendez-vous, ou Planning d'activités (association).", ""),
        ("Colonnes Lundi à Dimanche, si Horaires fixes : 9h-12h, 14h-19h — ou Fermé (ou vide).", ""),
        ("Colonnes Lundi à Dimanche, si Planning d'activités : 18h-19h30 Yoga (Salle des fêtes) ; 20h-21h Pilates", ""),
        ("Adhérent CIQ : Oui place la fiche en tête de liste, avec une mention discrète.", ""),
        ("Sources (interne) : notes et liens pour l'équipe, jamais affichés sur le site.", ""),
    ]
    for i, (t, style) in enumerate(texte, start=1):
        c = doc.cell(row=i, column=1, value=t)
        c.alignment = Alignment(wrap_text=True, vertical="top")
        if style == "titre":
            c.font = Font(bold=True, size=16, color=NAVY)
        elif style == "sous":
            c.font = Font(bold=True, size=12, color=NAVY)
    doc.column_dimensions["A"].width = 120

    def onglet(nom, cols, rows, larges, listes, dates=()):
        ws = wb.create_sheet(nom)
        ws.append(cols)
        for r in rows or [[None] * len(cols)]:
            ws.append(r)
        n = max(len(rows), 1) + 1
        ref = f"A1:{ws.cell(row=1, column=len(cols)).column_letter}{n}"
        t = Table(displayName=nom, ref=ref)
        t.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True)
        ws.add_table(t)
        for i, c in enumerate(cols, start=1):
            h = ws.cell(row=1, column=i)
            h.font = Font(bold=True, color="FFFFFF")
            h.fill = PatternFill("solid", fgColor=NAVY)
            L = h.column_letter
            ws.column_dimensions[L].width = larges.get(c, 16)
            if c in listes:
                dv = DataValidation(type="list", formula1='"' + ",".join(listes[c]) + '"', allow_blank=True,
                                    showErrorMessage=True, errorTitle="Valeur non prévue",
                                    error="Choisissez une valeur dans la liste.")
                ws.add_data_validation(dv)
                dv.add(f"{L}2:{L}2000")
            for r in range(2, n + 1):
                cell = ws.cell(row=r, column=i)
                cell.alignment = Alignment(vertical="top", wrap_text=larges.get(c, 16) >= 30)
                if c in dates:
                    cell.number_format = "dd/mm/yyyy hh:mm" if c != "Mis à jour le" else "dd/mm/yyyy"
        ws.freeze_panes = "D2" if nom == "Agenda" else "E2"
        ws.cell(row=1, column=1).fill = PatternFill("solid", fgColor=GOLD)
        ws.cell(row=1, column=1).font = Font(bold=True, color=NAVY)
        return ws

    # Agenda
    rows = []
    try:
        evts = json.load(open(AGENDA, encoding="utf-8")).get("evenements", [])
    except (OSError, ValueError):
        evts = []
    inv = {v: k for k, v in THEMES.items()}
    for e in evts:
        def dt(s):
            if not s:
                return None
            return datetime.fromisoformat(s) if "T" in s else datetime.fromisoformat(s + "T00:00")
        rows.append([e.get("id"), "Oui" if e.get("publie") else "Non", e.get("titre"), e.get("description_courte"),
                     e.get("description_longue"), dt(e.get("debut")), dt(e.get("fin")),
                     " ; ".join(datetime.fromisoformat(x["debut"][:10]).strftime("%d/%m/%Y") +
                                (" " + hfr(x["debut"][11:16]) if len(x["debut"]) > 10 else "") +
                                ("-" + hfr(x["fin"][11:16]) if len(x.get("fin", "")) > 10 else "") for x in e.get("autres_dates", [])),
                     e.get("statut"), e.get("lieu"), e.get("adresse"), e.get("latitude") or None, e.get("longitude") or None,
                     inv.get(e.get("theme"), ""), e.get("categorie"), "Oui" if e.get("gratuit") else "Non", e.get("tarif"),
                     e.get("organisateur"), e.get("site_web"), e.get("reservation"), e.get("telephone"), e.get("email"),
                     e.get("image"), e.get("credit_image"), dt(e.get("mis_a_jour"))])
    onglet("Agenda", COL_AGENDA, rows,
           {"ID": 18, "Publié": 9, "Titre": 34, "Description courte": 40, "Description longue": 50, "Début": 17, "Fin": 17,
            "Autres dates": 30, "Statut": 11, "Lieu": 22, "Adresse": 32, "Thème": 20, "Gratuit": 9, "Tarif": 24,
            "Organisateur": 22, "Site web": 28, "Réservation": 28, "Image": 28},
           {"Publié": ["Oui", "Non"], "Gratuit": ["Oui", "Non"], "Statut": ["annulé", "reporté", "complet"],
            "Thème": list(THEMES)}, dates=("Début", "Fin", "Mis à jour le"))

    # Annuaire
    rows = []
    try:
        fiches = json.load(open(ANNUAIRE, encoding="utf-8")).get("structures", [])
    except (OSError, ValueError):
        fiches = []
    itype = {v: k for k, v in TYPES.items()}
    ifct = {v: k for k, v in FONCT.items()}
    for s in fiches:
        loc, co = s.get("localisation") or {}, s.get("coordonnees") or {}
        rs = {r.get("nom"): r.get("url") for r in co.get("reseaux_sociaux") or []}
        jours = []
        for j in JOURS:
            if s.get("fonctionnement") == "planning_hebdomadaire":
                jours.append(" ; ".join(f"{hfr(a['debut'])}-{hfr(a['fin'])} {a['activite']}" + (f" ({a['lieu']})" if a.get("lieu") else "")
                                        for a in (s.get("planning_activites") or {}).get(j, [])))
            elif (s.get("horaires") or {}):
                p = s["horaires"].get(j, [])
                jours.append(", ".join(f"{hfr(x['ouverture'])}-{hfr(x['fermeture'])}" for x in p) or "Fermé")
            else:
                jours.append("")
        rows.append([s.get("id"), "Oui", itype.get(s.get("type"), ""), s.get("nom"), s.get("categorie"), s.get("sous_categorie"),
                     "Oui" if s.get("adherent") else "Non", s.get("description_courte"), s.get("presentation"),
                     ifct.get(s.get("fonctionnement"), "")] + jours + [
                     loc.get("adresse"), loc.get("complement"), loc.get("zone_intervention"), loc.get("latitude"), loc.get("longitude"),
                     co.get("telephone"), co.get("email"), co.get("site_web")] + [rs.get(r) for r in RESEAUX] + [
                     s.get("annee_creation"), s.get("logo"), s.get("photo"), " ".join(s.get("sources") or [])])
    onglet("Annuaire", COL_ANNUAIRE, rows,
           {"ID": 16, "Publié": 9, "Type": 14, "Nom": 32, "Catégorie": 18, "Sous-catégorie": 20, "Adhérent CIQ": 12,
            "Description courte": 40, "Présentation": 50, "Fonctionnement": 20, "Adresse": 30, "Complément d'adresse": 20,
            "Zone d'intervention": 20, "Site web": 30, "Sources (interne)": 40, **{j.capitalize(): 18 for j in JOURS}},
           {"Publié": ["Oui", "Non"], "Adhérent CIQ": ["Oui", "Non"], "Type": list(TYPES), "Fonctionnement": list(FONCT)})
    wb.save(sortie)
    print(f"Classeur écrit : {sortie}")


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else "lire"
    fichier = os.path.abspath(sys.argv[2]) if len(sys.argv) > 2 else ""
    os.chdir(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
    if action == "modele":
        modele(fichier or os.path.abspath("donnees-village.xlsx"))
    elif fichier:
        lire(fichier)
    else:
        lien = os.environ.get("EXCEL_DONNEES_URL", "")
        if not lien:
            print("::notice::Lien du classeur non renseigné (secret EXCEL_DONNEES_URL) : rien à faire.")
            sys.exit(0)
        lire(telecharger(lien))
