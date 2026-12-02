# Anforderungen

Jede Anforderung hat eine Nummer. „Nachweis" nennt die Tests (`tests/`) oder sagt,
was offen ist. Neue Anforderungen hier zuerst eintragen, dann umsetzen.

„Browser" heißt: am 30.11.2026 in Firefox mit erfundenen Daten geprüft (Abläufe, Trennung der
Fälle, 10 Seiten in Handybreite). Diese Prüfung läuft nicht automatisch mit.

## Fälle
| Nr. | Anforderung | Nachweis |
|---|---|---|
| F1 | Fälle nach Rechtsgebiet gruppiert, mit Name, Aktenzeichen, Status, Zahlen und nächster Frist; filterbar | test_faelle, Browser |
| F2 | Jeder Fall hat Bereiche: Übersicht, Dokumente, Fristen, KI-Analyse, Schriftverkehr, Abrechnung, Protokoll | Browser |
| F3 | Strikte Trennung: nie Daten, Eingaben oder Antworten eines anderen Falls anzeigen oder speichern | Browser |
| F4 | Archivieren ist umkehrbar, warnt bei offenen Fristen und ist während einer Analyse gesperrt, auch bei gleichzeitigem Start | test_faelle, test_runde2, test_analysen, test_sicherheit |
| F5 | Endgültig löschen: nur Admin, nur im Archiv, mit Grund und eingetipptem Kurznamen; Rechnungen acht Jahre geschützt | test_faelle |
| F6 | Akte mit Versionen und Schutz vor gleichzeitigen Änderungen | test_runde2 |
| F7 | Kontakte mit Kollisionsprüfung (Mandant/Gegner, beide Richtungen) | test_regression |
| F8 | Vorhandene Fälle werden nie überschrieben | test_regression |
| F9 | Mandatsanfrage über eigenes Formular, begrenzt auf 64 KB und 5 pro Stunde und Gerät | test_runde2, test_sicherheit, Browser |
| F10 | Anfrageformular aus, bis ein Admin einen Datenschutzhinweis freigibt und die rechtliche Prüfung bestätigt. Platzhalter verhindern die Freigabe | test_datenschutz |
| F11 | Hinweis vollständig vor dem Absenden zeigen, ohne Einwilligungshaken; bei neuer Fassung Eingaben behalten; gültige Fassung bei der Anfrage speichern, keinen Namen ins Protokoll | test_datenschutz |
| F12 | Fassungen sind unveränderlich, höchstens eine ist aktiv, auch bei gleichzeitigen Freigaben | test_datenschutz |
| F13 | Unterschriften im Fall auf einem eigenen, nicht angemeldeten Gerät mit einmaligem Code (15 Minuten); dort nur Kanzlei, Art, Text und Name; Ablehnen so leicht wie Unterschreiben; eingetippter Name als Alternative | test_unterschrift |
| F14 | Empfang und Einwilligung klar getrennt, je Vorgang ein rechtlich geprüfter, unveränderlicher Text; nur Einwilligungen und Entbindungen sind widerrufbar (für die Zukunft, Nachweis bleibt) | test_unterschrift |
| F15 | Nur Bild, Textfassung, Name, Methode und Zeitpunkt speichern, keine Bewegungsdaten. Keine qualifizierte elektronische Signatur, kein Identitätsnachweis, nie eine Cloud-Freigabe | test_unterschrift |

## Fristen und Termine
| Nr. | Anforderung | Nachweis |
|---|---|---|
| T1 | Fristende nach §§ 187, 188 BGB. Gespeichert wird immer das frühere Datum; fällt es auf Samstag, Sonntag oder einen Feiertag am Ort, zeigt FEE-Agent den nächsten Werktag als Hinweis „nach § 193 BGB ggf. …" (Fall, Wiedervorlage, Kalenderdatei ohne Fristtext). Übernehmen nur ausdrücklich beim Bearbeiten. Feiertage selbst berechnet (Ostern nach dem gregorianischen Verfahren), je Bundesland aus der Verwaltung; ohne Bundesland nur bundesweite und eine Warnung; gemeindeweise Feiertage nur als Hinweis | test_regression, test_fristen |
| T2 | Fristen aus Dokumenten erkennen und als ungeprüft (`auto:`) kennzeichnen; nie im Portal | test_regression, test_runde2 |
| T3 | Anlegen, ändern (samt Vorfrist), erledigen, wieder öffnen; alles im Protokoll | test_runde2 |
| T4 | Wiedervorlage über alle Fälle, Termine, Kalender-Export ohne Fristtexte | test_runde2, test_fristen |
| T5 | Fristen mit KI suchen, je Dokument und nur per Klick: Ziele und Freigaben wie K3, K7 bis K9. Das Modell liefert Zitat und Datum oder Dauer; FEE-Agent verwirft Zitate, die nicht wörtlich im Text stehen, und Daten, die nicht im Zitat stehen, und rechnet Dauern selbst. Ergebnis „auto: KI, ungeprüft", nie bestätigt, nie im Portal; Text höchstens 15.000 Zeichen, Zeitgrenze lokal 900 s, Cloud 180 s; XML ausgenommen (D4). Nach Abbruch oder Widerruf wird nichts gespeichert | test_fristen; echter Lauf mit lokaler KI (02.12.2026, Testgerät). **Offen:** Trefferquote kleiner Modelle |

## Dokumente und Schriftverkehr
| Nr. | Anforderung | Nachweis |
|---|---|---|
| D1 | PDF, Scan, Bild, Word, Excel, E-Mail mit Anhängen lesen; Fehler immer melden | test_regression, test_fachlogik |
| D2 | Originale nie überschreiben; Download nur als Datei, nie als Webseite | test_regression, test_runde2 |
| D3 | beA-Ein- und Ausgang über Ordner, Diktat (whisper), Vorlagen | test_fachlogik, test_regression |
| D4 | XML annehmen und sicher lesen (kein DTD, keine Entities, kein Netz). Ist sie nicht sicher lesbar: Original speichern und verständlich hinweisen. Fristen nur bei Daten direkt nach dem Wort „Frist", nie aus Rechnungs- oder Fälligkeitsdaten | test_paperless |
| D5 | Kopie an Paperless erst, wenn ein Admin es einschaltet (Standard aus), dann für neue Dokumente automatisch, für vorhandene einzeln; ohne Fall- und Dateinamen. Das Original bleibt maßgeblich. Ohne Paperless läuft alles andere normal weiter | test_paperless; mit Paperless 3.5.1 von Hand geprüft |
| D6 | Nie doppelt übergeben, auch bei verlorener Antwort, Absturz in jedem Zustand und älterer Sicherung; Unklares anzeigen und nie erneut senden. „Vorhanden" erst nach Prüfung von Besitzer, Titel, Feld und Prüfsumme | test_paperless; von Hand geprüft |
| D7 | Was nicht sicher frei von DOCTYPE ist, erreicht Paperless nie (Inhalt zählt, nicht nur die Endung); keine Verknüpfungen senden. Ablehnungen mit gekürztem Grund anzeigen, nie „Rechnung ungültig" | test_paperless; von Hand geprüft |
| D8 | Löschen eines Falls erzeugt dauerhafte Löschaufträge ohne Namen, auch in älteren Versionen und während eines Uploads. Nur bei passendem Besitzer und Titel löschen; „gelöscht" erst, wenn Dokument, Suche und Papierkorb leer sind und keine Aufgabe läuft. Offene sind sichtbar | test_paperless (mit 8423694 und 913ee84); von Hand geprüft |
| D9 | Täglicher Abgleich: fehlende, abweichende und nicht zugeordnete Kopien sowie geänderte Originale melden, nichts davon löschen | test_paperless; von Hand geprüft |
| D10 | Suche um Paperless-Treffer aktiver Fälle ergänzen: ohne Doppelte, als reiner Text; die eigenen Treffer warten nie darauf | test_paperless, Browser (01.12.2026) |
| D11 | Rechnungen an die Kanzlei ohne Fall: nur Admins, nur als Download, ohne KI und Fristen, nie löschen; in Sicherungen enthalten. XML-Rechnungen beim Hochladen mit KoSIT prüfen, Ergebnis speichern und zeigen; abgelehnte bleiben gespeichert | test_paperless, test_kosit, Browser (01.12.2026). **Offen:** Aufbewahrung steuerlich klären |
| D12 | Paperless-Zugang: eigener Nutzer mit genau den nötigen Rechten, Token nur als Datei. Wiederholte Einrichtung verdoppelt nichts und übernimmt nichts Fremdes. Kopien einer Sicherung senden und löschen nie von selbst; ein anderes Paperless wird nie angefasst | test_paperless; von Hand geprüft |

## KI-Analyse
| Nr. | Anforderung | Nachweis |
|---|---|---|
| K1 | Fünf Subagenten nacheinander, Fortschritt je Schritt sichtbar | test_analysen |
| K2 | Analysen bleiben beim Fall gespeichert; nach einem Neustart gelten laufende als abgebrochen | test_analysen |
| K3 | Cloud-Modelle nur mit Freigabe des Falls (K7) und Bestätigung je Analyse für genau die angezeigte Freigabe (Server prüft beides); Standard ist lokal, nie automatisch Cloud. Lokal sind nur `localhost`, private IP-Adressen und `FEE_LOKALE_HOSTS`; keine Umleitungen, lokal kein Proxy | test_runde2, test_gui, test_sicherheit, test_freigabe |
| K4 | Bei Fehlern abbrechen, nicht weiterrechnen; Haftungshinweis immer vollständig | test_regression |
| K5 | Nicht gekennzeichnete Fundstellen: einmal nachbessern, sonst deutlich warnen | test_analysen |
| K7 | Nur ein Admin gibt Cloud-KI je Fall frei, mit Bestätigung und Fundstelle, genau für Adresse und Modell. Keine Freigabe entsteht automatisch. FEE-Agent speichert nur die Bestätigung und prüft die Zulässigkeit nicht | test_freigabe |
| K8 | Getrennte Ziele lokal und cloud, nie ein Ausweichen; kein API-Key geht an einen anderen Anbieter | test_freigabe |
| K9 | Vor jedem Modellaufruf neu prüfen: Analyse aktiv, Ziel samt API-Key unverändert, lokal noch lokal oder genau die Freigabe vom Start gültig; bei Fehlern nichts senden | test_freigabe |
| K10 | Widerruf, neues Cloud-Ziel (auch A → B → A), Archivieren und Wiederherstellen beenden die Freigabe. Widerruf und neues Ziel brechen auch Cloud-Analysen ab. In Sicherungen sind alle Freigaben widerrufen | test_freigabe |
| K11 | Docker: lokale KI im selben Gerät nur mit Profil `ki-lokal`, ohne Internet und Ports, nur für FEE-Agent erreichbar, ohne root, Speicher und CPU begrenzt; gilt als lokal (feste private Adresse). Modell mit Lizenz Apache-2.0 oder MIT, Download nur mit fester Adresse und Prüfsumme, nie über eine vorhandene Datei; nicht in der Gesamtsicherung | test_docker; mit Docker von Hand geprüft (02.12.2026, Testgerät). **Offen:** fachliche Qualität kleiner Modelle, Kanzlei-Gerät |
| K6 | Nach einem Abbruch beginnt kein neuer Modellaufruf, und es werden keine Falldaten mehr gespeichert | test_analysen, test_sicherheit |

## Abrechnung
| Nr. | Anforderung | Nachweis |
|---|---|---|
| A1 | RVG-Gebühren nach § 13 RVG / Anlage 2 (Stand 2025) | test_regression |
| A2 | Rechnungen mit festgeschriebenen Pflichtangaben und eindeutiger Nummer | test_runde3, test_regression |
| A3 | XRechnung 3.0, beim Erstellen mit dem KoSIT-Validator geprüft (19 % und § 19 UStG bestehen). Erstes Ergebnis unveränderlich gespeichert; Dateiname und Anzeige nennen „geprüft", „abgelehnt" oder „ungeprüft" (ohne Validator). Prüft Form und Regeln, nicht die steuerliche Richtigkeit | test_kosit, test_regression |
| A4 | Weitere Positionen: Auslagen (netto, steuerpflichtig wie die Rechnung), RVG-Gebühren (Betrag nur vom Server, Satz, Gegenstandswert und VV-Nummer auf der Rechnung, § 10 Abs. 2 RVG), Pauschale Nr. 7002 VV RVG (20 % nur der Gebühren, höchstens 20 €). Rundung je Position ROUND_HALF_UP, Summen aus gerundeten Positionen, BR-CO-Summen stimmen | test_rechnungsarten |
| A5 | Vorschussrechnung (§ 9 RVG, Typ 386). Bezahlte Vorschüsse in einer Schlussrechnung desselben Falls einmal anrechnen: volle Steuer, Vorschüsse brutto abgezogen, TotalPrepaidAmount und Verweis | test_rechnungsarten |
| A6 | Storno (Typ 381, neue Nummer, Verweis auf Original, gleiche Beträge); Original bleibt unverändert, Zeiten werden frei; nur einmal, kein Storno vom Storno; bezahlt: Warnung „Rückzahlung selbst veranlassen"; angerechneter Vorschuss erst nach Storno der Schlussrechnung. Nur Admins, im Protokoll | test_rechnungsarten |
| A7 | Alle Rechnungsarten bestehen den KoSIT-Validator (19 % und § 19 UStG): Zeiten + Auslagen + RVG + Pauschale, Vorschuss, Schlussrechnung, Storno | test_rechnungsarten (echter Validator) |
| A8 | Auslandsfälle, Reverse Charge, andere Steuersätze, durchlaufende Posten | **nicht enthalten**, erst steuerlich klären. Steuerliche und berufsrechtliche Prüfung bleibt beim Anwalt/Steuerberater |

## Sicherheit und Betrieb
| Nr. | Anforderung | Nachweis |
|---|---|---|
| S0 | Alle Nutzer sehen alle Fälle. Nur Admins löschen Zeiten, geben sie frei und lesen das Protokoll (auch je Fall) | test_datenschutz, test_runde2 |
| S1 | Anmeldung mit eigenem Konto, Rollen, Sperre nach 5 Versuchen (auch parallel), 12-Stunden-Sitzung; der letzte Admin mit Passwort bleibt immer erhalten; Entzug wirkt sofort und beendet die Sitzungen | test_konten, test_api, test_regression, test_sicherheit, test_freigabe |
| S15 | Passwörter nur als scrypt-Hash mit Salt, 12 bis 128 Zeichen, höchstens zwei Berechnungen gleichzeitig. Unbekannte Konten rechnen gleich viel. Nie in Antworten, Fehlern, Export oder Protokoll | test_konten |
| S16 | Ersten Admin nur per Befehl auf dem Server anlegen oder zurücksetzen, auch im Betrieb; Passwort nur verdeckt | test_konten; im Container von Hand geprüft |
| S17 | Startpasswort einmal zeigen; bis zum eigenen Passwort sperrt der Server alle anderen Wege. Neues Passwort beendet alle anderen Sitzungen, auch bei gleichzeitigen Änderungen | test_konten |
| S18 | Update behält Nutzer und Rollen ohne Passwort. Nach Rückkehr und erneutem Update erbt kein anderes oder neues Konto ein Passwort | test_konten (mit Version 913ee84) |
| S2 | Kein Inline-Code im Browser (strenge CSP); Fremdinhalte nur als Text ausgeben | test_gui, test_runde2 |
| S3 | Schreibende Anfragen fremder Webseiten abweisen; Größengrenzen für die tatsächlich empfangenen Bytes (Anmeldung und Anfrage: 64 KB); nur erlaubte Netze | test_runde2, test_regression, test_sicherheit |
| S4 | Im Netzwerk HTTPS, unverschlüsselt nur auf diesem Rechner (wenn Zertifikat eingerichtet) | test_runde3 |
| S5 | Portal nur mit Sachverhalt und geprüften Fristen, 30 Tage gültig, sperrbar | test_runde2 |
| S6 | Protokoll ohne Passwörter; API-Key nur für Admins und nie im Export; Einstellungen nur über feste Listen ausgeben | test_runde2, test_regression, test_sicherheit |
| S7 | Sicherung von Hand, auf Wunsch verschlüsselt, geprüft, vollständig wiederherstellbar; unlesbare und sich ändernde Dateien sind Fehler; Prüfung auch auf einem anderen Gerät (`--pruefen`) | test_runde2, test_runde3, test_sicherung |
| S10 | Automatische Sicherung nur für einen geprüften öffentlichen Schlüssel; private Schlüssel abgelehnt; einschalten erst nach Fingerabdruckvergleich, Kontrollcode und Einrichten des Ziels | test_sicherung |
| S11 | Nur verschlüsselt und nur auf das eingerichtete Ziel, nie ersatzweise lokal; Kennung und anderes Dateisystem bei jedem Lauf prüfen; nie etwas ersetzen. Ein hängendes NAS blockiert keine Web-Anfrage | test_sicherung; **offen:** echtes NAS (CIFS/NFS) |
| S12 | Täglich mit Nachholen; Warnung für Admins auf jeder Seite; die Oberfläche nennt genau, was geprüft ist und was nicht | test_sicherung |
| S13 | Aufbewahrung 30 Tage, mindestens drei geprüfte; nur erfasste, unveränderte Dateien löschen, auch bei verstellter Uhr. **Offen:** Bestätigung der Fristen durch die Kanzlei | test_sicherung |
| S14 | Nach dem Löschen eines Falls ohne Namen anzeigen, solange erfasste ältere Sicherungen bestehen | test_sicherung |
| S8 | Datenbank nur für den Besitzer lesbar; bestehende Datenbanken werden ohne Datenverlust übernommen | test_regression, test_runde2, test_analysen |
| S19 | `X-Forwarded-For` und `-Proto` nur von genau einer festgelegten Adresse glauben, ohne Proxy nie. Hinter dem Proxy gelten nur `FEE_TRUSTED_NETS`, nie das Docker-Gateway; Fehler sperren alles und werden beim Start gemeldet | test_proxy; **offen:** Adressen echter Geräte auf dem Kanzlei-Gerät |
| S20 | Docker: nur Caddy im Netzwerk und nur mit HTTPS; alle Dienste ohne root, Capabilities und Schreibrechte außerhalb ihrer Volumes; getrennte Netze; Paperless ohne Internet und nicht veröffentlicht | von Hand geprüft; **offen:** Kanzlei-Gerät, ARM |
| S21 | Gesamtsicherung im Stillstand, nur verschlüsselt und geprüft; danach laufen genau die Dienste wie vorher, auch bei Fehler und Abbruch; kein Docker-Zugriff für FEE-Agent; ohne CA-Schlüssel; nie automatisch gelöscht | test_gesamtsicherung, mit Docker von Hand geprüft; **offen:** echtes NAS, große Datenmengen, Kanzlei-Gerät, Aufbewahrung |
| S22 | Wiederherstellen nur in eine leere Installation und aus einem vollständig geprüften, nicht vertrauenswürdigen Archiv; ein halber Stand startet nie; vorher ist alles angehalten; eine Probe sendet und löscht nie von selbst | test_gesamtsicherung, mit Docker von Hand geprüft; **offen:** Übung auf getrenntem Gerät |
| S23 | Statusseite nur für Admins, ohne Namen, Sperren, NAS und Änderungen; der Healthcheck liest die Datenbank und bleibt bei langen Schreibaktionen gesund. Zeile „E-Rechnungs-Prüfung (KoSIT)" mit Versionen oder „nicht verfügbar"; Zeile „Lokale KI" mit „erreichbar" und Modell, „nicht erreichbar" oder „nicht eingerichtet" | test_gesamtsicherung, test_kosit, test_docker, Browser, mit Docker von Hand geprüft |
| S9 | Tests berühren nie echte Daten | conftest |

## Bedienung
| Nr. | Anforderung | Nachweis |
|---|---|---|
| B1 | Jede Seite hat eine eigene Adresse; Zurück-Taste und Neuladen funktionieren | Browser 02.12.2026, Desktop (1366×768) + Handy (390×844) + Tastatur: alle Seiten und Fallbereiche, Zurück/Vor, Neuladen auf Unterseiten |
| B2 | Verständliche Meldungen, Rückfragen vor riskanten Aktionen, deutsche Daten, Resttage | Browser 02.12.2026, Desktop (1366×768) + Handy (390×844) + Tastatur. Behoben: technische KI-Fehlermeldungen, ISO-Daten in Portal, Suche, Protokoll und KI-Bericht, Knöpfe für unzulässige Zahlungs-/Storno-Schritte. Offen: Datumsfelder zeigen das Format der Browsersprache; die Vorfrist-Texte „(7 T. vor)“ sind gespeichert und bleiben so |
| B3 | Bedienbar per Tastatur und auf dem Handy | Browser 02.12.2026, Desktop (1366×768) + Handy (390×844) + Tastatur: kein seitliches Scrollen, alle Felder beschriftet, Fokus sichtbar, Rückfragen starten auf „Abbrechen“ und geben den Fokus zurück. Offen: Der Kopf mit Menü belegt auf dem Handy etwa ein Drittel der Höhe; die Druckansicht öffnet sofort den Druckdialog (im Testbrowser nicht prüfbar) |

## Muss die Kanzlei klären
§ 203 StGB, § 43e BRAO und Datenschutz bei Cloud-KI; Umsatzsteuer und E-Rechnung;
Aufbewahrungsfristen; fachliche Prüfung von Fristen, Gebühren und KI-Ergebnissen.
