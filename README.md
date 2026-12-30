<p align="center"><img alt="Thriftherm" width="128" src="https://raw.githubusercontent.com/alpha-uniform/thriftherm/main/custom_components/thriftherm/brand/icon@2x.png"></p>

# Thriftherm für Home Assistant

[English](README.en.md) | **Deutsch**

[![HACS Default](https://img.shields.io/badge/HACS%20%2F%20Marketplace-Default-41BDF5)](https://hacs.xyz)
[![Release](https://img.shields.io/github/v/release/alpha-uniform/thriftherm?label=Version)](https://github.com/alpha-uniform/thriftherm/releases/latest)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2026.9%2B-41BDF5?logo=homeassistant&logoColor=white)](https://www.home-assistant.io)
[![Downloads](https://img.shields.io/github/downloads/alpha-uniform/thriftherm/total?label=Downloads)](https://github.com/alpha-uniform/thriftherm/releases)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-support-FFDD00?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/alphauniform)

**Bedarfsgerecht heizen mit Home Assistant.** Thriftherm heizt jeden Raum nach seinem Zeitplan und gibt deiner Gastherme eine Regelung, die ihr bisher fehlte. Mit Fernwärme geht es auch, und eine Wärmepumpe kann dazukommen: eine Klimaanlage im Heizbetrieb wie die **Midea PortaSplit**, die Thriftherm steuert und deren COP es misst.

<p align="center"><img alt="Die Thriftherm-Karte und die Raumkarte, mit Beispieldaten" width="720" src="https://raw.githubusercontent.com/alpha-uniform/thriftherm/main/images/cards_de.png"></p>

## Warum es Thriftherm gibt

Bei mir hing ein Raumregler am eBUS, der nur in seinem eigenen Raum maß. Ein einziger Raum entschied also für die ganze Wohnung: War er warm, blieben andere Räume kalt. Brauchte er Wärme, heizte die Therme überall mit, auch dort, wo gerade niemand war. Warm waren immer nur einzelne Räume. Ich wollte, dass jeder Raum zu seiner Zeit warm ist und die Therme nur so viel liefert, wie die Räume gerade brauchen. Daraus ist Thriftherm entstanden.

## Was Thriftherm bei dir tut

**Eigene Gastherme über ebusd: der Kern.** Thriftherm wird zum Regler deiner Therme und spricht über [ebusd](https://ebusd.eu) mit ihr. Es hält den Vorlauf so niedrig wie möglich, sperrt den Heizbetrieb, wenn kein Raum Wärme braucht, und lernt für jeden Raum, wie viel Vorlauf er braucht.

**Dazu eine Wärmepumpe.** Thriftherm misst ihren COP und lässt sie heizen, wenn ihre Wärme gerade günstiger ist als die der Therme. Ohne eigene Fühler am Gerät rechnet es bei der Midea PortaSplit mit Werten, die an einer PortaSplit gemessen wurden. Ein Bad, das sie beheizt, trocknet sie nach dem Duschen.

**Fernwärme, Zentralheizung oder keine eigene Therme.** Thriftherm heizt die Räume über ihre Heizkörperventile nach Zeitplan, direkt oder über [Better Thermostat](https://github.com/KartoffelToby/better_thermostat), mit Vorheizen und Abwesenheit; an die Wärmeversorgung geht nie etwas. Richtig lohnt sich das mit einer Wärmepumpe: Dann vergleicht Thriftherm den Strom mit dem Grenzpreis der Fernwärme. Ohne Therme kann die Wärmepumpe auch allein heizen.

Für den Anfang reicht ein Temperaturfühler oder ein smartes Ventil je Raum. Smarte Ventile steuert Thriftherm direkt (Vorschau, erprobt mit Sonoff TRVZB/TRVZBT und IKEA LILJEBAGGE) oder über Better Thermostat; beides lässt sich später Raum für Raum ergänzen. Was genau mit welcher Ausstattung geht, zeigt die [Übersicht in der Einrichtungsanleitung](de/EINRICHTUNG.md#was-mit-deiner-ausstattung-geht).

**Alles bleibt bei dir.** Thriftherm läuft vollständig lokal in Home Assistant und sendet keine Daten nach außen: keine Cloud, kein Konto, keine Nutzungsstatistik. Auch die Dashboard-Karte lädt nichts aus dem Internet.

## Was sich an der Therme ändert

Viele Thermen laufen ohne echten Regler. Dann hält die Therme ihren Heizkreis den ganzen Winter auf der Temperatur ihres Drehknopfs, auch wenn alle Thermostatventile zu sind. Sie zündet für ein paar Sekunden mit Mindestlast, schießt über das Ziel hinaus und taktet. Oft hängt ein zentraler Raumregler am eBUS: Er misst einen einzigen Raum, entscheidet damit für die ganze Wohnung und ist nicht mit dem Internet verbunden. Thriftherm übernimmt die Rolle des Reglers:

- **Vorlauf so niedrig wie möglich:** aus Heizkurve, Wärmebedarf der Räume und der Spreizung zwischen Vorlauf und Rücklauf. Der Raum, der am meisten braucht, bestimmt den Vorlauf.
- **Heizbetrieb gesperrt, wenn kein Raum Wärme braucht.** Warmwasser folgt weiter dem Drehknopf, auf Wunsch auch einem Zeitplan mit Legionellenschutz.
- **Aufheiztempo nach Wunsch** in Grad pro Stunde. Mehr Tempo kostet mehr Gas.
- **Warmwasser erkannt:** Nach dem Duschen pausiert das Lernen eine Stunde, damit Duschwasser die Heizkurve nicht verstellt.
- **Heizung aus über eBUS** (Modus *Aus (nur Frostschutz)*): Die Heizung ist aus, Warmwasser läuft weiter, und der Drehknopf kann aufgedreht bleiben.
- **Sicherer Rückfall:** Fällt Home Assistant aus, regelt die Therme nach 9 bis 16 Minuten wieder nach ihrem Drehknopf. Der Knopf bleibt immer die Obergrenze.

Jede Entscheidung hat einen Grund, den du in Home Assistant nachlesen kannst. Fehlen Daten der Therme, sendet Thriftherm nichts, und die Therme läuft über ihren Drehknopf.

## Wie lange Thriftherm lernt

Vom ersten Tag an heizt Thriftherm mit Startwerten: deiner Heizkurve, einer typischen Aufheizrate und einer COP-Kurve nach Datenblatt. Was es dazulernt, kommt nur aus echten Heizläufen und mit *Aktiv*:

- **Heizkurve je Raum:** erste Korrekturen am ersten Heiztag, stabil nach etwa 1 bis 2 Wochen Heizsaison. Die Steigung für kalte Tage lernt es erst bei Frost.
- **Aufheizraten:** nach 2 bis 4 Tagen mit Absenkung ein eigener Wert, nach 1 bis 2 Wochen ein sicherer.
- **COP-Kennfeld der Wärmepumpe:** die häufigen Außentemperaturen nach 2 bis 4 Wochen, Frost erst bei Frost.

Die Zeiten sind aus den Regeln abgeschätzt und hängen vom Wetter ab ([Einzelheiten](de/ANLEITUNG.md#wie-lange-das-lernen-dauert)).

## Schnellstart

An Therme und Thermostate werden keine Befehle gesendet, bis du selbst auf *Aktiv* stellst.

1. **ebusd:** den eBUS-Adapter an die eBUS-Klemme der Therme (ein vorhandener Raumregler dort wird abgeklemmt), dann die ebusd-App mit MQTT einrichten, mit `--accesslevel=*` und der Ergänzung von `filter-name` ([Schritt 2](de/EINRICHTUNG.md#2-ebusd-einrichten)); ohne eigene Therme überspringen.
2. **Installieren:** in HACS (seit Home Assistant 2026.11 *Marketplace*) nach **Thriftherm** suchen, herunterladen und Home Assistant neu starten. Schneller geht es mit diesem Knopf, er öffnet Thriftherm direkt in HACS:

   [![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=alpha-uniform&repository=thriftherm&category=integration)
3. **Integration hinzufügen:** *Einstellungen → Geräte & Dienste → Integration hinzufügen → Thriftherm*. Findet Thriftherm ebusd-Entitäten, ist der Thermen-Schritt schon ausgefüllt – prüfen und weiter.
4. **Einige Tage *Nur beobachten*** (Thriftherm rechnet und zeigt, was es tun würde, steuert aber nichts)**:** *Therme-Steuerbefehl*, *Thermostat-Plan* und *Entscheidungsgrund* mit dem vergleichen, was du selbst getan hättest.
5. **Auf *Aktiv* schalten:** die aktive Steuerung in den Optionen freigeben; *Thermensteuerung* und *Raumsteuerung* stehen danach von selbst auf *Aktiv*.
6. **Karte aufs Dashboard:** *Karte hinzufügen → Thriftherm*. Sie kommt mit der Integration und findet deine Räume selbst ([Schritt 9](de/EINRICHTUNG.md#9-dashboard)).

## Dokumentation

- [Einrichtung](de/EINRICHTUNG.md): Schritt für Schritt von null bis *Aktiv*
- [Anleitung](de/ANLEITUNG.md): der Alltag mit Modi, Temperaturen, Thermostaten, Lernen samt Lerndauer, Diensten, Reparaturmeldungen und einer Liste der Fachbegriffe
- [Funktionsweise](de/FUNKTIONSWEISE.md): wie Thriftherm entscheidet, mit Schwellen, Lernschritten und Regeln
- [Fehlersuche](de/FEHLERSUCHE.md): wenn etwas nicht klappt, geordnet nach dem, was du siehst
- [Weniger ebusd-Werte abfragen](de/EBUSD.md): optional, für frischere Werte von Vorlauf und Rücklauf
- [Änderungen](de/AENDERUNGEN.md): was jede Version bringt

**Sprachen:** Thriftherm spricht Deutsch oder Englisch, je nach Sprache von Home Assistant. Mehr dazu in der [Anleitung](de/ANLEITUNG.md).

## An echter Hardware geprüft

Getestet an einer Vaillant atmoTEC plus VCW 194/4-5 (Heizwert-Kombitherme, ebusd-Circuit `bai`, Definition `bai.308523`) mit einem eBUS-Adapter C6:

| Befund | Ergebnis |
|--------|----------|
| `SetMode` von ebusd (Adresse 31) angenommen | ja, der externe Sollwert d.09 folgt dem Wert |
| Wirksamer Vorlauf-Sollwert | `min(Drehknopf, eBUS-Sollwert)` – der Knopf ist die Obergrenze |
| Heizsperre `disablehc=1` | Raumheizung gesperrt, **Warmwasser unberührt** |
| Warmwasser-Sollwert als `-` (kein Wert) gesendet | angenommen; der Heizungs-Sollwert gilt weiter, und Warmwasser folgt weiter dem Drehknopf |
| Rückfall ohne neues `SetMode` | nach 9–16 min wieder der Drehknopf |
| Drehknopf am linken Anschlag | Sommerbetrieb (d.23 aus), sperrt die Heizung unabhängig von eBUS |
| Ohne Regler, Ventile zu | Brennerläufe von 30 s, 14 Grad Überschwingen, dann Taktsperre – genau die Verschwendung, die diese Integration beseitigt |
| Pumpenmodus „Nachlauf“ (d.18 = 0, Werkseinstellung) | Pumpe läuft nur mit dem Brenner; das Wasser kreist über den Bypass, und **der letzte Heizkörper bleibt kalt** |
| Pumpenmodus „durchlaufend“ (d.18 = 1) | Pumpe läuft, solange der Heizbetrieb freigegeben ist, und **steht bei `disablehc=1`**; etwa 33 W; der kalte Heizkörper war innerhalb einer Stunde warm |
| Mindest-Vorlauf an dieser Heizwerttherme | mit 30 °C blieb der letzte Heizkörper kalt, 45 °C funktioniert |
| ebusd `Status01` „Pumpenstatus“ | folgt dem Heizbedarf, nicht der Pumpe; die Pumpe selbst ist `WP`, der Display-Code `Statenumber` |

## Verwendete Hardware

Damit läuft Thriftherm. Andere Geräte gehen genauso, solange sie in Home Assistant auftauchen.

| Aufgabe | Gerät |
|---|---|
| Therme | Vaillant atmoTEC plus VCW 194/4-5 (Heizwertgerät) |
| eBUS-Adapter | [eBUS Adapter Shield C6](https://adapter.ebusd.eu/v5-c6/index.en.html), Stick-Ausführung, von ebusd.eu – erhältlich im [Elecrow-Shop](https://www.elecrow.com/store/ebusd) |
| Gaszähler auslesen | [WiFi ACM-ESP](https://www.seegel-systeme.de/produkt/wlan-acm-esp-kommunikationsmodul-fuer-elster-gaszaehler/) von Seegel Systeme, für Elster/Honeywell BK-G4A(T) |
| Heizkörperthermostate | [SONOFF TRV Gen2 (TRV-ZBT)](https://sonoff.tech/en-us/products/sonoff-trv-gen2-zigbee-thermostatic-radiator-valve-trv-zbt), Zigbee2MQTT, direkt gesteuert (bis 0.7 mit Better Thermostat); IKEA LILJEBAGGE, Matter über Thread, direkt gesteuert seit 2026-11-30 |

## Unterstützte Thermen

| Therme | ebusd-Circuit / Definition | Status | Daten von |
|--------|----------------------------|--------|-----------|
| Vaillant atmoTEC plus VCW 194/4-5 | `bai` / `bai.308523` | geprüft, Schreibtest bestanden | Entwickler |
| Vaillant atmoTEC pro VUW PL 240/3-3M | `bai` / `bai.308523` | vom Besitzer geprüft, Schreibtest bestanden, Rückfall zum Drehknopf nach rund 15 min | [jwarzecha](https://github.com/jwarzecha) ([#4](https://github.com/alpha-uniform/thriftherm/issues/4)) |
| Vaillant ecoTEC plus VCW AT 196/5-5 R2 | `bai` / `bai.<article-no>` | aktive Steuerung seit November 2026 (eBUS Adapter Shield C6), `SetMode` kommt an | Nutzer im simon42-Forum |
| Protherm Panther Condens 15 KKO-CS/1 | `bai` / Produkt <article-no> | `SetMode` vom Besitzer geprüft, `FlowTempDesired` folgt sofort; Rückfall auf das Bedienfeld nach 14–36 min; nur ohne Thermolink am Bus | [honzalilak](https://github.com/honzalilak) ([ebusd #1827](https://github.com/john30/ebusd/discussions/1827)) |
| Vaillant VCW DE 244/4-5-HL R1 (2011, Teillast auf 10 kW) | noch offen | im Betrieb geprüft mit eBUS Adapter Shield C5: Heizsperre und Freigabe werden angenommen (Brenner startet eine Minute nach der Freigabe) | [elektroduell](https://github.com/elektroduell) ([#7](https://github.com/alpha-uniform/thriftherm/issues/7)) |

Status: *geprüft* heißt, der Besitzer hat Lesen und einen Schreibtest (`SetMode`) gemeldet; *noch offen* heißt, dazu fehlt noch eine Angabe. Eine Therme, die hier nicht steht, ist nicht ausgeschlossen, aber unbekannt: Thriftherm startet in *Nur beobachten*, so lässt sie sich gefahrlos prüfen.

Jede Therme kommt als Profil dazu: welche ebusd-Nachrichten ihre Werte liefern und welche Nachricht den Sollwert annimmt. Ich kann nicht jede Therme selbst testen. Jede weitere Therme kommt über Daten dazu, die ihre Besitzer teilen – **deine Therme kann die nächste sein**: Öffne ein [Issue mit Thermendaten](https://github.com/alpha-uniform/thriftherm/issues/new?template=boiler_data.yml) und nenne Modell, ebusd-Definition und was dir aufgefallen ist. Wer Daten beisteuert, wird auf Wunsch in der Tabelle oben genannt; ohne Angabe bleibt der Eintrag anonym.

## Voraussetzungen

- Home Assistant 2026.9 oder neuer
- Mit eigener Therme: eBUS-Adapter und die ebusd-App mit MQTT
- Je Raum ein Temperaturfühler, ein smartes Ventil oder ein Thermostat (etwas muss den Raum messen); Better Thermostat ist nicht mehr nötig
- Optional: eine Wärmepumpe mit ein paar Sensoren

Die vollständige Liste steht in der [Einrichtungsanleitung, Schritt 1](de/EINRICHTUNG.md#1-was-du-brauchst).

## Status und Verantwortung

**Das Schreiben an eine Gastherme geschieht auf deine Verantwortung.** Über ebusd sendet Thriftherm von sich aus nur die Nachricht `SetMode`. Einen einzigen Installateur-Wert kann es ändern, den Pumpenmodus (d.18), und nur, wenn du ihn selbst auswählst; danach liest es ihn zur Kontrolle zurück. Bei einer Therme über Entitäten (Vorschau) schreibt es nur die zwei Entitäten, die du auswählst.

**Was erprobt ist.** Alle Steuerungen starten in *Nur beobachten*: Sie berechnen und zeigen an, was sie tun würden, und schreiben von sich aus nichts, bis du die aktive Steuerung freigibst. Sperren, Vorlaufregelung und die Sicherheits-Fallbacks sind an der Therme des Entwicklers geprüft. Die gelernten Korrekturen kennen bisher Außentemperaturen bis hinunter zu 2 °C, noch keinen Frost. Die Wärmepumpen-Erweiterung steuert beim Entwickler eine Midea PortaSplit, auch mit Vereisung und Abtauen; andere Geräte sind noch nicht erprobt.

**Was Thriftherm nicht tut.**
- Es ersetzt keine Schutzfunktion der Therme: Frostschutz, Überhitzungsschutz und Brennersperrzeit bleiben Sache des Geräts.
- Es ersetzt keinen Warmwasserregler: Die Temperatur stellt weiter die Therme. Auf Wunsch lädt sie den Speicher nur nach Zeitplan, im Alltag weniger heiß und einmal pro Woche hoch gegen Legionellen (über ebusd, an einem Speicher noch nicht erprobt); die Zirkulationspumpe schaltet Thriftherm nicht.
- Es schickt nichts ins Internet: keine Cloud, keine Telemetrie, kein Nachladen. Alles läuft in deinem Home Assistant.
- Thermen ohne eBUS gehen bisher nur als Vorschau über Entitäten; Mischerkreise und mehrere Heizkreise kennt Thriftherm nicht.

## Problem melden

Öffne ein [Issue](https://github.com/alpha-uniform/thriftherm/issues) und hänge die Diagnose an: Einstellungen → Geräte & Dienste → Thriftherm → ⋮ → *Diagnose herunterladen* (vorher durchsehen, sie enthält Konfiguration, Zustand und Lernwerte). Was bei häufigen Fehlern hilft, steht in der [Fehlersuche](de/FEHLERSUCHE.md). Eine Sicherheitslücke bitte nicht öffentlich melden, sondern wie in [SECURITY.md](.github/SECURITY.md) beschrieben.

## Entwicklung

```bash
python3 -m venv .venv
./.venv/bin/pip install pytest pytest-asyncio pytest-homeassistant-custom-component pytest-xdist
./.venv/bin/pytest -q -n auto
```

Die Engines unter `custom_components/thriftherm/engines/` sind reines Python ohne Home-Assistant-Importe und durch Unit-Tests abgedeckt (über 95 % Zeilen- und Zweigabdeckung).

## ☕ Unterstützen

Thriftherm entsteht in meiner Freizeit. Wenn es dir Energie oder Geld spart, kannst du mir [einen Kaffee spendieren](https://buymeacoffee.com/alphauniform) – so bekomme ich ein Stück der Zeit zurück, die in neue Funktionen und neue Thermen fließt.

<a href="https://buymeacoffee.com/alphauniform"><img src="https://cdn.buymeacoffee.com/buttons/v2/default-green.png" alt="Buy me a coffee" width="240"></a>

Die **Heating Heroes** stehen hier:

- **David** – der erste Kaffee, und zwei Ideen, die jetzt drin sind: das Gas getrennt nach Heizung und Warmwasser zu zählen, auch ohne Gaszähler, und die Abfrageliste von ebusd zu kürzen, damit die wichtigen Werte öfter kommen. Danke!
- **[jwarzecha](https://github.com/jwarzecha)** – ein Kaffee, die Idee, dass die Therme nur kommt, wenn auch das Thermostat heizen will ([#3](https://github.com/alpha-uniform/thriftherm/issues/3)), und die Daten einer Vaillant atmoTEC pro ([#4](https://github.com/alpha-uniform/thriftherm/issues/4)). Danke!
- **[elektroduell](https://github.com/elektroduell)** – Kaffees, die Daten seiner Vaillant VCW mit eBUS Adapter Shield C5 und die Shelly-Fühler, die nur bei einer Änderung melden: Daraus wurden der Schalter *Raumfühler melden nur bei Änderung* ([#7](https://github.com/alpha-uniform/thriftherm/issues/7)) und ein Heizkurven-Lernen, das solche Fühler nicht mehr falsch liest. Danke!

## Lizenz

MIT
