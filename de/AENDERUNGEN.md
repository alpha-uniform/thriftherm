# Änderungen

[English](../en/CHANGELOG.md) | **Deutsch**

Seit 0.7.0 ist die Konfiguration bei Version 4, von 0.5.0 bis 0.6.8 war sie bei Version 3.

## Unveröffentlicht

- Neu: *Wenn das Klimagerät allein nicht reicht* hat die Wahl *Klimagerät gibt erst mehr, Therme hilft später*, für Geräte, die sich selbst abschalten, obwohl der Raum noch kalt ist: Der Sollwert folgt dem Raum, und die Therme hilft nur einem Raum, der nach einer halben Stunde noch zurückliegt. Standardmäßig aus.
- Neu: Je Innengerät lässt sich wählen, wie kräftig es dabei für seinen Raum nachschiebt: sanft, normal, mittel, kräftig oder sehr kräftig. Die Regel ist für alle gleich.

## 0.10.1 – 2026-12-30

- Neu: *Therme Pumpenmodus (d.18)* zeigt den Wert der Vaillant-Therme und stellt ihn um, wenn du es auswählst; steht er auf Nachlauf, kommt bei aktiver Steuerung ein Hinweis.
- Neu: *Warmwasser-Zeitplan* für Thermen über ebusd; außerhalb seiner Blöcke wird der Speicher nicht geladen, Zapfen geht immer.
- Neu: *Speichertemperatur im Alltag* und *Legionellenschutz* an einem wählbaren Tag, mit Reparaturmeldung, wenn der Speicher dabei nicht 60 °C erreicht (an einer Therme mit Speicher noch nicht erprobt).
- Behoben: Der Mehrverbrauch beim Ruhen wird erst nach einem Verdichterlauf gelernt; vorher fiel der gelernte Wert zu klein aus, und das Gerät wäre zu spät ausgeschaltet worden. Bisher Gelerntes dazu beginnt neu (#17).
- Geändert: Misst ein Raum ersatzweise mit dem Fühler am Thermostat, zeigt die Karte das als Hinweis statt als Alarm.
- Doku: Pumpenmodus d.18 kennt bei neueren Vaillant-Thermen auch 3 = Eco, und manche beantworten `HcPumpMode` nicht.

## 0.10.0 – 2026-12-22

- Neu: mehrere Klimageräte, auch mehrere Innengeräte an einem Außengerät (Multisplit), alle gleichberechtigt in einer Liste unter *Konfigurieren → Klimageräte*; jeder Raum wählt sein Innengerät, ob Therme oder Klimagerät heizt, entscheidet Thriftherm je Außengerät (#12).
- Neu: Jedes Außengerät kann seinen eigenen Stromzähler haben (#12).
- Neu: Ein Klimagerät, das nicht heizen kann, wird nie zum Heizen geplant; seine Räume werden geheizt wie ohne das Gerät.
- Neu: Der COP wird an jedem Außengerät mit nur einem Innengerät gemessen, mit seinen Sensoren und der Leistung vom Zähler oder vom Gerät selbst; ein Multisplit wird geschätzt (#12).
- Neu: Jedes weitere Klimagerät hat wie das erste auch *Betriebsstatus*, *Abtauen oder Vereisung vermutet* und *Für Heizen verfügbar*.
- Neu: *COP-Korrektur* in Prozent, um die COP-Kurve ohne Zähler an das eigene Gerät anzupassen; Standard 0 (#12).
- Neu (Vorschau, ab Werk aus): ausschalten statt ruhen, wenn die Pause lang wird; der Mehrverbrauch beim Ruhen ist eintragbar oder wird mit den Startkosten vom Zähler des Außengeräts gelernt (#17).
- Behoben: Ohne Fühler und Luftmengenkennlinie am Klimagerät begannen Lernläufe, die nichts messen konnten.
- Behoben: Ein Ventil, das die vorherige Integration ganz geschlossen hinterlassen hatte (Öffnungsgrad 0, Schließgrad 100), öffnete Thriftherm nie; jetzt stellt es den Öffnungsgrad einmal auf 100 % (#18).

## 0.9.7 – 2026-12-19

- Neu: Häkchen *Wirkungsgrad folgt der Rücklauftemperatur* für Brennwertthermen; der Vergleich mit der Wärmepumpe rechnet dann mit einem höheren Wirkungsgrad bei kühlem und einem niedrigeren bei heißem Rücklauf. Standard ist aus (#14).
- Doku: Zuordnung für EMS-ESP von einem Nutzer bestätigt, mit Vorlage für den Template-Schalter.

## 0.9.6 – 2026-12-19

- Neu: Häkchen *Vorlauf jede Minute wiederholen* für Thermen über EMS-ESP, die den Vorlauf sonst nach einigen Minuten vergessen; Standard ist aus (#16).
- Doku: welcher Wert aus EMS-ESP in welches Feld gehört (noch nicht an einer Anlage bestätigt).

## 0.9.5 – 2026-12-19

- Behoben: Bei einer Therme ohne ebusd zeigte Thriftherm Warmwasser an, obwohl der Warmwassersensor *aus* meldete; jetzt gilt der Sensor (#15).
- Behoben: Bei gesperrter Heizung schrieb Thriftherm einer Therme ohne ebusd immer wieder den kleinsten Vorlauf; jetzt schaltet es nur den Schalter aus (#16).
- Doku: Thermostate mit eigenem Wochenprogramm auf manuellen Betrieb stellen, sonst erscheint „Von Hand geändert“.

## 0.9.4 – 2026-12-14

- Behoben: Direkt gesteuerte Ventile bekamen nach einem Neustart von Home Assistant die Ruhestellung der vorherigen Integration zurück, blieben offen und meldeten „Ventil schließt nicht ganz“.
- Behoben: Nach einem Neustart, während ein Ventil gedrosselt war, öffnete es nie wieder weiter als bis zu der Öffnung, die die vorherige Integration hinterlassen hatte.

## 0.9.3 – 2026-12-14

- Neu: Kommt ein Preis aus einem Sensor, wechselt die günstigere Wärmequelle erst, wenn der Wechsel eine halbe Stunde besteht; ein Börsenpreis lässt die Wärmepumpe nicht mehr im Viertelstundentakt umschalten.

## 0.9.2 – 2026-12-14

- Neu: Strom- und Gaspreis wahlweise aus einem Sensor, etwa für dynamische oder monatliche Tarife; kann er nicht gelesen werden, gilt der eingetragene Preis (#13).
- Neu: Schalter *Therme macht Warmwasser*; bei einer Therme, die nur heizt, gilt kein Heizlauf mehr als Warmwasser (#11).

## 0.9.1 – 2026-12-12

- Neu: zweiter Zeitplan je Raum, etwa für Tage ganztags zu Hause; die Auswahl *Zeitplan* schaltet alle Räume auf einmal um, von Hand oder per Automation.

## 0.9.0 – 2026-12-11

- Neu: Abgleich-Lauf per Knopf oder Dienst. In einer Nacht sucht Thriftherm den Vorlauf, mit dem der kritische Raum gerade noch hinkommt, und setzt die Linie dieses Raums auf Probe. Mit `at_once` beginnt er sofort statt um 22 Uhr; kalte Räume dürfen sich vorher bis zu 6 Stunden aufwärmen.
- Behoben: *Therme Warmwasser aktiv* stand ohne Status01 und ohne Warmwasser-Sensor auf Unbekannt statt auf Außer Betrieb.
- Behoben: „nutzt die Temperatur am Thermostat“ erschien schon bei einem kurzen Aussetzer des Raumfühlers; die Meldung kommt jetzt erst nach 10 Minuten.
- Neu: Engpass-Anzeige: welcher Raum den Vorlauf treibt und wie oft sein Ventil dabei ganz offen ist; eine Reparaturmeldung erst im eindeutigen Fall nach drei Wochen.
- Neu: Abgleich-Tipps aus den gelernten Daten: welche Heizkörper Reserve haben und welche zu klein sind.
- Neu: Eine ruhige Linie sinkt im laufenden Lernen vorsichtig auf Probe und wird zurückgenommen, sobald ein Raum nicht mehr hinkommt.
- Neu: Raum-Option *Darf langsam aufheizen* für große, selten genutzte Räume: Der Raum treibt den Vorlauf nie über die anderen.
- *Schnell aufheizen* hebt jetzt auch bei der Therme den Vorlauf an: 15 Grad über die Linie des Raums, solange er anfordert. Gelernt wird dabei nichts.
- Die Grenz-Kompensation mittelt ihren Startwert zwischen den Außentemperatur-Bereichen, statt in 5-K-Stufen zu springen.
- *Therme Heizbetrieb aktiv* zeigt mit Statusnummer der Therme auch wieder die Brennersperrzeit nach einem Heizlauf (S.8); die Heizstarts zählen weiter nur den Brenner.
- *Therme Vorlauf-Soll (geplant)* zeigt bei gesperrter Heizung den Vorlauf, mit dem der nächste Heizlauf beginnt; das Attribut *Gesendet* sagt, ob er gerade geschickt wird.
- Neue Reparaturmeldung, wenn die eingerichtete Status-Nummer der Therme (ebusd Statenumber) eine halbe Stunde lang keinen Wert liefert.
- Neu: Reparaturmeldungen für stille Ausfälle: ein Raum oder die Außentemperatur eine halbe Stunde ohne Messwert, die Wärmepumpe weg, wo sonst nichts heizt, und eine Auswertung, die wiederholt scheitert.
- Beim Stopp von Home Assistant gehen Ventile, Wärmepumpe und eine Therme über Entitäten nebeneinander und ohne langes Warten zurück.
- Der Abgleich-Lauf beginnt nicht, wenn einem teilnehmenden Raum der Messwert fehlt oder der Modus *Nur Wärmepumpe* gilt.
- Karte: Ein Raum, dessen Werte kurz nicht verfügbar sind, bleibt ausgegraut stehen; die Plus/Minus-Knöpfe sind größer und für Screenreader beschriftet.
- Formular: Die Schalter *Aktive Steuerung freigeben* sagen, was „aus“ heißt; der Wärmepumpen-Schritt sagt, wo ihr Raum gewählt wird.
- Behoben: Meldet ein Thermostat Sekunden nach einem neuen Sollwert noch den vorigen von Thriftherm, gilt das nicht mehr als Änderung von Hand.
- Behoben: Ein Zeitplan-Block, der zu kurz zum Heizen ist, gilt nicht mehr als Komfortbeginn; Blöcke von einer Sekunde nach Mitternacht ließen jeden Abend vorheizen.
- Behoben: Ein direkt gesteuertes Sonoff TRVZB, das nach Better Thermostat nicht mehr ganz schloss (Schließgrad unter 100 %), heizte seinen Raum weiter, sobald ein anderer die Therme laufen ließ. Thriftherm stellt den Schließgrad jetzt auf ganz zu und gibt den alten Wert zurück, wenn es geht; einen später selbst gesetzten Wert lässt es stehen und meldet ihn.
- Behoben: Ein Öffnungsgrad, den Better Thermostat zusammen mit dem Schließgrad hinterlassen hatte, galt als deine Obergrenze, und das Ventil ging nie weiter auf. Thriftherm erkennt das Paar und stellt den Öffnungsgrad auf 100 %; ein Öffnungsgrad unter 100 % an einem Ventil, das ganz schließt, bleibt deine Grenze.
- Behoben: Nach dem Lüften schaltet Thriftherm ein direkt gesteuertes Ventil in den Modus zurück, den es vorher hatte, und hält den Sollwert, den das Ventil dabei selbst zeigt, nicht mehr für eine Änderung von Hand. Bisher ging manches Ventil danach voll auf, und eine eigene Handänderung ging verloren.
- Behoben: Ein Frostraum mit offenem Fenster bekam über ein direkt gesteuertes Ventil keine Wärme, obwohl die Therme für ihn lief.
- Behoben: Kam das Wiedereinschalten eines direkt gesteuerten Ventils nach dem Lüften nicht an, blieb es aus. Thriftherm sendet es jetzt bis zu dreimal.
- Behoben: Nach einem Rücksprung der Uhr konnte ein Vorlauf unter dem Minimum an die Therme gehen.
- Behoben: Fiel MQTT aus, stand die Warnung zum Thermenbefehl jede Minute im Protokoll statt einmal je Ausfall.

## 0.8.5 – 2026-11-27

- Behoben: Schaltete Thriftherm ein direkt gesteuertes Ventil wegen eines offenen Fensters aus, galt dessen Frost-Sollwert als Drehen am Ventil. Der Raum blieb danach zwei Stunden auf Frostschutz.

## 0.8.4 – 2026-11-27

- Behoben: Steuert Thriftherm die Therme aktiv und schickt einen Vorlauf nahe am Höchstwert, galt das normale Überschwingen beim Takten als Warmwasser. Die Heizläufe fehlten dann bei Starts, Brenneranteil und *Therme Heizbetrieb aktiv*.

## 0.8.3 – 2026-11-26

- Neuer Sensor *Therme Zustand*: zeigt den Statuscode der Therme (S.xx) in Worten, etwa Heizbetrieb, Brennersperrzeit, Pumpennachlauf oder Warmwasser.
- Behoben: Bei einer Therme mit Statuscode, die nach ihrem eigenen Drehknopf heizt, galt ein heißer Vorlauf nach dem Heizlauf als Warmwasser, auch nachts ohne Zapfen. Dieser Lauf fehlte dann auch bei *Therme Heizbetrieb aktiv*.

## 0.8.2 – 2026-11-26

- Ein direkt gesteuertes Sonoff TRVZB/TRVZBT öffnet nur noch anteilig, wenn sein Raum anfordert, aber ein anderer Raum einen deutlich höheren Vorlauf vorgibt (der Raum braucht höchstens 80 % seines Heizkörpers): Der Raum schwingt weniger über, die Therme taktet weniger. Fällt der Raum zurück, öffnet das Ventil wieder so weit, wie du es eingestellt hast.
- Wie weit so ein Ventil öffnet, lernt Thriftherm je Raum: Fällt der Raum hinter dem begrenzten Ventil zurück, öffnet es beim nächsten Mal weiter; heizt er nach dem Ruf über sein Ziel hinaus, weniger weit.
- Die anteilige Öffnung ist stufenlos, auch beim Mitheizen: in 10-%-Schritten von 20 % bis ganz offen statt der festen Stufen 30 % und 60 %.
- Die Karte zeigt in der Raumzeile, wie weit ein Ventil mit Öffnungsgrenze (Sonoff TRVZB/TRVZBT) offen ist, wenn es weniger als 100 % ist.
- Statt des Heizbedarfs in Prozent zeigen Karte und Beispiel-Dashboard die Abweichung vom Soll in Grad; der Sensor *Abweichung vom Soll* ist jetzt eingeschaltet, *Heizbedarf (interne Schätzung)* steht unter Diagnose.
- Die Freigabe in den Optionen genügt: Thriftherm stellt die Steuerung danach selbst von *Nur beobachten* auf *Aktiv*. Die Einrichtung beschreibt das Aktivschalten jetzt auch für direkt gesteuerte Ventile.
- Die mitgelieferte COP-Tabelle der Midea PortaSplit reicht jetzt bis −6 °C Außentemperatur.

## 0.8.1 – 2026-11-25

- Thermostat und Heizkörperventile eines Raums stehen in einem Feld; Thriftherm sortiert nach der Integration (Better, Versatile, Generic Thermostat sind Raumthermostate, alles andere Ventile). Ein Heizkörperventil, das bisher selbst als Thermostat eingetragen war, wird beim nächsten Speichern des Raums direkt gesteuert, samt Fenster; ohne Speichern ändert sich nichts.
- Das Formular eines Raums ist kürzer: Oben steht, was jeder Raum braucht; Wärmepumpe und Bad-Trocknung, Komfortzeiten ohne Zeitplan-Helfer, Priorität, interne Wärmequellen, Vorhalt und Ventil-Regelweg liegen in eingeklappten Abschnitten. Gespeichert wird wie bisher.
- Behoben: Thriftherm hielt die Warmwasser-Betriebsart der Therme (ebusd Status02 hwcmode „on“) für laufendes Warmwasser; bei einer Therme mit Speicher galt so jede Stunde als Warmwasser, und das Lernen stand still. Das Feld nimmt jetzt nur einen Binärsensor, ein gespeicherter Status02-Wert wird nicht mehr gelesen.
- Behoben: Die Karte schrieb bei einem Raum, der als erreicht gilt und wieder abkühlt, „Fast erreicht“; jetzt „Gilt als erreicht, heizt wieder unter …“.
- Behoben: Unter *Nur beobachten* meldete die Karte „Therme heizt“ samt Flammen, obwohl nichts an die Therme ging; jetzt „Therme würde heizen (nur beobachten)“.

## 0.8.0 – 2026-11-20

**Von 0.7.5 kommend:**

- Jeder Raum bekommt ein neues Thermostat `climate.thriftherm_<raum>_room_climate`. Räume mit Better Thermostat stehen in Apple Home dann doppelt: in der HomeKit-Bridge eines der beiden ausschließen, am besten das von Better Thermostat.
- Zurück auf 0.7.5 gehen die neuen Optionen verloren (Toleranz unter/über dem Ziel, Fenster bei direkten Ventilen, Vorhalt am Thermostat, Ventile direkt); direkt gesteuerte Räume brauchen dann wieder Better Thermostat.

- Behoben: Ein Raum, der planmäßig vorheizte oder auf ein höheres Ziel aufheizte, galt fürs Heizkurven-Lernen als zurückliegend und hob die Kurve an; jetzt erst, wenn er langsamer steigt als geplant, und solche Schritte gehen nach dem Aufheizen zurück, höchstens 2 Grad über ihrem Anfang; steht der Raum eine Stunde still, hält er.
- Behoben: Ein Lernversuch der Heizkurve wurde zurückgenommen, wenn der Brenner länger lief, weil andere Räume mitheizten; dann sagt er jetzt nichts.
- Behoben: Ein Raum mit nur einer gelernten Aufheizphase heizte stundenlang oder zu spät vor; bis drei Phasen gelernt sind, zählt der mittlere Wert mit der Start-Aufheizrate, eine einzelne Phase verschiebt nichts.
- Behoben: Mit der Therme heizt ein Raum ab Werk höchstens 4 Stunden vor wie mit der Wärmepumpe (eine langsame Rate ließ sonst viele Stunden vorheizen); ein gesetztes *Längstes Vorheizen* gilt weiter, und vor der Rückkehr aus *Abwesend* heizt er so lange wie nötig.
- Behoben: Ein Raum begann zu spät vorzuheizen: Wärme von anderswo (etwa eine Dusche) zählte als schnelles Aufheizen, langsame Phasen weit unter dem Ziel wurden nie gelernt; jetzt zählen beide richtig, auch bei Fühlern in 0,5- oder 1-Grad-Schritten, langsame nur, wenn der Heizkörper heizen kann, und geplant wird nie unter 0,2 Grad je Stunde.
- Neu: Jeder Raum hat ein eigenes Raumklima für Apple Home und Siri, auch Räume mit Better Thermostat; *Aus* bleibt aus, bis du wieder einschaltest; in der HomeKit-Bridge eines der beiden ausschließen, am besten Better Thermostat.
- Neu: Mitheizen auch in der Absenkung, bis zum Absenkungsziel, nie darüber; ein direkt gesteuertes Ventil mit Öffnungsgrenze (Sonoff TRVZB/TRVZBT) öffnet dabei nur anteilig und bekommt danach deinen Wert zurück, auch wenn ein Funkbefehl verloren geht.
- Neu: Vorhalt am Thermostat. Solange die Therme für einen Raum läuft, bekommt sein Thermostat 0,5 Grad mehr, damit es nicht vorher drosselt (je Raum einstellbar, 0 = aus).
- Behoben: Ein Thermostat, das nach einem Neustart oder Batteriewechsel mit anderem Sollwert zurückkam (oder Better Thermostat, wieder eingeschaltet), galt als Dreh von Hand; es bekommt jetzt wieder Thriftherms Sollwert.
- Behoben: Nach einem Neustart von MQTT oder Home Assistant merkte Thriftherm ein verstummtes Ventil erst Stunden später.
- Neu (Vorschau): Heizkörperventile direkt steuern, ohne Better Thermostat. Das Ventil bekommt Sollwert und Raumtemperatur, einen Offset oder einen korrigierten Sollwert; Kindersicherung und Modus am Ventil bleiben unangetastet. Bei offenem Fenster sind die Ventile aus (oder auf Wunsch auf der Frostgrenze), alle 7 Tage werden sie bewegt.
- Neu: *Toleranz unter dem Ziel* und *Toleranz über dem Ziel* (Experte) legen fest, wann ein Raum die Therme anfordert (Standard wie bisher 0,3 darunter bis 0,1 darunter); das Lernen rechnet mit dem eingestellten Band.
- Behoben: Ein direkt gesteuertes Ventil konnte schließen, bevor der Raum aufhörte anzufordern; es bleibt jetzt bis zum Ende offen. Bei Fernwärme oder ohne Therme bekommt es das Ziel.
- Während des Ventilschutzes oder bei fast leerer Batterie lernt die Heizkurve nicht aus dem Raum.
- Behoben: Bei taktender Therme wurde ein Schritt nach oben als „half nicht“ zurückgenommen, auch wenn der Brenner danach nicht länger lief; ein Raum, der allein heizt, blieb so tagelang knapp unter dem Ziel.
- Behoben: Ein Ventil mit korrigiertem Sollwert konnte schließen, solange der Raum noch unter dem Ziel lag; die Korrektur wird dort jetzt auf den nächsten Ventilschritt aufgerundet.
- Der Modus *Nur planen* heißt jetzt *Nur beobachten*; in Automationen bleibt der Wert `shadow`.
- Die Heizkurve kennt keine „gefundenen“ Werte mehr, die nur nach langer Bestätigung nachgaben; die Regel griff in Wochen nie. Im Lernstatus fällt die Angabe weg.
- *Therme Heizstarts heute* sagt, wonach gezählt wird und ob kurze Brennerläufe fehlen können (ohne Gaszähler).
- Behoben: Ohne Gaszähler zählten Brennerläufe unter einer Minute nicht; jetzt zählt jeder, den die Statusnummer zeigt, auch fürs Takten und Lernen.
- *Therme Heizbetrieb aktiv* zeigt den Brenner nach demselben Zeichen wie die Heizstarts.
- Behoben: Ein direkt gesteuertes Ventil fiel auf seinen eigenen Fühler zurück, obwohl der Raumfühler noch galt (Fühler, deren Wert länger als 30 Minuten gleich blieb, ZHA-Fühler unverändert über 6 Stunden, Fühler, die nur bei Änderung melden).
- Behoben: Ein Ventil ohne „aus“ heizte bei offenem Fenster weiter; es bekommt jetzt die Frostgrenze.
- Behoben: Ein Wert, den ein Ventil nicht übernahm, ging jede Minute neu raus; jetzt in wachsenden Abständen.
- Behoben: Der Ventilschutz lief beim Sonoff TRVZB nie.
- Zum Testen lässt sich je Raum der Offset oder der korrigierte Sollwert erzwingen.
- Geht Thriftherm (Raum zurück auf Better Thermostat, deaktiviert, gelöscht, Home Assistant stoppt), bekommen die Ventile ihren eigenen Fühler und alten Offset zurück.
- Neu: Der Raumtemperatursensor ist optional; ohne ihn misst das Thermostat oder das Ventil.
- Behoben: Wer einen Raum von Better Thermostat auf seine Ventile umstellte (oder ein anderes Thermostat wählte), verlor die gelernten Aufheizraten des Raums; das Gelernte bleibt jetzt.
- Neu: Hinweis, wenn ein Ventil hinter Better Thermostat erst mehr als 0,5 Grad unter seinem Soll öffnet, mit dem Rat, es auf −0,4 zu stellen.
- Behoben: Ein Ventil, das erst 1 Grad unter seinem Soll öffnet (Sonoff TRVZB), hielt seinen Raum knapp unter dem Ziel; Thriftherm rechnet die Schwelle jetzt ein.
- Behoben: Ein Raumfühler neben dem offenen Fenster rief bei Frost draußen die Therme; ein Raum mit offenem Fenster zählt jetzt 30 Minuten lang nicht als Frostraum, danach wieder.
- Neu: Taktet die Therme auf kleinster Leistung weit unter dem gesendeten Vorlauf, schickt Thriftherm schrittweise mehr (2 Grad, sobald der letzte Schritt nach 45 Minuten zu sehen ist), solange ein Raum nicht hinkommt (bis 55 °C bei einer Brennwerttherme, neue Option *Brennwerttherme*), statt die Heizkurve anzuheben; so entstandene Anhebungen gehen zurück. Steigen die Räume mit Reserve, geht es einen Schritt zurück; was gereicht hat, merkt sich Thriftherm je Raum und Außentemperatur und beginnt das nächste Heizen damit; ruft ein weiterer Raum mit, bleibt es dabei; heizt die Therme binnen zwei Stunden wieder, beginnt Thriftherm einen Schritt unter dem, womit das letzte Heizen endete.
- Behoben: Ein Raum, dessen Temperatur sich nicht änderte, galt nach 90 Minuten als stummer Fühler und zählte fürs Lernen nicht, obwohl sein Gerät weiter meldete (Zigbee2MQTT schreibt einen gleichen Wert nicht neu); jetzt zählt, wann das Gerät zuletzt gemeldet hat.
- Behoben: Stoppte Home Assistant während Schnellaufheizen oder Trocknen, blieb die Wärmepumpe auf 30 °C; jetzt bekommt sie das Raumziel.

## 0.7.5 – 2026-11-15

- Der Betriebsmodus *Sommerbetrieb* heißt jetzt *Aus (nur Frostschutz)*.
- Die Doku ist neu geordnet, erklärt die Fachbegriffe und sagt, wie lange das Lernen dauert.
- Behoben: Die Heizkurve der Therme pendelte, weil sie mitten im Aufheizen gesenkt wurde; sie lernt jetzt nur von Räumen, deren Soll seit 90 Minuten steht.
- Behoben: Schritte nach oben kamen schneller, als ihre Wirkung messbar war; jetzt mit 90 Minuten Abstand und höchstens 2 Grad.
- Behoben: Bei taktender Therme stieg der Wert eines Raums immer weiter, obwohl mehr Vorlauf nicht half; ein Schritt ohne Wirkung wird jetzt nach 90 Minuten zurückgenommen, und der Lernstatus sagt es.
- Behoben: Was ein Raum allein gelernt hatte, galt auch mit mehreren Räumen und blieb dort für immer stehen.
- Behoben: Raumfühler, die nur bei größeren Änderungen melden (etwa Shelly H&T), hoben die Heizkurve an, weil ihre flache Linie als „Raum steigt nicht“ galt ([#7](https://github.com/alpha-uniform/thriftherm/issues/7)).
- Behoben: Mit Better Thermostat 2.0 konnte ein Raum, den BT sperrt (Ventilwartung, freigegebene Geräte, Start), noch die Therme rufen; das tut er nicht mehr, und ein Wechsel wird sofort gehört ([#8](https://github.com/alpha-uniform/thriftherm/issues/8)).
- Der Lernstatus *Pausiert* heißt jetzt *Wartet auf Heizlauf*; ohne Außentemperatur lernt die Heizkurve nichts.
- Behoben: Ein Raum unter der Frostgrenze hielt die Therme dauerhaft freigegeben; er wird jetzt bis 1 Grad über die Grenze geheizt, und kein Raumziel liegt mehr unter der Frostgrenze.
- Behoben: Eine Wärmepumpe im Schnell-Aufheizen oder Trocknen heizte weiter, wenn die Steuerung genau während eines Befehls auf *Nur planen* gestellt wurde oder die Auswertung ausfiel.
- Behoben: Beim Abschalten der Steuerung blieb der hochgedrehte Lüfter der Wärmepumpe stehen, und ein Lüfternachlauf lief weiter.
- Behoben: Bei Raumzielen unter 14 °C bekam die Wärmepumpe Sollwerte unter 17 °C.
- Behoben: Wer im Sommer von Hand kühlte, verfälschte den gelernten Wärmeverlust der Räume.
- Behoben: Gaszähler, die nur alle paar Minuten melden, landeten zur Hälfte in „nicht zugeordnet“; Zähler in Litern werden umgerechnet, andere Einheiten abgelehnt.
- Behoben: Das Raumformular löschte „von der Wärmepumpe versorgt“, wenn gerade keine Wärmepumpe eingetragen war.
- Behoben: Eine Rückkehr um genau 00:00, in der Karte eingestellt, wurde zu „23:59, vorläufig“.
- Ein Gaszähler mit Durchfluss-Sensor löst beim Brennen nicht mehr alle paar Sekunden einen eigenen Zyklus aus.
- Ein neuer Raum darf nicht auf „cool“ enden; unplausible gespeicherte Lernwerte werden beim Start verworfen.
- Die Heizkurve einer taktenden Therme sinkt jetzt, wenn ein Raum sein Soll dreimal in Folge zügig erreicht; ein Schritt nach unten, nach dem der Raum hängt, wird zurückgenommen.
- Hat mehr Vorlauf einem Raum nicht geholfen, probiert Thriftherm weniger: Ein zu hoch gelernter Wert kommt so von selbst wieder herunter.
- *Lernen zurücksetzen* gilt bei der Therme auch für einzelne Räume (`scope: ["boiler"]`, `rooms: […]`); wer bisher Therme und Räume mit einer Raumliste zurücksetzte, setzt bei der Therme jetzt nur noch diese Räume zurück.
- Nach einem Neustart oder dem Speichern der Optionen lernt die Heizkurve sofort weiter statt erst nach 90 Minuten.
- Diagnose: die letzten zehn Rufe je Raum mit Dauer, Anstieg und Urteil.
- Die Option *Eigene Heizkurve je Raum* entfällt, jeder Raum hat immer seinen eigenen Wert; wer sie abgeschaltet hatte, startet von der bisher gelernten gemeinsamen Korrektur, ältere Werte je Raum werden dabei einmal verworfen.

- Standard-COP-Werte aktualisiert.

## 0.7.4 – 2026-11-12

- Die Räume sind jetzt Untergeräte von „Thriftherm“ und heißen nur noch nach dem Raum („Wohnzimmer“ statt „Thriftherm Wohnzimmer“), nach der Namensregel von Home Assistant 2026.11. Geräte-IDs, Entity-IDs, eigene Namen und Bereiche bleiben.
- Behoben: Hieß ein Raumgerät nur „Thriftherm“, zeigte die Karte bei jedem Raum „Thriftherm“; sie nimmt dann den Bereich des Geräts oder den Raumnamen.
- Neu: Schalter *Raumfühler melden nur bei Änderung* (z. B. Shelly H&T): Raumtemperaturen gelten bis zum Max. Sensoralter statt höchstens 6 Stunden.
- Standard-COP-Werte aktualisiert.

## 0.7.3 – 2026-11-09

- Behoben: Weniger Fehlalarme „Heizkörperthermostat antwortet nicht“; gemeldet wird nur noch, wenn ein Ventil wirklich nicht reagiert.
- Neu: Die Wärmepumpe schützt ihre Räume vor Frost, ohne Zentralheizung sofort, sonst als Reserve nach 30 Minuten.
- Behoben: Eine Wärmepumpe im Schnell-Aufheizen oder Trocknen heizte weiter, wenn man die Steuerung abschaltete.
- Behoben: Eine Therme über Entitäten konnte nach dem Beenden gesperrt bleiben.
- Behoben: Die Wärmepumpe schaltete sich beim Durchlaufen immer wieder selbst ab.
- Die Wärmepumpe zeigt *Abtauen*, und ein eigener Modus wie *Heizen/Kühlen* bleibt dir überlassen.
- Der *Entscheidungsgrund* wechselt viel seltener, und nach einem Neustart gibt es keine Warnung mehr.
- Behoben: Ruhige Zigbee-Außenfühler, Stromzähler in kW und Thermostate in ganzen Grad.
- Sicherer: Personen nicht mehr in der Diagnose, mehr Prüfungen beim Einrichten, kleinere Fehler bei Lernen, Therme und Karte.
- Standard-COP-Werte aktualisiert.

## 0.7.2 – 2026-11-05

- Thriftherm ist keine Beta mehr; der Modus heißt nur noch *Nur planen*.
- Behoben: Lief die Wärmepumpe nach einer Ruhe nicht an, obwohl ein Raum unter Soll war, wartete sie bis zu einer Stunde; jetzt geht ihr Sollwert nach 5 Minuten auf 1,5 Grad über ihre Messung.
- Behoben: Nach dem Trocknen oder dem schnellen Aufheizen lief sie lange über ihrer kleinsten Leistung; 15 Minuten danach wird ihr Sollwert noch einmal gesetzt.
- Behoben: Stand der Ausblasfühler in einem ruhigen Lauf über eine Stunde still, war der COP unbekannt und das Kennfeld lernte nichts; jetzt zählt die Grenze erst, wenn auch sein Gerät schweigt.
- Standard-COP-Werte aktualisiert, neu auch für 0 bis 2 °C.

## 0.7.1 – 03.11.2026

- Neu je Raum: *Längstes Vorheizen* begrenzt, wie früh ein Raum beginnt, und er ruft die Therme dann in seinem Block bis zum Ende ([#6](https://github.com/alpha-uniform/thriftherm/issues/6)).
- Behoben: Ein Vorlauf über 100 °C galt als „Daten fehlen“, Störcodes der Therme als Warmwasser; jetzt warnt eine Reparaturmeldung, und ab 90 °C sowie bei S.53/S.54 gibt es vorerst keine neue Freigabe, die Wärmepumpe heizt ihre Räume dann auch, wenn sie teurer ist ([#5](https://github.com/alpha-uniform/thriftherm/issues/5)).
- Behoben: Stand die Wärmepumpe länger als eine halbe Stunde, galt das immer wieder als neuer Stopp, und ihr Sollwert sank; läuft sie bei einem Raum unter Soll nicht an, geht er nun alle halbe Stunde ein halbes Grad höher.
- Neue Wahl *Wärmepumpe allein* bei *Wenn die Wärmepumpe allein nicht reicht*: kleinste Leistung, ihre Räume rufen die Therme nicht, solange die Wärmepumpe günstiger ist, und die Therme heizt die anderen Räume weiter.
- Behoben: Kam ein Raumthermostat nach einem Neustart mit einem anderen Sollwert zurück, galt das zwei Stunden lang als Änderung von Hand; jetzt gilt wieder der Plan.
- Behoben: Das COP-Kennfeld kannte je Stufe nur die letzten 45 Minuten Lauf und lag zu hoch, in der Stufe des Starts bis 27 %; jetzt summiert es Wärme und Strom über die ganze Heizzeit samt Start und Nachlauf, Altes verblasst mit 100 Laufstunden Halbwertszeit.
- Behoben: Der COP eines kurzen Laufs wählt nicht mehr die Heizung und stoppt damit die Wärmepumpe; der Sensor zeigt ihn weiter, entschieden wird nach dem eingeschwungenen Wert oder dem Kennfeld.
- Behoben: Stoppte ein zu niedriger eingeschwungener COP die Wärmepumpe und startete das Kennfeld sie wieder, wechselten Laufen und Ruhen endlos; jetzt sperren zwei solche Werte mit mindestens 30 Minuten Abstand sie auch über eine Pause von bis zu einer Stunde (*Sperre nach Vereisung / Ineffizienz*, Standard 120 Minuten).
- Neue Lernphase: Das alte Kennfeld ließ sich nicht umrechnen. Bis eine Stufe 3 Stunden Laufzeit hat, gilt sein Wert schwach gewichtet weiter (Grundlage *Alte Tabelle*), und Lernläufe sind dort wieder möglich.
- Ein neuer Schlauchfaktor rechnet das Kennfeld nur um; eine andere Lüfterstufe im Normalbetrieb lässt es neu beginnen, wie schon eine andere Luftmengen-Kennlinie.
- Behoben: Der COP war oft „unbekannt“, weil ein ruhiger Fühler als veraltet galt; jetzt zählt die letzte Meldung am Ausblas 60 Minuten; an der Ansaugung 3 Stunden, sobald auch ihr Gerät schweigt, sonst bis zu einem Tag (einstellbar unter *COP-Messung*).
- Behoben: *Jetzt trocknen* ließ den Verdichter stehen; jetzt läuft die Wärmepumpe beim Trocknen etwas stärker.
- Die Wärmepumpe folgt ihrer steigenden Messung und schaltet sich seltener selbst ab.
- Weniger harte Starts der Wärmepumpe: Ist die Heizung günstiger, aber ein Raum noch gewünscht, bleibt sie im Heizbetrieb und ruht, statt aus- und wieder einzuschalten; der *Entscheidungsgrund* sagt dann „Heizung günstiger“.
- Behoben: Zur Rückkehr aus Abwesend wird auf das Soll geheizt, das dann laut Plan gilt; kommst du am Ende der Komfortzeit zurück, ist das die Absenkung, kurz vor einer Komfortzeit wird für diese vorgeheizt.
- Behoben: Vor der Rückkehr aus Abwesend wird kein Raum kälter gestellt als die Abwesenheitstemperatur.
- Behoben: Beim Abtauen wird die Wärmepumpe nicht mehr ausgeschaltet, wenn die Räume warm sind.
- Neue Therme in der Liste: Vaillant atmoTEC pro VUW PL 240/3-3M ([#4](https://github.com/alpha-uniform/thriftherm/issues/4)).
- Standard-COP-Werte aktualisiert.

## 0.7.0 – 30.10.2026

Im Normalbetrieb läuft die Wärmepumpe nur noch mit kleinster Leistung, dort ist ihr COP am besten. Konfiguration Version 4, die ältere Versionen nicht laden: Vor dem Update ein Backup machen, falls du zurückwillst.

- Ein halbes Grad über dem Soll des kältesten Raums ruht die Wärmepumpe, sie piept seltener; kommt ein Raum nicht hinterher, hilft die Therme oder Fernwärme. Ihr COP wird nur noch bei kleinster Leistung gemessen. Die Optionen *Sollwert folgt den Räumen* und *Sollwert-Abstand* entfallen.
- Neue Optionen *Wenn die Wärmepumpe allein nicht reicht* (Therme oder Fernwärme hilft, Wärmepumpe dreht höher, langsamer warm werden) und *Lüfterstufe im Normalbetrieb* (Standard Auto).
- Aufheizraten getrennt für Therme und Wärmepumpe, in Wärmepumpen-Räumen ab 0,5 Grad je Stunde neu gelernt; mit der Wärmepumpe beginnt das Vorheizen höchstens 4 Stunden vorher.
- Ein Raum ruft die Therme nur, wenn auch sein Thermostat heizen will ([#3](https://github.com/alpha-uniform/thriftherm/issues/3)).
- Abwesend endet auf Wunsch, sobald eine gewählte Person heimkommt (Regelparameter).
- Optional der Strom der Heizungspumpe im Kostenvergleich (Leistung in den Thermen-Optionen).
- Trocknen im Bad mit Fensterkontakt nur bei offenem Fenster: Hinaus geht die Feuchte nur dort.
- Standard-COP-Werte aktualisiert.
- Behoben: Stand die Wärmepumpe in einem wärmeren Raum, blieb ihr Verdichter stehen; das Trocknen blies dann nur Luft.

## 0.6.8 – 27.10.2026

- Etwas weniger Arbeitsspeicher (rund 0,5 MB).

## 0.6.7 – 26.10.2026

- Behoben: Mit ZHA galten Thermostate und Raumfühler als stumm, wenn sich ihre Werte lange nicht änderten ([#2](https://github.com/alpha-uniform/thriftherm/issues/2)).

## 0.6.6 – 26.10.2026

- Fehlersuche: Ein Raum kommt nicht ans Soll, obwohl die Korrektur an der Grenze steht (Heizkörper zu klein).
- Behoben: Der Sensor *Therme Heizstarts heute* zählte manchmal einen Start wieder ab; Home Assistant warnte dann im Protokoll.

## 0.6.5 – 23.10.2026

- Weniger unnötige Brennerstarts: Ein Anstieg des Vorlaufs wartet, solange die Therme ihre Sperrzeit abwartet (S.5–S.8).
- Ein gerade beendetes Komfortfenster ruft die Therme nicht mehr.
- Nach einer Pause ohne Vorgabe springt der Vorlauf nicht mehr auf einmal hoch.
- Neuer Sensor *Therme Heizstarts heute*.
- Die Karte trägt sich selbst als Dashboard-Ressource ein ([#1](https://github.com/alpha-uniform/thriftherm/issues/1)); mit Ressourcen in YAML siehe [Fehlersuche](FEHLERSUCHE.md#die-thriftherm-karte-fehlt-custom-element-doesnt-exist).
- Keine Wärmepumpen-Warnung mehr bei *Nur Heizung*.
- Trocknen mit *Sollwert folgt den Räumen*: Das Gerät bleibt nicht mehr stehen.
- Der Lernstatus zeigt, wenn die Heizkurven-Korrektur an ihrer Grenze steht.
- Thriftherm steht in der Standardliste von HACS.
- Standard-COP-Werte aktualisiert.
- Behoben: Bei *Nur Wärmepumpe* heizte die Therme auch, wenn die Wärmepumpe von Hand lief, wartete oder nicht lieferte.
- Behoben: Normales Herunterregeln des Verdichters bei Frost sperrte die Wärmepumpe zwei Stunden als vereist.
- Behoben: Der COP der Wärmepumpe fehlte in vielen Takten, wenn der Lüfter in den Pausen langsam drehte.
- Behoben: Eine Wärmepumpe ohne Lüfterstufen startete nicht; nach einem gescheiterten Start übernimmt die Therme sofort.
- Behoben: Ein Zeitfenster wie `00:00-00:00` galt als leer statt als ganzer Tag.
- Behoben: Ein Fensterkontakt, der kurz ausfällt und offen zurückkommt, galt nicht sofort als offen.

## 0.6.4 – 18.10.2026

- Die Wärmepumpe wird zuerst höher gestellt, bevor die Therme hilft; ob sie drosselt, sagt ihr eigener Messwert.
- Infozeile am Raum: nächster Wechsel laut Zeitplan und Trend (ausblenden mit `hidden_controls: [info]`).
- Raumkarte ohne Kopfzeile (`header: false`).
- *Zurück zur Automatik* auch nach *Schnell aufheizen* und *Jetzt trocknen*.
- Standard-COP-Werte aktualisiert.

## 0.6.3 – 16.10.2026

- Neue Raumkarte für die Seite eines einzelnen Raums.
- Die Karten zeigen *Fast erreicht*.
- Der Warmstart einer Kombitherme zählt als Warmwasser, nicht als Heizstart.
- Fehlersuche: kalter letzter Heizkörper (Pumpenstufe d.19), Raum knapp unter Soll, fehlende Karte.

## 0.6.2 – 16.10.2026

- Eigene Dashboard-Karte, kommt mit der Integration (*Karte hinzufügen → Thriftherm*).
- Die Doku liegt jetzt in `de/` und `en/`; alte Links in den Hauptordner laufen ins Leere.
- Beispiel-Dashboard verständlicher. Die README sagt: alles lokal, keine Daten nach außen.

## 0.6.1 – 16.10.2026

- COP-Werte eines Modells für Geräte ohne eigene Sensoren (bisher Midea PortaSplit).
- Beispiel-Dashboard zum Einfügen.

## 0.6.0 – 15.10.2026

- Vorlauf je Raum gelernt: Der Raum, der am meisten braucht, bestimmt ihn.
- Aufheiztempo nach Wunsch (Standard aus).
- Gas getrennt nach Heizung und Warmwasser.
- Trocknen nach dem Duschen, Taste *Jetzt trocknen*.
- Änderungen von Hand gelten überall gleich, mit *Zurück zur Automatik*. Bei Better Thermostat muss dessen Kindersicherung aus sein, damit ein Dreh am Ventil zählt.
- Die Wärmepumpe ist keine Vorschau mehr.
- Vorschau: Versatile Thermostat und eine Therme über Entitäten (etwa OpenTherm).
- Doku und Formulare neu geordnet.
- Behoben: Das Vorlauf-Minimum war ein Sockel, gelernte Korrektur und Bedarfszuschlag kamen obendrauf.
- Behoben: Ein Zeitplan-Block bis 23:59 mit einem Block ab 00:00 danach beendete den Komfort.
- Behoben: Nach einem Neustart heizte die Therme für einen Raum, den die Wärmepumpe versorgt.
- Behoben: Ein Thermostat, das in seinem eigenen Raster antwortet (21,5 °C gesendet, 22 °C gezeigt), galt als übersteuert.
- Behoben: Reparaturmeldungen verschwanden nach jedem Neustart und kamen wieder.

## 0.5.7 – 11.10.2026

- Ein Sollwert der Wärmepumpe mit Lüfterstufe geht nicht mehr verloren.

## 0.5.6 – 11.10.2026

- Eine Heizkurve je Lastfall: ein Raum, wenige, die Mehrheit.
- Wärmepumpen-Option *Sollwert folgt den Räumen* und Lüfternachlauf.
- Lernschritte wachsen (1, 2, 4 Grad); eine passende Korrektur bleibt.
- COP auch bei einer taktenden Wärmepumpe.
- Behoben: Ein Neustart von Home Assistant stoppte eine laufende Wärmepumpe.

## 0.5.5 – 11.10.2026

- Heizkurve in Höhe und Steigung gelernt.
- Brennerläufe am besten vorhandenen Zeichen erkannt.

## 0.5.4 – 11.10.2026

- Eine taktende Therme lernt aus den Räumen.
- Sensor *Therme Brenneranteil*.

## 0.5.3 – 10.10.2026

- Nur Doku: Warmstart einer Kombitherme, Knopf für HACS.

## 0.5.2 – 10.10.2026

- Option *Warmwasser bereithalten* (mit Warmwasserspeicher an lassen).
- Behoben: Ein Thermostat galt schon nach einer Stunde als stumm, jetzt nach zweieinhalb.
- Behoben: Eine Komfortzeit bis 23:59 schloss die letzte Minute des Tages aus.

## 0.5.1 – 09.10.2026

- Ohne Gaszähler fallen *Gasleistung* und *Gasenergie* weg: Dashboard-Karten, die sie zeigen, entfernen.
- Der Lernstatus nennt, was ihn pausiert hat.
- Komfort unter der Absenkung zieht die Absenkung mit.
- Behoben: Ein Zeitplan-Block bis 24:00 lief nicht über Mitternacht.

## 0.5.0 – 04.10.2026

Konfiguration Version 3, die ältere Versionen nicht laden: Vor dem Update ein Backup machen, falls du zurückwillst.

- Mitheizen: längere Brennerläufe, weniger Starts.
- Räume rufen mit Hysterese (ab 0,3 Grad unter Soll, bis 0,1 Grad), nicht in der letzten halben Stunde der Komfortzeit.
- Warmwasser am Statuscode der Therme erkannt.
- Echo-Filter für Better Thermostat.
- Die Steuerung läuft weiter, wenn ein Sensor, ein Ventil oder ein Befehl ausfällt.
- Weniger Zeilen in der Datenbank von Home Assistant.
- Behoben: Eine kalte Therme verlor nach sechs ruhigen Stunden ihre Daten, und die Therme fiel auf ihren Drehknopf zurück.
- Behoben: Ein gescheiterter Befehl an ein Gerät hielt die übrigen auf.
- Behoben: Ein Preis von 0 oder ein Wert wie „nan“ aus einer anderen Integration stoppte die Steuerung.

## 0.4.0 – 18.09.2026

- Erste Version, die eine echte Therme Tag und Nacht steuert: Erkennung über ebusd, Fernwärme oder Wärmepumpe allein, geplante Rückkehr, Deutsch und Englisch.

## 0.3.0

- Umbenannt in Thriftherm (Domain `thriftherm`).
