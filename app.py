#!/usr/bin/env python3
"""Baubegleiter — lokale Baubegleitung, Checklisten, Fotodoku, Leitungskataster.
Laeuft vollstaendig lokal (Flask + SQLite), keine Cloud.
Standard-Login: admin / admin (in Einstellungen aendern).
"""
import hashlib
import os
import secrets
import sqlite3
import traceback
from datetime import datetime
from functools import wraps
from io import BytesIO

from flask import (Flask, abort, flash, g, redirect, render_template,
                   request, send_file, send_from_directory, session, url_for)
from werkzeug.utils import secure_filename

# ---------------------------------------------------------------- Konfig
APP_NAME = "Baubegleiter"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("BAUBEGLEITER_DATA", os.path.join(BASE_DIR, "data"))
DB_PATH = os.environ.get("BAUBEGLEITER_DB", os.path.join(DATA_DIR, "baubegleiter.db"))
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")
SECRET_FILE = os.path.join(DATA_DIR, ".secret")
PORT = int(os.environ.get("BAUBEGLEITER_PORT", "8090"))
ALLOWED_EXT = {"png", "jpg", "jpeg", "webp", "gif", "heic", "pdf", "mp4", "mov"}

os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(UPLOAD_DIR, exist_ok=True)

app = Flask(__name__)
if os.path.exists(SECRET_FILE):
    with open(SECRET_FILE, "r", encoding="utf-8") as f:
        app.secret_key = f.read().strip() or secrets.token_hex(32)
else:
    app.secret_key = secrets.token_hex(32)
    with open(SECRET_FILE, "w", encoding="utf-8") as f:
        f.write(app.secret_key)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024 * 1024  # 64 MB pro Upload
app.config["UPLOAD_FOLDER"] = UPLOAD_DIR

# ------------------------------------------------- Phasen + Checklisten-Seed
# Jede Phase: key, titel, beschreibung, fallstricke (lang, detailreich),
#   items: [(titel, detail, pflicht_foto_bool)]
PHASES_SEED = [
    {
        "key": "planung", "titel": "1. Grundstück, Planung & Genehmigung",
        "beschreibung": "Alles was VOR dem ersten Bagger stehen muss: Unterlagen, Genehmigungen, Verträge.",
        "fallstricke": (
            "FALLSTRICKE — unbedingt beachten:\n"
            "• Bodengutachten NICHT sparen: Ohne Baugrundgutachten keine verlässliche Gründung. "
            "Folge sonst: Aufpreis für Bodenaustausch (10–30 T€), Risse durch Setzung, Streit mit Erdbauer. "
            "Gutachten VOR Kauf / vor Werkvertrag beauftragen, Gründung schriftlich vom Statiker freigeben lassen.\n"
            "• Bebauungsplan + Baugenehmigung im Detail lesen: GRZ/GFZ, Traufhöhe, Dachneigung, Abstandsflächen, "
            "Stellplatznachweis. Häufiger Fehler: Garage/Carport an Grenze ohne Nachbarzustimmung geplant → "
            "Genehmigung verzögert sich Monate.\n"
            "• Werkvertrag nach BGB/VOB prüfen: Leistungsbeschreibung lückenlos? Was ist NICHT enthalten "
            "(Erdarbeiten, Maler, Böden, Außenanlagen, Baustrom/-wasser)? Pauschalpreis + Zahlungsplan nach "
            "Makler- und Bauträgerverordnung bzw. BGB §650m staffeln, nie >90 % vor Abnahme zahlen.\n"
            "• Vermessung & Grenzanzeige: Schnurgerüst nur mit amtlichem Lageplan. Foto vom Schnurgerüst + "
            "Grenzsteinen machen — später nicht mehr nachweisbar.\n"
            "• Finanzierung + Puffer: 10–15 % Reserve einplanen. Jede Sonderbemusterung schriftlich mit Preis "
            "bestätigen lassen, mündliche Zusagen sind wertlos.\n"
            "• FOTO-PFLICHT in dieser Phase: Grundstück (alle 4 Himmelsrichtungen), Grenzsteine, Bestand, "
            "Baugenehmigung (Scan als PDF hochladen), Bodengutachten-Auszug."
        ),
        "items": [
            ("Baugenehmigung / Bauanzeige liegt schriftlich vor", "Ohne Freigabe kein Baubeginn (Schwarzbau-Risiko, Baustopp, Bußgeld). Aktenzeichen + Freigabedatum im Projekt notieren, Genehmigung als PDF bei Fotos hochladen.", True),
            ("Bebauungsplan & Auflagen geprüft (GRZ, Höhe, Dach, Stellplätze)", "Auszug ausdrucken, mit Planer durchgehen. Jede Abweichung (Gaube, Anbau, Zaunhöhe) braucht Befreiung — früh beantragen.", False),
            ("Bodengutachten beauftragt & Gründung festgelegt", "Gründungsempfehlung (Bodenplatte/Streifenfundament/Pfähle) vom Statiker schriftlich. Fotos vom aufgegrabenen Bodenprofil sichern.", True),
            ("Vermessung / Lageplan / Schnurgerüst kontrolliert", "Grenzabstände selbst nachmessen (Zollstock + Foto). Fehler hier = Versetzen des ganzen Hauses unmöglich.", True),
            ("Werkvertrag + Leistungsbeschreibung lückenlos", "Bauleistungsversicherung, Bauherrenhaftpflicht, Fertigstellungsbürgschaft prüfen. Zahlungsplan an Baufortschritt koppeln.", False),
            ("Finanzierung + 10–15 % Puffer bestätigt", "Bankbestätigung + Bereitstellungszinsen beachten. Nachträge sind die Regel, nicht die Ausnahme.", False),
            ("Baustrom & Bauwasser beantragt", "Zählerstand bei Übergabe fotografieren. Provisorien FI-geschützt? Sonst Lebensgefahr + Haftung.", True),
            ("Versicherungen: Bauleistung, Haftpflicht, ggf. Bauzeit-BU", "Police-Nummern im Projekt hinterlegen. Fotos von Absperrung/Beschilderung (Verkehrssicherungspflicht).", False),
            ("Bauzeitenplan mit Firmen abgestimmt", "Puffer für Trocknung/Lieferzeiten (Fenster 6–10 Wochen!). Verzögerung schriftlich anzeigen lassen.", False),
        ],
    },
    {
        "key": "erdarbeiten", "titel": "2. Erdarbeiten, Entwässerung & Fundament / Bodenplatte",
        "beschreibung": "Aushub, Grundleitungen, Gründung, Abdichtung gegen Erdreich.",
        "fallstricke": (
            "FALLSTRICKE — unbedingt beachten:\n"
            "• Grundleitungen NUR unter der Bodenplatte in KG2000 (grün), nicht oranges KG-Rohr — "
            "normales KG versprödet. Gefälle 1–2 %, Bögen max. 45°, jeder Abzweig mit Reinigungsöffnung. "
            "Vor Verfüllen Dichtheitsprobe + Kamerabefahrung verlangen und Video sichern!\n"
            "• Abdichtung nach DIN 18533 / WU-Richtlinie: Lastfall klären (nichtdrückendes vs. drückendes Wasser). "
            "Schwarze Wanne vs. Weiße Wanne nicht mischen. Durchdringungen (Abwasser, Strom, Wasser) mit "
            "zertifizierten Mehrsparten-Hauseinführungen + Dichtmanschetten — häufigste Leckstelle!\n"
            "• Bewehrung & Beton: Abnahme durch Statiker VOR dem Betonieren (Fotos von Bewehrung, Abstandhalter, "
            "Erdungsband!). Fundament-/Ringerder (V4A bei WU-Beton!) normgerecht, Durchgangswiderstand messen lassen.\n"
            "• Frostschürze mind. 80 cm, Arbeitsraum lagenweise verdichten (Proctor). Nicht verdichtet = Setzung, "
            "Risse in Pflaster + Leitungsbrüche.\n"
            "• Höhenlage (OKFF ±0,00) schriftlich fixieren: Bezug auf Kanaldeckel/Straße fotografieren. "
            "10 cm zu tief = dauerhaft Wasserprobleme im Eingang.\n"
            "• FOTO-PFLICHT: offener Graben mit Zollstock (Tiefe), Grundleitungen mit Gefälle, Bewehrung, "
            "Erdungsband, Abdichtung, Hauseinführungen — danach alles unsichtbar!"
        ),
        "items": [
            ("Aushubtiefe & Sauberkeitsschicht protokolliert", "Tiefe mit Zollstock fotografieren. Mutterboden separat lagern (Wiedereinbau Verfüllung).", True),
            ("Grundleitungen (KG2000) mit Gefälle verlegt", "Verlauf, Nennweiten, Revisionsöffnungen fotografieren + in Leitungskataster eintragen. Dichtheitsprotokoll abheften.", True),
            ("Hauseinführungen (Mehrsparte) dicht eingebaut", "Jede Durchführung Foto aus beiden Seiten. Hersteller + Typ notieren (später für Nachbelegung wichtig).", True),
            ("Erdung / Fundamenterder (V4A) verlegt & gemessen", "Messprotokoll (< Vorgabewert) verlangen. Lage fotografieren — nach Beton nie wieder sichtbar.", True),
            ("Bewehrung vom Statiker abgenommen", "Abnahmeprotokoll + Fotos von Matten, Körben, Abstandhaltern, Durchbrüchen. Ohne Freigabe kein Beton!", True),
            ("Beton (Güte, WU) + Nachbehandlung dokumentiert", "Lieferscheine sammeln (Festigkeitsklasse). Bei Hitze/Frost Nachbehandlung (Abdecken/Wässern) fotografieren.", False),
            ("Abdichtung Sockel/Bodenplatte nach Lastfall", "Nähte, Kehlen, Lichtschächte fotografieren. Kein Anspachteln von Erdreich an Putz ohne Noppenbahn.", True),
            ("Rückstauebene & Hebeanlage geprüft", "Rückstauverschluss/ Hebeanlage wo nötig (Keller unter Kanalniveau). Wartungsanleitung in Anleitungen ablegen.", False),
            ("Verdichtung & Verfüllung lagenweise", "Verdichtungsnachweis verlangen. Fotos vom lagenweisen Einbau — sonst Setzungsschäden.", False),
        ],
    },
    {
        "key": "rohbau", "titel": "3. Rohbau: Wände, Decken, Treppe",
        "beschreibung": "Tragendes Mauerwerk/Beton, Geschossdecken, Treppenhaus.",
        "fallstricke": (
            "FALLSTRICKE — unbedingt beachten:\n"
            "• Maßkontrolle jeder Wand: Türbreiten (Rohbaulicht!), Raummaße, Diagonalen. 2 cm Fehler in der "
            "Rohbauwand = Tür/Fenster passt nicht, Fliesenbild verspringt. Laser + Zollstock, Protokoll + Foto.\n"
            "• Stürze, Ringanker, Auflager: Trägerauflager ausmörteln, keine Hohlräume. Deckendurchbrüche für "
            "Treppen/Lüftung/Schornstein JETZT prüfen — nachträgliches Kernbohren kostet 300–800 € pro Bohrung "
            "und trifft gern Bewehrung.\n"
            "• Schallschutz & Trennwände: Wohnungstrennwände entkoppelt (keine starre Verbindung), "
            "Installationsschlitze nur nach Zulassung (horizontal max. Länge beachten!). Zu tiefe Schlitze = "
            "Statik futsch.\n"
            "• Feuchteschutz: Mauerwerk abdecken bei Regen, stehendes Wasser auf Decken abkehren (Ausblühungen, "
            "Schimmel). Winter: frisches Mauerwerk vor Frost schützen.\n"
            "• Aussparungen für Haustechnik JETZT festlegen: Kamin, Lüftung, Dunstabzug (Abluft vs. Umluft!), "
            "Elektro-Steckdosen-Höhen, Netzwerkdosen. Jede vergessene Dose = Schlitz nachträglich.\n"
            "• FOTO-PFLICHT: jede Wand mit Maßband, Deckendurchbrüche, Stürze, Treppenauflager, Risse (mit Münze "
            "als Größenvergleich + Datum)."
        ),
        "items": [
            ("Wandmaße, Türöffnungen & Raumdiagonalen vermessen", "Soll/Ist-Protokoll. Abweichung >1,5 cm sofort rügen (schriftlich). Fotos mit Zollstock.", True),
            ("Stürze, Auflager, Ringanker vollflächig vermörtelt", "Hohlstellen abklopfen. Fotos vor dem Weiterarbeiten.", True),
            ("Deckendurchbrüche (Treppe, Lüftung, Kamin, Leitungen) vorhanden", "Jeden Durchbruch fotografieren + vermaßen, in Leitungskataster vormerken.", True),
            ("Installationsschlitze normgerecht (Tiefe/Länge)", "Nur zugelassene Bereiche schlitzen. Fotos VOR dem Verschließen (Leitungsverlauf!).", True),
            ("Schall- & Brandschutz-Trennwände entkoppelt", "Dämmstreifen fotografieren. Keine Mörtelbrücken.", False),
            ("Mauerwerk gegen Regen/Frost geschützt", "Abdeckfolien fotografieren. Durchnässte Steine trocknen lassen vor Putz.", False),
            ("Treppe: Steigung/Auftritt & Geländerhöhe geprüft", "Probelauf, Foto mit Maßband. Geländer mind. 90 cm (Treppenhaus 100 cm je nach LBO).", True),
            ("Risse dokumentiert (Lage, Breite, Datum)", "Haarrisse normal, Stufen-/Diagonalrisse melden. Foto mit Lineal + Datum, Verlauf beobachten.", True),
        ],
    },
    {
        "key": "dach", "titel": "4. Dach, Fenster, Fassade",
        "beschreibung": "Dachstuhl, Eindeckung, Fenster/Haustür, WDVS/Putz — Gebäude wird dicht.",
        "fallstricke": (
            "FALLSTRICKE — unbedingt beachten:\n"
            "• Luftdichtheit ist Pflicht (Blower-Door n50 ≤ 1,5/h Bestand, ≤ 0,6 Passivhaus): Dampfbremse "
            "lückenlos verkleben, Durchdringungen (Kabel, Rohre, Sparren) mit Manschetten. Jeder Klebestreifen "
            "fotografieren — nach Verkleidung unsichtbar und Hauptgrund für Schimmel + Test-Durchfall.\n"
            "• Fenster-Einbau nach RAL (3-Ebenen: innen dicht, Mitte Dämmung, außen schlagregendicht): "
            "Kompriband + Folien fotografieren. Falscher Einbau = Zugluft, Wasser, Schimmel an Laibung.\n"
            "• Dach: Unterdeckbahn überlappend, Konterlattung für Hinterlüftung, Schneefang/Traufblech. "
            "Fehlende Hinterlüftung = Kondensat, verfaulte Lattung in 5 Jahren.\n"
            "• Fassade/WDVS: Dübelbild + Armierung (Überlappung 10 cm, Diagonalarmierung an Ecken!) fotografieren. "
            "Sockel mit Feuchteschutz, kein WDVS bis ins Erdreich ohne Schutz. Putz nur auf trockenem Untergrund.\n"
            "• Entwässerung: Dachrinne mit Gefälle, Fallrohre an Grundleitung angeschlossen (nicht versickern "
            "lassen neben Fundament!). Dichtprobe bei Regen fotografieren.\n"
            "• Einbruchschutz: Fenster mind. RC2 im EG, abschließbare Griffe, Haustür mit Mehrfachverriegelung — "
            "nachrüsten teurer als gleich bestellen.\n"
            "• FOTO-PFLICHT: Dampfbremse-Nähte + Manschetten, Fenster-Anschlussfugen (alle 4 Seiten je Fenster), "
            "Dach-Details (First/Traufe/Kehl), WDVS-Armierung + Dübelbild — alles VOR Verkleidung bzw. Gerüstabbau fotografieren."
        ),
        "items": [
            ("Dampfbremse / Luftdichtheit lückenlos verklebt", "Jede Naht + Manschette fotografieren. Blower-Door-Termin VOR Verkleidung einplanen.", True),
            ("Dachdämmung lückenlos (Zwischen + Aufdachdämmung)", "Fehlstellen = Wärmebrücken (Infrarot-Spuren). Dämmstärke + Hersteller notieren.", True),
            ("Fenster RAL-montiert (Folie + Kompriband)", "Alle 4 Seiten pro Fenster fotografieren. Anpressdruck + Gängigkeit prüfen.", True),
            ("Dacheindeckung + Unterdeckbahn + Hinterlüftung ok", "First/Traufe/Kehl Details fotografieren. Sturmklammern wo vorgeschrieben.", True),
            ("Fassade: Armierung, Dübel, Sockelabdichtung", "Diagonalarmierung an Öffnungen fotografieren. Putz-Trocknungszeiten einhalten.", True),
            ("Dachrinne & Fallrohre mit Anschluss", "Wasserprobe bei Regen. Mündung nicht ans Fundament — Foto.", False),
            ("Haustür + RC2-Beschläge im EG", "Schließzylinder mit Notfunktion, Foto Typenschild. Schlüsselübergabe protokollieren.", False),
            ("Gerüst-Abnahme & Beschädigungen geprüft", "Fassade auf Kratzer/Dellen vor Gerüstabbau prüfen + fotografieren.", False),
        ],
    },
    {
        "key": "haustechnik", "titel": "5. Haustechnik ROH: Elektro, Sanitär, Heizung, Lüftung, Netzwerk",
        "beschreibung": "Alle Leitungen VOR Putz/Estrich — wichtigste Doku-Phase überhaupt!",
        "fallstricke": (
            "FALLSTRICKE — unbedingt beachten:\n"
            "• DOKU IST ALLES: Von JEDEM Raum vor dem Verschließen Fotos aller 4 Wände + Decke + Boden mit "
            "Zollstock (Höhe/Abstand zu Ecke) machen und Leitungen SOFORT in den Leitungskataster eintragen "
            "(Raum, Wand, Höhe, Typ). In 3 Jahren weiß niemand mehr, wo das 5×2,5er oder die Wasserleitung liegt — "
            "Bohrschaden kostet tausende.\n"
            "• Elektro: Leitungsquerschnitte (1,5er Licht, 2,5er Steckdosen, Herd 5×2,5, Wallbox 5×6–10 + Datenkabel), "
            "eigene Stromkreise für Küche/WaMa/Trockner/Geschirrspüler, FI 30 mA, Überspannungsschutz Typ 1+2, "
            "ausreichend Steckdosen (Profi-Tipp: doppelt so viele wie gedacht + Leerrohre!). Verteilerschrank "
            "mit Reserveplätzen + beschriftete Stromkreise fotografieren.\n"
            "• Wasser/Abwasser: Druckprobe (Wasser 10–15 bar / Luft) mit Protokoll VOR Estrich, Zirkulation für "
            "Warmwasser, Absperrhähne pro Strang, Schallentkopplung (Rohr-in-Rohr, Dämmung). Dämmen aller "
            "Warm-/Kaltleitungen gegen Kondensat + Energieverlust.\n"
            "• Heizung: Hydraulischer Abgleich + Heizlastberechnung (nicht Pi×Daumen!), Fußbodenheizung: "
            "Verlegeabstand + Heizkreise fotografieren + Heizkreisplan sichern. Estrich-Aufheizprotokoll beachten.\n"
            "• Lüftung/KWL: Kondensatgefälle, Schalldämpfer, Filterzugänglichkeit, Einregulierung. Falsche "
            "Dimensionierung = Lärm + Zug.\n"
            "• Netzwerk/Smart: CAT7 + Leerrohre sternförmig zum Verteiler, Glasfaser-Leerrohr ins Haus, "
            "Sat/Klingel/Türsprechanlage + PoE für Kameras gleich mitlegen. Nachträglich geht fast nichts mehr.\n"
            "• KEIN Verputzen/Estrich ohne Freigabe: Druckprotokolle + Fotos + Kataster-Einträge zuerst!\n"
            "• FOTO-PFLICHT: jeder Raum 4 Wände + Decke + Boden mit Zollstock (Höhe/Abstände), Verteiler beschriftet, "
            "Manometer der Druckprobe, Heizkreis-Verlegebild — alles SOFORT hochladen + in den Leitungskataster eintragen."
        ),
        "items": [
            ("Jeder Raum: 4 Wände + Decke + Boden fotografiert (mit Zollstock)", "Pflicht! Fotos sofort hochladen + beschriften. Nach Putz ist alles weg.", True),
            ("Elektro: Querschnitte, Stromkreise, FI, Überspannungsschutz", "Verteiler beschriftet fotografieren. Stromkreisliste in Anleitungen ablegen.", True),
            ("Steckdosen-/Schalter-/Netzwerk-Positionen stimmen", "Mit Möbelplan abgleichen (Betthöhe USB, TV, Schreibtisch). Fehlende Dose JETZT nachrüsten.", True),
            ("Wasserleitungen gedämmt + Druckprobe protokolliert", "Protokoll + Manometer-Foto. Absperrungen + Filter zugänglich?", True),
            ("Abwasser: Gefälle, Belüftung, Schalldämmung", "Ablaufprobe (Eimer-Test). Siphons + Revisionsöffnungen fotografieren.", True),
            ("Fußbodenheizung: Verlegebild + Heizkreise dokumentiert", "Jeden Heizkreis fotografieren, Plan sichern. Aufheizprotokoll später beachten.", True),
            ("Lüftung/KWL: Verlauf, Gefälle, Schalldämpfer", "Zuluft/Abluft-Räume korrekt? Filterwechsel-Weg fotografieren.", True),
            ("Netzwerk CAT7 + Leerrohre sternförmig zum Verteiler", "Jedes Kabel beschriftet (Dose ↔ Patchfeld). Messprotokoll verlangen.", True),
            ("Wallbox / PV-Vorbereitung (Querschnitt + Datenkabel + Zählerplatz)", "Leerrohr zum Dach + zum Stellplatz. Zählerschrank mit APZ-Feld fotografieren.", True),
            ("Freigabe erteilt: Doku + Protokolle vollständig VOR Putz/Estrich", "Check: Fotos hochgeladen? Kataster eingetragen? Protokolle abgeheftet? Erst dann freigeben.", True),
        ],
    },
    {
        "key": "estrich", "titel": "6. Estrich, Putz, Trockenbau, Abdichtung innen",
        "beschreibung": "Nass- und Trockenbau, Feuchte- und Schallschutz innen.",
        "fallstricke": (
            "FALLSTRICKE — unbedingt beachten:\n"
            "• Estrich-Aufheiz- & Belegreif-Protokoll: Zementestrich mind. 21–28 Tage, Anhydrit auf Heizung "
            "aufheizen nach Protokoll + CM-Messung (Belegreif!). Zu früh belegt = Blasen, Risse, Schimmel unter "
            "Belag, Gewährleistungsverlust.\n"
            "• Randdämmstreifen & Bewegungsfugen: Estrich darf nirgends an Wand/Tür anstoßen (Schallbrücke!). "
            "Fugenplan fotografieren, Fugen nie überbrücken.\n"
            "• Bad-Abdichtung (DIN 18534): Verbundabdichtung + Dichtbänder an Ecken/Durchdringungen 2-lagig, "
            "Fotos JEDER Schicht. Silikon ist Wartungsfuge, keine Abdichtung! Gefälle zum Ablauf 1–2 %.\n"
            "• Putz: Untergrund vornässen/grundieren, Trocknungszeit (1 Tag pro mm!), keine Zwangstrocknung "
            "(Risse). Ecken mit Gewebe, Stöße armieren.\n"
            "• Trockenbau: Profile + Dämmung + doppelte Beplankung im Bad (Imprägniert GKBI!), Dampfbremse "
            "nicht verletzen. Schraubenabstände + Stöße versetzt fotografieren.\n"
            "• Lüften & Heizen in der Bauphase: Stoßlüften + Bautrockner-Protokoll, Luftfeuchte messen "
            "(<60 %). Sonst Schimmel hinter Folien/Platten.\n"
            "• FOTO-PFLICHT: Randdämmstreifen + Fugen, Bad-Abdichtung JEDER Schicht (Ecken + Durchdringungen), "
            "Gefälle-Nachweis am Ablauf, CM-Messwert — alles VOR Fliese/Belag fotografieren."
        ),
        "items": [
            ("Randdämmstreifen + Fugenplan eingehalten", "Foto: Estrich berührt keine Wand. Fugen übernommen, nicht übermörtelt.", True),
            ("Estrich-Aufheizprotokoll + CM-Messung (belegreif)", "Protokoll abheften, Messwert notieren. Freigabe vom Bodenleger schriftlich.", True),
            ("Bad-Verbundabdichtung 2-lagig + Dichtbänder fotografiert", "Jede Ecke + Durchdringung (Armatur, Ablauf) Foto. Abnahme VOR Fliese.", True),
            ("Gefälle zu Ablauf/Bodengleiche Dusche geprüft", "Wasserprobe (läuft ab, keine Pfütze). Foto mit Wasserwaage.", True),
            ("Putz: Grundierung, Armierung, Trocknung", "Risskontrolle bei Streiflicht. Feuchte messen vor Maler/Fliese.", False),
            ("Trockenbau: Dämmung, Beplankung, Schraubenbild", "Hohlräume für Leitungen fotografieren VOR dem Schließen.", True),
            ("Bautrocknung & Lüftungsprotokoll geführt", "Täglich Feuchte + Temperatur notieren. Schimmel sofort melden + fotografieren.", False),
        ],
    },
    {
        "key": "finish", "titel": "7. Innenausbau Finish: Boden, Maler, Türen, Endmontage",
        "beschreibung": "Sichtbare Oberflächen + Endmontage Sanitär/Elektro.",
        "fallstricke": (
            "FALLSTRICKE — unbedingt beachten:\n"
            "• Streiflicht-Abnahme: Wände/Böden bei Streiflicht (Taschenlampe flach) prüfen — erst dann zahlen. "
            "Q3/Q4-Spachtelung für glatte Wände vereinbaren, Q2 reicht nur für Raufaser.\n"
            "• Boden: Dehnungsfugen an Übergängen + Heizkreis-Verteiler zugänglich lassen. Silikon-/ "
            "Wartungsfugen dokumentieren. Ersatzfliesen/-parkett (1–2 Pakete) sichern + lagern!\n"
            "• Türen/Zargen: Lotrecht + Luftspalt, Schließtest, Drückerhöhe einheitlich. Bodenspalt für "
            "Lüftungs-Verbund (KWL!) beachten.\n"
            "• Sanitär-Endmontage: Dichtheitsprobe nach Montage, Silikonfugen fotografieren, Armaturen- "
            "Modelle + Ersatzteile (Dichtungen!) in Anleitungen ablegen.\n"
            "• Elektro-Endmontage: Jede Steckdose/Lampe/Schalter testen + protokollieren, FI-Testknopf, "
            "Beschriftung Verteiler final fotografieren. Rauchmelder (Pflicht!) vernetzt + mit Fernwartung.\n"
            "• Schlüsselmanagement: Schließanlage protokollieren (wer hat welchen Schlüssel/Zylinder), "
            "Bauzylinder gegen endgültige tauschen.\n"
            "• FOTO-PFLICHT: Streiflicht-Mängel (mit Krepp markiert), jede Silikonfuge, Verteiler final beschriftet, "
            "Chargennummern von Boden/Fliesen + eingelagerte Ersatzpakete."
        ),
        "items": [
            ("Streiflicht-Abnahme Wände/Decken (Q3/Q4)", "Mängel mit Malerkrepp markieren + fotografieren. Nachbesserung schriftlich mit Frist.", True),
            ("Boden: Fugen, Übergänge, Ersatzmaterial gesichert", "Foto Chargennummer. 1–2 Pakete Reserve einlagern + notieren wo.", True),
            ("Türen: Lot, Spalt, Schließtest, Drückerhöhe", "Jede Tür öffnen/schließen + abschließen testen. Mangel fotografieren.", False),
            ("Sanitär-Endmontage dicht + Silikonfugen ok", "Druck-/Ablauf-Test, Foto jeder Fuge. Armaturen-Modelle in Anleitungen.", True),
            ("Elektro-Endmontage: alle Dosen/Lampen getestet", "Prüfprotokoll + Verteiler-Foto final. FI-Test + Rauchmelder-Test dokumentieren.", True),
            ("Maler: Deckung, Kanten, Schutz von Böden/Fenstern", "Klebeband-Rückstände sofort rügen. Farbcodes (RAL/NCS) in Anleitungen sichern!", False),
            ("Schließanlage + Schlüsselprotokoll", "Zylinderliste + Übergabe unterschreiben lassen. Bauzylinder getauscht?", False),
        ],
    },
    {
        "key": "aussen", "titel": "8. Außenanlagen, Zufahrt, Terrasse",
        "beschreibung": "Entwässerung außen, Pflaster, Zaun, Garten — oft unterschätzt.",
        "fallstricke": (
            "FALLSTRICKE — unbedingt beachten:\n"
            "• Gefälle VOM Haus weg (mind. 2 % auf 3 m): Häufigster Fehler — Wasser läuft zum Sockel → Keller "
            "nass. Mit Wasserwaage/Richtschnur prüfen + fotografieren.\n"
            "• Sockel- & Spritzwasserschutz: Noppenbahn + Kiesstreifen 20–30 cm, kein Erdreich/ Mulch bis an "
            "Putz. Pflaster nie höher als Abdichtungsoberkante.\n"
            "• Versickerung & Drainage: Rigole/Versickerung genehmigt? Überlauf wohin bei Starkregen? "
            "Rückstau in Keller verhindern. Dichtprobe bei Regen.\n"
            "• Leerrohre für später: Strom/Wasser/Netzwerk zu Garage, Gartenhaus, Torantrieb, Kameras, "
            "Bewässerung JETZT mitlegen (mit Zugdraht!). Fotos + Kataster.\n"
            "• Pflaster-Unterbau verdichten + Frostschutz, Fugen einsanden. Setzung fotografieren (vor/nach Rütteln).\n"
            "• Grenzbebauung/Zaunhöhe mit Nachbar + Bebauungsplan abgleichen — Rückbau ist teuer.\n"
            "• FOTO-PFLICHT: Gefälle-Nachweis (Wasserwaage/Richtschnur), Sockel rund ums Haus, "
            "Leerrohr-Verläufe + Anschlüsse (Strom/Wasser/Netz), Pflaster-Unterbau VOR dem Rütteln."
        ),
        "items": [
            ("Gefälle vom Haus weg (2 %) geprüft", "Foto mit Wasserwaage. Pfützen-Test bei Regen.", True),
            ("Sockelabdichtung + Kiesstreifen vorhanden", "Kein Erdreich am Putz. Foto Sockel rund ums Haus.", True),
            ("Regenentwässerung angeschlossen & versickert", "Überlauf bei Starkregen simulieren. Rückstau-Test.", False),
            ("Leerrohre für Strom/Wasser/Netz außen verlegt", "Verlauf fotografieren + in Kataster. Zugdraht drin?", True),
            ("Pflaster-Unterbau verdichtet + Frostschutz", "Schichtdicken fotografieren. Rüttelprotokoll.", False),
            ("Zaun/Tor: Höhe, Grenze, Fundamente", "Nachbarzustimmung wo nötig. Torantrieb-Strom + Fundament Foto.", False),
        ],
    },
    {
        "key": "abnahme", "titel": "9. Abnahme, Mängel, Dokumentation & Übergabe",
        "beschreibung": "Förmliche Abnahme, Restarbeiten, Unterlagen für Betrieb & Gewährleistung.",
        "fallstricke": (
            "FALLSTRICKE — unbedingt beachten:\n"
            "• Förmliche Abnahme mit Protokoll (keine konkludente Abnahme durch Einzug!): Begehung mit "
            "Sachverständigem, Mängel mit Frist + Einbehalt (mind. 2× Mängelbeseitigungskosten) schriftlich. "
            "Ohne Protokoll beginnt Gewährleistung + Beweislastumkehr trotzdem — aber Mängel später schwer "
            "durchsetzbar.\n"
            "• Vollständige Unterlagen einfordern: Revisionspläne (Elektro, Sanitär, Heizung), Heizkreispläne, "
            "Leitungspläne, Statik, Energienachweis, Blower-Door-Protokoll, Druckprotokolle, Schornsteinfeger- "
            "Bescheinigung, Wartungsverträge, Garantien, Bedienungsanleitungen. Alles hier in der App ablegen "
            "(Fotos/Anleitungen/Kataster).\n"
            "• Zählerstände + Verbräuche bei Übergabe fotografieren (Strom, Wasser, Gas, Wärme). "
            "Versicherungen auf Wohngebäude umstellen.\n"
            "• Wartungsplan anlegen: Heizung jährlich, Lüftungsfilter alle 3–6 Monate, Rückstau/Hebeanlage "
            "halbjährlich, Silikonfugen jährlich prüfen, Dachrinne Herbst. In Anleitungen mit Intervall eintragen.\n"
            "• Restmängel nachverfolgen: Fristen kalendarisch überwachen, nach Fristablauf Ersatzvornahme "
            "androhen (schriftlich!). Fotos vorher/nachher.\n"
            "• SICHERUNG: Datenbank + Fotos exportieren (Einstellungen → Backup) und extern lagern (USB). "
            "Diese Doku entscheidet in 10 Jahren über Wert und Reparaturkosten.\n"
            "• FOTO-PFLICHT: Abnahmeprotokoll (Scan als PDF), jeder Mangel vorher/nachher, alle Zählerstände, "
            "übergebene Revisionspläne + Schlüsselprotokoll."
        ),
        "items": [
            ("Förmliche Abnahme mit Protokoll + Sachverständiger", "Protokoll als PDF hochladen. Einbehalt schriftlich festhalten.", True),
            ("Mängelliste mit Fristen + Fotos erstellt", "Jeder Mangel: Foto + Frist + Verantwortlicher. Nachkontrolle terminieren.", True),
            ("Revisionspläne & Protokolle vollständig übergeben", "Check: Elektro/Sanitär/Heizung/Lüftung, Blower-Door, Druck, Schornsteinfeger.", True),
            ("Zählerstände fotografiert & umgemeldet", "Foto aller Zähler + Zählernummern. Versorger + Versicherungen umgestellt.", True),
            ("Wartungsplan + Anleitungen hinterlegt", "Jedes Gerät mit Intervall in Anleitungen. Filter-/Ersatzteil-Typen notieren.", False),
            ("Schlüssel, Codes, Passwörter übergeben & dokumentiert", "Briefkasten, Fenster, Heizung, Netzwerk, Wallbox-Codes sicher hinterlegen.", False),
            ("Backup (DB + Fotos) extern gesichert", "Einstellungen → Backup herunterladen + auf USB/NAS kopieren. Test-Rücksicherung prüfen.", True),
        ],
    },
]


# ----------------------------------------------------------------- DB
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def hash_pw(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 200_000).hex()


def init_db():
    db = sqlite3.connect(DB_PATH)
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS users(
          id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL,
          password_hash TEXT NOT NULL, salt TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS projects(
          id INTEGER PRIMARY KEY, name TEXT NOT NULL,
          bauherr TEXT DEFAULT '', adresse TEXT DEFAULT '',
          flurstueck TEXT DEFAULT '', bauweise TEXT DEFAULT '',
          planer TEXT DEFAULT '', bauleiter TEXT DEFAULT '',
          firmen TEXT DEFAULT '', start_datum TEXT DEFAULT '',
          ende_geplant TEXT DEFAULT '', budget TEXT DEFAULT '',
          status TEXT DEFAULT 'aktiv', notizen TEXT DEFAULT '',
          erstellt_am TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS phases(
          id INTEGER PRIMARY KEY, sort INTEGER, key TEXT UNIQUE,
          titel TEXT, beschreibung TEXT DEFAULT '', fallstricke TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS checklist(
          id INTEGER PRIMARY KEY, phase_id INTEGER REFERENCES phases(id),
          sort INTEGER, titel TEXT NOT NULL,
          detail TEXT DEFAULT '', pflicht_foto INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS project_checks(
          id INTEGER PRIMARY KEY,
          project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
          checklist_id INTEGER REFERENCES checklist(id),
          erledigt INTEGER DEFAULT 0, erledigt_am TEXT DEFAULT '',
          notiz TEXT DEFAULT '',
          UNIQUE(project_id, checklist_id));
        CREATE TABLE IF NOT EXISTS photos(
          id INTEGER PRIMARY KEY,
          project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
          phase_id INTEGER REFERENCES phases(id),
          checklist_id INTEGER REFERENCES checklist(id),
          dateiname TEXT NOT NULL, originalname TEXT DEFAULT '',
          beschreibung TEXT DEFAULT '', raum TEXT DEFAULT '',
          aufgenommen_am TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS leitungen(
          id INTEGER PRIMARY KEY,
          project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
          kategorie TEXT DEFAULT '', titel TEXT NOT NULL,
          raum_wand TEXT DEFAULT '', hoehe_verlauf TEXT DEFAULT '',
          material TEXT DEFAULT '', beschreibung TEXT DEFAULT '',
          erstellt_am TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS anleitungen(
          id INTEGER PRIMARY KEY,
          project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
          titel TEXT NOT NULL, kategorie TEXT DEFAULT '',
          inhalt TEXT DEFAULT '', erstellt_am TEXT DEFAULT '');
        """
    )
    # Seed Phasen + Checklisten (idempotent über key/titel)
    for i, ph in enumerate(PHASES_SEED):
        row = db.execute("SELECT id FROM phases WHERE key=?", (ph["key"],)).fetchone()
        if row:
            pid = row[0]
            db.execute(
                "UPDATE phases SET sort=?, titel=?, beschreibung=?, fallstricke=? WHERE id=?",
                (i, ph["titel"], ph["beschreibung"], ph["fallstricke"], pid),
            )
        else:
            cur = db.execute(
                "INSERT INTO phases(sort,key,titel,beschreibung,fallstricke) VALUES(?,?,?,?,?)",
                (i, ph["key"], ph["titel"], ph["beschreibung"], ph["fallstricke"]),
            )
            pid = cur.lastrowid
        for j, (titel, detail, pflicht) in enumerate(ph["items"]):
            ex = db.execute(
                "SELECT id FROM checklist WHERE phase_id=? AND titel=?", (pid, titel)
            ).fetchone()
            if ex:
                db.execute(
                    "UPDATE checklist SET sort=?, detail=?, pflicht_foto=? WHERE id=?",
                    (j, detail, 1 if pflicht else 0, ex[0]),
                )
            else:
                db.execute(
                    "INSERT INTO checklist(phase_id,sort,titel,detail,pflicht_foto) VALUES(?,?,?,?,?)",
                    (pid, j, titel, detail, 1 if pflicht else 0),
                )
    # Standard-User admin/admin (nur anlegen wenn leer)
    if not db.execute("SELECT id FROM users LIMIT 1").fetchone():
        salt = secrets.token_hex(16)
        db.execute(
            "INSERT INTO users(username,password_hash,salt) VALUES(?,?,?)",
            ("admin", hash_pw("admin", salt), salt),
        )
    db.commit()
    db.close()


def current_user():
    if "uid" in session:
        try:
            db = get_db()
            return db.execute("SELECT * FROM users WHERE id=?", (session["uid"],)).fetchone()
        except Exception:
            traceback.print_exc()
            return None
    return None


def login_required(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        if not current_user():
            return redirect(url_for("login", next=request.path))
        return fn(*a, **kw)
    return wrapper


def ensure_project_checks(db, project_id: int):
    ids = [r[0] for r in db.execute("SELECT id FROM checklist").fetchall()]
    for cid in ids:
        db.execute(
            "INSERT OR IGNORE INTO project_checks(project_id, checklist_id) VALUES(?,?)",
            (project_id, cid),
        )


def project_progress(db, project_id: int):
    total = db.execute(
        "SELECT COUNT(*) FROM project_checks WHERE project_id=?", (project_id,)
    ).fetchone()[0] or 0
    done = db.execute(
        "SELECT COUNT(*) FROM project_checks WHERE project_id=? AND erledigt=1", (project_id,)
    ).fetchone()[0] or 0
    return (done, total, round(done / total * 100) if total else 0)


def parse_phase_inhalt(raw):
    """Strukturiert den Phasen-Infotext ('• Titel: Text ...', '• FOTO-PFLICHT: ...')
    in einzelne Risiko-Karten + separaten Foto-Hinweis.
    Rueckgabe: (risiken[{t, x}], foto|None). Robust gegen Formatvarianten."""
    risiken = []
    foto = None
    cur_t, cur_x = None, None

    def flush():
        nonlocal foto, cur_t, cur_x
        t = (cur_t or "").strip()
        x = (cur_x or "").strip()
        if t or x:
            if "FOTO" in t.upper():
                foto = x if not foto else (foto + " " + x)
            else:
                risiken.append({"t": t, "x": x})
        cur_t, cur_x = None, None

    for line in (raw or "").splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("•"):
            flush()
            body = s[1:].strip()
            if ":" in body:
                t, x = body.split(":", 1)
                cur_t, cur_x = t.strip(), x.strip()
            else:
                cur_t, cur_x = "", body
        elif s.upper().startswith("FALLSTRICKE"):
            continue  # Ueberschrift, wird im Template fest gerendert
        elif cur_t is None and cur_x is None:
            continue  # Streutext vor dem ersten Bullet ignorieren
        else:
            cur_x = ((cur_x or "") + " " + s).strip()
    flush()
    return risiken, foto


# ----------------------------------------------------------------- Routes
@app.route("/login", methods=["GET", "POST"])
def login():
    err = ""
    if request.method == "POST":
        try:
            u = request.form.get("username", "").strip()
            p = request.form.get("password", "")
            db = get_db()
            row = db.execute("SELECT * FROM users WHERE username=?", (u,)).fetchone()
            if row and hash_pw(p, row["salt"]) == row["password_hash"]:
                session["uid"] = row["id"]
                session["username"] = row["username"]
                return redirect(request.args.get("next") or url_for("index"))
            err = "Anmeldung fehlgeschlagen (Benutzer oder Passwort falsch)."
        except Exception:
            traceback.print_exc()
            err = "Fehler bei Anmeldung:\n" + traceback.format_exc()
    return render_template("login.html", err=err)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


IMG_EXT = ("%.png", "%.jpg", "%.jpeg", "%.webp", "%.gif")


def is_image_name(name):
    n = (name or "").lower()
    return n.endswith((".png", ".jpg", ".jpeg", ".webp", ".gif"))


def fmt_size(num_bytes):
    try:
        b = float(num_bytes)
    except (TypeError, ValueError):
        return "–"
    if b >= 1048576:
        return f"{b / 1048576:.1f} MB"
    if b >= 1024:
        return f"{b / 1024:.0f} KB"
    return f"{int(b)} B"


def dir_size(path):
    total, count = 0, 0
    for root, _, files in os.walk(path):
        for f in files:
            fp = os.path.join(root, f)
            try:
                if not os.path.islink(fp):
                    total += os.path.getsize(fp)
                    count += 1
            except OSError:
                pass
    return total, count


@app.route("/")
@login_required
def index():
    db = get_db()
    projects = db.execute("SELECT * FROM projects ORDER BY id DESC").fetchall()
    phases = db.execute("SELECT * FROM phases ORDER BY sort").fetchall()
    cards = []
    g_done = g_total = 0
    for p in projects:
        ensure_project_checks(db, p["id"])
        d, t, pc = project_progress(db, p["id"])
        g_done += d
        g_total += t
        phbars = []
        for ph in phases:
            dd = db.execute(
                """SELECT COUNT(*) FROM project_checks pc JOIN checklist c ON c.id=pc.checklist_id
                   WHERE pc.project_id=? AND c.phase_id=? AND pc.erledigt=1""",
                (p["id"], ph["id"])).fetchone()[0]
            tt = db.execute("SELECT COUNT(*) FROM checklist WHERE phase_id=?", (ph["id"],)).fetchone()[0]
            phbars.append({"titel": ph["titel"], "done": dd, "total": tt,
                           "pct": round(dd / tt * 100) if tt else 0})
        thumbs = db.execute(
            """SELECT dateiname, originalname, beschreibung FROM photos
               WHERE project_id=? AND (dateiname LIKE '%.png' OR dateiname LIKE '%.jpg'
                OR dateiname LIKE '%.jpeg' OR dateiname LIKE '%.webp' OR dateiname LIKE '%.gif')
               ORDER BY id DESC LIMIT 4""", (p["id"],)).fetchall()
        nf = db.execute("SELECT COUNT(*) FROM photos WHERE project_id=?", (p["id"],)).fetchone()[0]
        nl = db.execute("SELECT COUNT(*) FROM leitungen WHERE project_id=?", (p["id"],)).fetchone()[0]
        na = db.execute("SELECT COUNT(*) FROM anleitungen WHERE project_id=?", (p["id"],)).fetchone()[0]
        cards.append({"p": p, "d": d, "t": t, "pc": pc, "phbars": phbars,
                      "thumbs": thumbs, "nf": nf, "nl": nl, "na": na})
    db.commit()
    recent = db.execute(
        """SELECT ph.dateiname, ph.beschreibung, ph.originalname, ph.aufgenommen_am,
                  pr.name AS pname, pr.id AS pid
           FROM photos ph JOIN projects pr ON pr.id=ph.project_id
           WHERE ph.dateiname LIKE '%.png' OR ph.dateiname LIKE '%.jpg'
              OR ph.dateiname LIKE '%.jpeg' OR ph.dateiname LIKE '%.webp' OR ph.dateiname LIKE '%.gif'
           ORDER BY ph.id DESC LIMIT 8""").fetchall()
    stats = {"nproj": len(projects), "done": g_done, "total": g_total,
             "pct": round(g_done / g_total * 100) if g_total else 0,
             "nfotos": db.execute("SELECT COUNT(*) FROM photos").fetchone()[0],
             "nleit": db.execute("SELECT COUNT(*) FROM leitungen").fetchone()[0]}
    return render_template("dashboard.html", cards=cards, recent=recent, stats=stats,
                           user=current_user())


@app.route("/projekt/neu", methods=["GET", "POST"])
@login_required
def projekt_neu():
    if request.method == "POST":
        try:
            db = get_db()
            f = request.form
            cur = db.execute(
                """INSERT INTO projects(name,bauherr,adresse,flurstueck,bauweise,planer,
                   bauleiter,firmen,start_datum,ende_geplant,budget,status,notizen,erstellt_am)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (f.get("name", "Mein Bauvorhaben"), f.get("bauherr", ""), f.get("adresse", ""),
                 f.get("flurstueck", ""), f.get("bauweise", ""), f.get("planer", ""),
                 f.get("bauleiter", ""), f.get("firmen", ""), f.get("start_datum", ""),
                 f.get("ende_geplant", ""), f.get("budget", ""), f.get("status", "aktiv"),
                 f.get("notizen", ""), datetime.now().strftime("%Y-%m-%d %H:%M")),
            )
            pid = cur.lastrowid
            ensure_project_checks(db, pid)
            # Start-Anleitungen (Wartungs-Grundgerüst)
            db.execute(
                "INSERT INTO anleitungen(project_id,titel,kategorie,inhalt,erstellt_am) VALUES(?,?,?,?,?)",
                (pid, "Heizung — Bedienung & Wartung", "Haustechnik",
                 "Hier Heizungstyp, Vorlauf, Absenkzeiten, Wartungsintervall + Fachfirma eintragen.",
                 datetime.now().strftime("%Y-%m-%d")),
            )
            db.commit()
            flash("Projekt angelegt.", "ok")
            return redirect(url_for("projekt_detail", pid=pid))
        except Exception:
            traceback.print_exc()
            flash("Fehler beim Anlegen:\n" + traceback.format_exc(), "err")
    return render_template("project_form.html", p=None)


@app.route("/projekt/<int:pid>")
@login_required
def projekt_detail(pid):
    db = get_db()
    p = db.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    if not p:
        abort(404)
    ensure_project_checks(db, pid)
    db.commit()
    phases = db.execute("SELECT * FROM phases ORDER BY sort").fetchall()
    # Checks pro Phase mit Erledigt-Status + strukturierte Fallstricke-Karten.
    # Nur die erste unerledigte Phase ist aufgeklappt (Rest: Accordion).
    data = []
    opened = False
    for ph in phases:
        items = db.execute(
            """SELECT c.*, pc.erledigt, pc.erledigt_am, pc.notiz, pc.id AS pc_id,
                      (SELECT COUNT(*) FROM photos WHERE project_id=? AND checklist_id=c.id) AS fotos
               FROM checklist c LEFT JOIN project_checks pc
                 ON pc.checklist_id=c.id AND pc.project_id=?
               WHERE c.phase_id=? ORDER BY c.sort""",
            (pid, pid, ph["id"]),
        ).fetchall()
        done = sum(1 for i in items if i["erledigt"])
        risiken, foto = parse_phase_inhalt(ph["fallstricke"])
        is_open = (done < len(items)) and not opened
        if done < len(items):
            opened = True
        data.append({"ph": ph, "items": items, "done": done, "total": len(items),
                     "risiken": risiken, "foto": foto, "open": is_open})
    done, total, pct = project_progress(db, pid)
    fotos_total = db.execute("SELECT COUNT(*) FROM photos WHERE project_id=?", (pid,)).fetchone()[0]
    leit_total = db.execute("SELECT COUNT(*) FROM leitungen WHERE project_id=?", (pid,)).fetchone()[0]
    recent = db.execute(
        """SELECT dateiname, originalname, beschreibung FROM photos
           WHERE project_id=? AND (dateiname LIKE '%.png' OR dateiname LIKE '%.jpg'
            OR dateiname LIKE '%.jpeg' OR dateiname LIKE '%.webp' OR dateiname LIKE '%.gif')
           ORDER BY id DESC LIMIT 6""", (pid,)).fetchall()
    return render_template("project_detail.html", p=p, data=data, done=done,
                           total=total, pct=pct, fotos_total=fotos_total,
                           leit_total=leit_total, recent=recent)


@app.route("/projekt/<int:pid>/edit", methods=["GET", "POST"])
@login_required
def projekt_edit(pid):
    db = get_db()
    p = db.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    if not p:
        abort(404)
    if request.method == "POST":
        try:
            f = request.form
            db.execute(
                """UPDATE projects SET name=?,bauherr=?,adresse=?,flurstueck=?,bauweise=?,
                   planer=?,bauleiter=?,firmen=?,start_datum=?,ende_geplant=?,budget=?,
                   status=?,notizen=? WHERE id=?""",
                (f.get("name"), f.get("bauherr"), f.get("adresse"), f.get("flurstueck"),
                 f.get("bauweise"), f.get("planer"), f.get("bauleiter"), f.get("firmen"),
                 f.get("start_datum"), f.get("ende_geplant"), f.get("budget"),
                 f.get("status"), f.get("notizen"), pid),
            )
            db.commit()
            flash("Projekt gespeichert.", "ok")
            return redirect(url_for("projekt_detail", pid=pid))
        except Exception:
            traceback.print_exc()
            flash("Fehler:\n" + traceback.format_exc(), "err")
    return render_template("project_form.html", p=p)


@app.route("/projekt/<int:pid>/loeschen", methods=["POST"])
@login_required
def projekt_loeschen(pid):
    try:
        db = get_db()
        # Dateien mitlöschen
        for r in db.execute("SELECT dateiname FROM photos WHERE project_id=?", (pid,)).fetchall():
            try:
                os.remove(os.path.join(UPLOAD_DIR, r["dateiname"]))
            except OSError:
                pass
        db.execute("DELETE FROM projects WHERE id=?", (pid,))
        db.commit()
        flash("Projekt gelöscht.", "ok")
    except Exception:
        traceback.print_exc()
        flash("Fehler:\n" + traceback.format_exc(), "err")
    return redirect(url_for("index"))


@app.route("/projekt/<int:pid>/check/<int:cid>/toggle", methods=["POST"])
@login_required
def check_toggle(pid, cid):
    try:
        db = get_db()
        row = db.execute(
            "SELECT erledigt FROM project_checks WHERE project_id=? AND checklist_id=?",
            (pid, cid)).fetchone()
        new = 0 if (row and row["erledigt"]) else 1
        db.execute(
            "UPDATE project_checks SET erledigt=?, erledigt_am=? WHERE project_id=? AND checklist_id=?",
            (new, datetime.now().strftime("%Y-%m-%d %H:%M") if new else "", pid, cid),
        )
        db.commit()
    except Exception:
        traceback.print_exc()
        flash("Fehler:\n" + traceback.format_exc(), "err")
    return redirect(url_for("projekt_detail", pid=pid) + f"#c{cid}")


@app.route("/projekt/<int:pid>/check/<int:cid>/notiz", methods=["POST"])
@login_required
def check_notiz(pid, cid):
    try:
        db = get_db()
        db.execute(
            "UPDATE project_checks SET notiz=? WHERE project_id=? AND checklist_id=?",
            (request.form.get("notiz", ""), pid, cid),
        )
        db.commit()
        flash("Notiz gespeichert.", "ok")
    except Exception:
        traceback.print_exc()
        flash("Fehler:\n" + traceback.format_exc(), "err")
    return redirect(url_for("projekt_detail", pid=pid) + f"#c{cid}")


def _save_upload(file_storage):
    ext = file_storage.filename.rsplit(".", 1)[-1].lower() if "." in file_storage.filename else "jpg"
    if ext not in ALLOWED_EXT:
        ext = "jpg"
    fname = datetime.now().strftime("%Y%m%d_%H%M%S_") + secrets.token_hex(4) + "." + ext
    dest = os.path.join(UPLOAD_DIR, fname)
    file_storage.save(dest)
    return fname


@app.route("/projekt/<int:pid>/check/<int:cid>/foto", methods=["POST"])
@login_required
def check_foto(pid, cid):
    """Direkt-Foto zu einem Bauschritt (Handy-Kamera via capture-Attribut).
    Verknuepft Foto mit Phase + Checklistenpunkt."""
    try:
        db = get_db()
        row = db.execute("SELECT phase_id FROM checklist WHERE id=?", (cid,)).fetchone()
        if not row:
            abort(404)
        f = request.files.get("foto")
        if not f or not f.filename:
            flash("Kein Foto gewählt.", "err")
        else:
            fname = _save_upload(f)
            db.execute(
                """INSERT INTO photos(project_id,phase_id,checklist_id,dateiname,
                   originalname,beschreibung,raum,aufgenommen_am)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (pid, row["phase_id"], cid, fname, f.filename,
                 request.form.get("beschreibung", ""), request.form.get("raum", ""),
                 datetime.now().strftime("%Y-%m-%d %H:%M")),
            )
            db.commit()
            flash("Foto zum Schritt gespeichert.", "ok")
    except Exception:
        traceback.print_exc()
        flash("Upload-Fehler (komplette Kette):\n" + traceback.format_exc(), "err")
    return redirect(url_for("projekt_detail", pid=pid) + f"#c{cid}")


@app.route("/projekt/<int:pid>/fotos", methods=["GET", "POST"])
@login_required
def fotos(pid):
    db = get_db()
    p = db.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    if not p:
        abort(404)
    if request.method == "POST":
        try:
            f = request.files.get("foto")
            if not f or not f.filename:
                flash("Keine Datei gewählt.", "err")
            else:
                fname = _save_upload(f)
                db.execute(
                    """INSERT INTO photos(project_id,phase_id,checklist_id,dateiname,
                       originalname,beschreibung,raum,aufgenommen_am)
                       VALUES(?,?,?,?,?,?,?,?)""",
                    (pid, request.form.get("phase_id") or None,
                     request.form.get("checklist_id") or None, fname, f.filename,
                     request.form.get("beschreibung", ""), request.form.get("raum", ""),
                     datetime.now().strftime("%Y-%m-%d %H:%M")),
                )
                db.commit()
                flash("Foto hochgeladen.", "ok")
        except Exception:
            traceback.print_exc()
            flash("Upload-Fehler (komplette Kette):\n" + traceback.format_exc(), "err")
        return redirect(url_for("fotos", pid=pid))
    q = request.args.get("q", "").strip()
    phase_filter = request.args.get("phase", "")
    check_filter = request.args.get("check", "")
    sql = """SELECT ph.*, p.titel AS phasentitel, c.titel AS checktitel
             FROM photos ph LEFT JOIN phases p ON p.id=ph.phase_id
             LEFT JOIN checklist c ON c.id=ph.checklist_id
             WHERE ph.project_id=?"""
    args = [pid]
    if phase_filter:
        sql += " AND ph.phase_id=?"; args.append(phase_filter)
    if check_filter:
        sql += " AND ph.checklist_id=?"; args.append(check_filter)
    if q:
        sql += " AND (ph.beschreibung LIKE ? OR ph.raum LIKE ? OR ph.originalname LIKE ?)"
        args += [f"%{q}%"] * 3
    sql += " ORDER BY ph.id DESC"
    rows = db.execute(sql, args).fetchall()
    checktitel = None
    if check_filter:
        r = db.execute("SELECT titel FROM checklist WHERE id=?", (check_filter,)).fetchone()
        checktitel = r["titel"] if r else check_filter
    phases = db.execute("SELECT * FROM phases ORDER BY sort").fetchall()
    checks = db.execute("SELECT * FROM checklist ORDER BY phase_id, sort").fetchall()
    return render_template("fotos.html", p=p, rows=rows, phases=phases,
                           checks=checks, q=q, phase_filter=phase_filter,
                           check_filter=check_filter, checktitel=checktitel)


@app.route("/projekt/<int:pid>/doku")
@login_required
def doku(pid):
    """Doku-Übersicht: gesamte Baudokumentation Schritt für Schritt —
    jede Phase mit Status, Notizen und Fotos, danach Leitungen + Anleitungen.
    Druckbar (Drucken -> PDF)."""
    db = get_db()
    p = db.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    if not p:
        abort(404)
    ensure_project_checks(db, pid)
    db.commit()
    phases = db.execute("SELECT * FROM phases ORDER BY sort").fetchall()
    sections = []
    n_fotos = db.execute("SELECT COUNT(*) FROM photos WHERE project_id=?", (pid,)).fetchone()[0]
    for ph in phases:
        items = db.execute(
            """SELECT c.id, c.titel, c.detail, c.pflicht_foto, pc.erledigt,
                      pc.erledigt_am, pc.notiz
               FROM checklist c LEFT JOIN project_checks pc
                 ON pc.checklist_id=c.id AND pc.project_id=?
               WHERE c.phase_id=? ORDER BY c.sort""",
            (pid, ph["id"])).fetchall()
        ids = [i["id"] for i in items]
        pmap = {}
        if ids:
            qmarks = ",".join("?" * len(ids))
            for r in db.execute(
                    f"SELECT * FROM photos WHERE project_id=? AND checklist_id IN ({qmarks})"
                    f" ORDER BY aufgenommen_am, id", (pid, *ids)).fetchall():
                pmap.setdefault(r["checklist_id"], []).append(r)
            rest = db.execute(
                f"""SELECT * FROM photos WHERE project_id=? AND phase_id=?
                    AND (checklist_id IS NULL OR checklist_id NOT IN ({qmarks}))
                    ORDER BY aufgenommen_am, id""",
                (pid, ph["id"], *ids)).fetchall()
        else:
            rest = []
        done = sum(1 for i in items if i["erledigt"])
        risiken, foto = parse_phase_inhalt(ph["fallstricke"])
        sections.append({"ph": ph, "items": items, "done": done, "total": len(items),
                         "pmap": pmap, "rest": rest, "risiken": risiken, "foto": foto})
    done, total, pct = project_progress(db, pid)
    leit = db.execute("SELECT * FROM leitungen WHERE project_id=? ORDER BY kategorie, id", (pid,)).fetchall()
    anl = db.execute("SELECT * FROM anleitungen WHERE project_id=? ORDER BY kategorie, id", (pid,)).fetchall()
    return render_template("doku.html", p=p, sections=sections, done=done, total=total,
                           pct=pct, n_fotos=n_fotos, leit=leit, anl=anl,
                           now=datetime.now().strftime("%d.%m.%Y %H:%M"))


@app.route("/uploads/<path:fname>")
@login_required
def uploads(fname):
    return send_from_directory(UPLOAD_DIR, fname)


@app.route("/projekt/<int:pid>/foto/<int:fid>/loeschen", methods=["POST"])
@login_required
def foto_loeschen(pid, fid):
    try:
        db = get_db()
        r = db.execute("SELECT dateiname FROM photos WHERE id=? AND project_id=?", (fid, pid)).fetchone()
        if r:
            try:
                os.remove(os.path.join(UPLOAD_DIR, r["dateiname"]))
            except OSError:
                pass
            db.execute("DELETE FROM photos WHERE id=?", (fid,))
            db.commit()
            flash("Foto gelöscht.", "ok")
    except Exception:
        traceback.print_exc()
        flash("Fehler:\n" + traceback.format_exc(), "err")
    return redirect(url_for("fotos", pid=pid))


@app.route("/projekt/<int:pid>/leitungen", methods=["GET", "POST"])
@login_required
def leitungen(pid):
    db = get_db()
    p = db.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    if not p:
        abort(404)
    if request.method == "POST":
        try:
            f = request.form
            db.execute(
                """INSERT INTO leitungen(project_id,kategorie,titel,raum_wand,hoehe_verlauf,
                   material,beschreibung,erstellt_am) VALUES(?,?,?,?,?,?,?,?)""",
                (pid, f.get("kategorie", ""), f.get("titel", ""), f.get("raum_wand", ""),
                 f.get("hoehe_verlauf", ""), f.get("material", ""), f.get("beschreibung", ""),
                 datetime.now().strftime("%Y-%m-%d %H:%M")),
            )
            db.commit()
            flash("Leitung eingetragen.", "ok")
        except Exception:
            traceback.print_exc()
            flash("Fehler:\n" + traceback.format_exc(), "err")
        return redirect(url_for("leitungen", pid=pid))
    q = request.args.get("q", "").strip()
    if q:
        rows = db.execute(
            """SELECT * FROM leitungen WHERE project_id=? AND
               (titel LIKE ? OR raum_wand LIKE ? OR kategorie LIKE ? OR beschreibung LIKE ?)
               ORDER BY id DESC""", (pid, f"%{q}%", f"%{q}%", f"%{q}%", f"%{q}%")).fetchall()
    else:
        rows = db.execute("SELECT * FROM leitungen WHERE project_id=? ORDER BY id DESC", (pid,)).fetchall()
    return render_template("leitungen.html", p=p, rows=rows, q=q)


@app.route("/projekt/<int:pid>/leitung/<int:lid>/loeschen", methods=["POST"])
@login_required
def leitung_loeschen(pid, lid):
    try:
        db = get_db()
        db.execute("DELETE FROM leitungen WHERE id=? AND project_id=?", (lid, pid))
        db.commit()
        flash("Eintrag gelöscht.", "ok")
    except Exception:
        traceback.print_exc()
        flash("Fehler:\n" + traceback.format_exc(), "err")
    return redirect(url_for("leitungen", pid=pid))


@app.route("/projekt/<int:pid>/anleitungen", methods=["GET", "POST"])
@login_required
def anleitungen(pid):
    db = get_db()
    p = db.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    if not p:
        abort(404)
    if request.method == "POST":
        try:
            f = request.form
            db.execute(
                "INSERT INTO anleitungen(project_id,titel,kategorie,inhalt,erstellt_am) VALUES(?,?,?,?,?)",
                (pid, f.get("titel", ""), f.get("kategorie", ""),
                 f.get("inhalt", ""), datetime.now().strftime("%Y-%m-%d %H:%M")),
            )
            db.commit()
            flash("Anleitung gespeichert (Wie-was-funktioniert).", "ok")
        except Exception:
            traceback.print_exc()
            flash("Fehler:\n" + traceback.format_exc(), "err")
        return redirect(url_for("anleitungen", pid=pid))
    rows = db.execute("SELECT * FROM anleitungen WHERE project_id=? ORDER BY id DESC", (pid,)).fetchall()
    return render_template("anleitungen.html", p=p, rows=rows)


@app.route("/projekt/<int:pid>/anleitung/<int:aid>/loeschen", methods=["POST"])
@login_required
def anleitung_loeschen(pid, aid):
    try:
        db = get_db()
        db.execute("DELETE FROM anleitungen WHERE id=? AND project_id=?", (aid, pid))
        db.commit()
        flash("Anleitung gelöscht.", "ok")
    except Exception:
        traceback.print_exc()
        flash("Fehler:\n" + traceback.format_exc(), "err")
    return redirect(url_for("anleitungen", pid=pid))


@app.route("/wissen")
@login_required
def wissen():
    db = get_db()
    phases = db.execute("SELECT * FROM phases ORDER BY sort").fetchall()
    out = []
    for ph in phases:
        risiken, foto = parse_phase_inhalt(ph["fallstricke"])
        n = db.execute("SELECT COUNT(*) FROM checklist WHERE phase_id=?", (ph["id"],)).fetchone()[0]
        out.append({"ph": ph, "risiken": risiken, "foto": foto, "n": n})
    return render_template("wissen.html", phases=out)


@app.route("/einstellungen", methods=["GET", "POST"])
@login_required
def einstellungen():
    msg = ""
    try:
        db = get_db()
        if request.method == "POST":
            action = request.form.get("action", "passwort")
            if action == "passwort":
                alt = request.form.get("alt", "")
                neu = request.form.get("neu", "")
                neu2 = request.form.get("neu2", "")
                u = current_user()
                if hash_pw(alt, u["salt"]) != u["password_hash"]:
                    msg = "Altes Passwort falsch."
                elif len(neu) < 4:
                    msg = "Neues Passwort zu kurz (min. 4 Zeichen)."
                elif neu != neu2:
                    msg = "Neue Passwörter stimmen nicht überein."
                else:
                    salt = secrets.token_hex(16)
                    db.execute("UPDATE users SET password_hash=?, salt=? WHERE id=?",
                               (hash_pw(neu, salt), salt, u["id"]))
                    db.commit()
                    msg = "Passwort geändert."
            elif action == "reset_demo":
                msg = "Keine Demo-Daten vorhanden — nichts zurückgesetzt."
    except Exception:
        traceback.print_exc()
        msg = "Fehler (komplette Kette):\n" + traceback.format_exc()
    try:
        db_size = os.path.getsize(DB_PATH) if os.path.exists(DB_PATH) else 0
    except OSError:
        db_size = 0
    up_size, up_n = dir_size(UPLOAD_DIR)
    nchecks = db.execute("SELECT COUNT(*) FROM checklist").fetchone()[0] or 0
    ndone = db.execute("SELECT COUNT(*) FROM project_checks WHERE erledigt=1").fetchone()[0] or 0
    storage = {
        "db_h": fmt_size(db_size),
        "up_h": fmt_size(up_size), "up_n": up_n,
        "nprojects": db.execute("SELECT COUNT(*) FROM projects").fetchone()[0] or 0,
        "nphotos": db.execute("SELECT COUNT(*) FROM photos").fetchone()[0] or 0,
        "nleit": db.execute("SELECT COUNT(*) FROM leitungen").fetchone()[0] or 0,
        "nanl": db.execute("SELECT COUNT(*) FROM anleitungen").fetchone()[0] or 0,
        "nchecks": nchecks, "ndone": ndone,
    }
    return render_template("einstellungen.html", msg=msg, user=current_user(),
                           dbpath=DB_PATH, port=PORT, storage=storage)


@app.route("/einstellungen/backup")
@login_required
def backup():
    try:
        # SQLite-Online-Backup via VACUUM INTO (SQLite >= 3.27)
        tmp = os.path.join(DATA_DIR, "backup_tmp.db")
        db = get_db()
        db.execute(f"VACUUM INTO '{tmp}'")
        return send_file(tmp, as_attachment=True, download_name="baubegleiter-backup.db")
    except Exception:
        traceback.print_exc()
        flash("Backup-Fehler:\n" + traceback.format_exc(), "err")
        return redirect(url_for("einstellungen"))


@app.route("/health")
def health():
    return {"status": "ok", "app": APP_NAME}, 200


@app.route("/sw.js")
def sw():
    """Service Worker an der Scope-Wurzel (sonst gilt Scope /static/)."""
    resp = send_from_directory(os.path.join(BASE_DIR, "static"), "sw.js")
    resp.headers["Service-Worker-Allowed"] = "/"
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.route("/offline")
def offline():
    return render_template("offline.html")


@app.errorhandler(500)
def err500(e):
    tb = traceback.format_exc()
    print(tb)
    return f"<h1>Interner Fehler</h1><pre>{tb}</pre>", 500


if __name__ == "__main__":
    init_db()
    print(f"[{APP_NAME}] DB: {DB_PATH} | Uploads: {UPLOAD_DIR} | Port: {PORT}")
    app.run(host="0.0.0.0", port=PORT, debug=False)
