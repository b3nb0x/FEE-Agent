// Paperless: Schalter, Verbindung, Übergaben, Löschungen und Abgleich (nur Admin)
import { bereich, frage, h, karte, knopf, melde, senden, tabelle } from '../kern.js';

const zeit = s => new Date(s * 1000).toLocaleString('de-DE', { dateStyle: 'medium', timeStyle: 'short' });
const ZAHLEN = [['vorhanden', 'Geprüfte Kopien'], ['wartet', 'Warten'], ['gesendet', 'Bestätigung steht aus'],
  ['abgelehnt', 'Von Paperless abgelehnt'], ['gesperrt', 'Nicht gesendet'], ['unklar', 'Unklar']];

// Auch für „Rechnungen an die Kanzlei“: Zustand in Worten und bei Bedarf ein Knopf
export const kopie = p => p ? h('div', { class: ['abgelehnt', 'gesperrt', 'unklar'].includes(p.zustand) || p.auffaellig
  ? 'rot' : 'leise' }, p.text) : h('div', { class: 'leise' }, 'Nicht an Paperless übergeben');

export const uebergabeKnopf = (p, url, neu) => (!p || ['abgelehnt', 'gesperrt'].includes(p.zustand))
  && knopf(p ? 'Erneut an Paperless' : 'An Paperless (Dokumentenarchiv)', async () => {
    if (!await frage('An Paperless übergeben?', 'Paperless bekommt den ganzen Inhalt der Datei, aber nicht den '
      + 'Namen des Falls oder der Datei.', 'Übergeben', 'haupt')) return;
    await senden(url);
    melde('Für die Übergabe an Paperless vorgemerkt');
    await neu();
  });

function abgleich(a) {
  if (!a) return 'Noch kein Abgleich.';
  if (a.fehler) return h('span', { class: 'rot' }, `Letzter Versuch am ${zeit(a.zeit)} fehlgeschlagen: ${a.fehler}`);
  return [`Letzter Abgleich am ${zeit(a.zeit)}: ${a.geprueft} Kopien geprüft, `,
    h('span', { class: a.auffaellig ? 'rot' : '' }, `${a.auffaellig} mit Abweichung`), ', ',
    h('span', { class: a.ohne_zuordnung ? 'rot' : '' }, `${a.ohne_zuordnung} Kopien ohne Zuordnung`), '.'];
}

export default function paperless({ lesen }) {
  return bereich(async neu => {
    const s = await lesen('/api/paperless/status');
    const umschalten = async () => {
      if (!await frage(s.aktiv ? 'Übergabe ausschalten?' : 'Übergabe einschalten?', s.aktiv
        ? 'Es wird nichts Neues mehr gesendet. Vorhandene Kopien bleiben in Paperless. Offene Löschungen laufen weiter.'
        : 'Jedes neue Dokument geht dann automatisch mit seinem ganzen Inhalt an Paperless auf diesem Server, auch '
          + 'E-Mail-Anhänge, beA-Nachrichten und Rechnungen an die Kanzlei. Auch Suchbegriffe gehen dorthin. Namen von '
          + 'Fällen und Dateien werden nicht übertragen. Vorhandene Dokumente übergibst du einzeln.',
      s.aktiv ? 'Ausschalten' : 'Einschalten', 'haupt')) return;
      await senden('/api/paperless/aktiv', { aktiv: !s.aktiv }, 'PUT');
      melde(s.aktiv ? 'Übergabe ausgeschaltet' : 'Übergabe eingeschaltet');
      await neu();
    };
    return karte('Paperless',
      h('p', { class: 'leise' }, 'Paperless bekommt eine Kopie. Das Original bleibt immer in FEE-Agent. Übergeben wird '
        + 'der ganze Inhalt der Dokumente.'),
      h('p', { role: 'status' }, 'Übergabe neuer Dokumente: ', s.aktiv
        ? h('span', { class: 'gruen' }, 'eingeschaltet') : 'ausgeschaltet',
      s.fehler && [' · ', h('span', { class: 'rot' }, s.fehler)]),
      s.angehalten && h('div', { class: 'warnung' }, h('p', {}, '⚠️ Diese Datenbank stammt aus einer Sicherung. Es wird '
        + 'weder gesendet noch gelöscht. Starte zuerst einen Abgleich. Mit „Fortsetzen“ laufen offene Löschungen '
        + 'wieder. Das Senden schaltest du danach getrennt ein. Bei einer Probe-Wiederherstellung nicht fortsetzen.'),
      knopf('Fortsetzen', async () => {
        if (!await frage('Wirklich fortsetzen?', 'FEE-Agent löscht dann in Paperless alle Kopien, für die ein '
          + 'Löschauftrag offen ist.', 'Fortsetzen')) return;
        await senden('/api/paperless/fortsetzen');
        await neu();
      }, 'gefahr')),
      h('div', { class: 'knoepfe' },
        knopf(s.aktiv ? 'Übergabe ausschalten' : 'Übergabe einschalten', umschalten, s.aktiv ? '' : 'haupt'),
        knopf('Verbindung testen', async () => {
          const r = await senden('/api/paperless/test');
          if (!r.ok) throw new Error(r.fehler);
          melde('Verbindung, Zugang und Feld „FEE-ID“ passen');
          await neu();
        }),
        knopf('Abgleich starten', async () => {
          await senden('/api/paperless/abgleich');
          await neu();
        }),
        knopf('Anzeige aktualisieren', neu)),
      h('h3', {}, 'Übergaben'),
      h('p', {}, ZAHLEN.map(([k, t]) => `${t}: ${s.zahlen[k]}`).join(' · ')),
      tabelle(['Fall', 'Datei', 'Stand'], s.probleme.map(p => [p.mandate || 'Rechnung an die Kanzlei',
        h('strong', {}, p.datei), kopie(p)]), 'Keine abgelehnten, gesperrten oder unklaren Übergaben.'),
      s.probleme_gesamt > s.probleme.length && h('p', { class: 'leise' },
        `Gezeigt werden ${s.probleme.length} von ${s.probleme_gesamt}.`),
      h('h3', {}, `Offene Löschungen (${s.loeschungen_offen})`),
      h('p', { class: 'leise' }, 'Eine Löschung gilt erst als erledigt, wenn Suche und Papierkorb leer sind und keine '
        + 'Aufgabe mehr läuft. FEE-Agent sieht nur Kopien, auf die sein Zugang zugreifen darf.'),
      tabelle(['Kennung', 'Seit', 'Grund'], s.loeschungen.map(l => [l.fee_id, zeit(l.erstellt),
        l.fehler || 'Noch nicht geprüft']), 'Keine offenen Löschungen.'),
      s.loeschungen_offen > s.loeschungen.length && h('p', { class: 'leise' },
        `Gezeigt werden ${s.loeschungen.length} von ${s.loeschungen_offen}.`),
      h('h3', {}, 'Abgleich'),
      h('p', {}, s.abgleich_laeuft ? 'Läuft … Das Ergebnis erscheint mit „Anzeige aktualisieren“.' : abgleich(s.abgleich)),
      h('p', { class: 'leise' }, 'Einmal am Tag automatisch. Der Abgleich löscht nichts. „Ohne Zuordnung“ kann nach '
        + 'dem Wiederherstellen einer älteren Sicherung vorkommen.'));
  });
}
