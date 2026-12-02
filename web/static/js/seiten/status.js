// Zustand auf einen Blick, ohne Namen von Fällen oder Dateien (nur Admin)
import { bereich, datum, h, karte, knopf, seitenkopf, tabelle } from '../kern.js';

const zeit = s => new Date(s * 1000).toLocaleString('de-DE', { dateStyle: 'medium', timeStyle: 'short' });
const gb = b => (b / 1024 ** 3).toLocaleString('de-DE', { maximumFractionDigits: 1 });
const gut = text => h('span', { class: 'gruen' }, text);
const schlecht = text => h('span', { class: 'rot' }, text);
const ZAHLEN = [['wartet', 'Warten auf die Übergabe'], ['gesendet', 'Bestätigung steht aus'], ['unklar', 'Unklar'],
  ['abgelehnt', 'Von Paperless abgelehnt'], ['gesperrt', 'Nicht gesendet']];

function alter(jetzt, s) {
  const stunden = Math.floor((jetzt - s) / 3600);
  const text = stunden < 0 ? 'liegt in der Zukunft, bitte die Uhr prüfen' : stunden < 1 ? 'vor weniger als 1 Stunde'
    : stunden < 48 ? `vor ${stunden} ${stunden === 1 ? 'Stunde' : 'Stunden'}` : `vor ${Math.floor(stunden / 24)} Tagen`;
  return `${zeit(s)} (${text})`;
}

function letzterLauf(l) {
  if (!l) return 'Noch keiner';
  return l.status === 'ok' ? gut(`Erfolgreich am ${zeit(l.beendet)}`)
    : schlecht(`Fehlgeschlagen am ${zeit(l.beendet)}: ${l.fehler}`);
}

// Gesamtsicherung (docker/sichern.sh, offline-kopie.sh): rot nach 2 Tagen, Offline-Kopie nach 7
function gesamt(jetzt, g) {
  if (!g.zeit) return [['Letzte Gesamtsicherung', g.fehler ? schlecht(`Keine gelungen, Fehler am ${zeit(g.fehler)}`) : 'Keine bekannt']];
  const zeilen = [['Letzte Gesamtsicherung', (jetzt - g.zeit > 2 * 86400 ? schlecht : gut)(alter(jetzt, g.zeit))]];
  if (g.fehler > g.zeit) zeilen.push(['Letzter Lauf', schlecht(`Mit Fehler am ${zeit(g.fehler)}, bitte das Protokoll prüfen`)]);
  zeilen.push(['Letzte Offline-Kopie', !g.offline ? schlecht('Keine bekannt, bitte docker/offline-kopie.sh')
    : jetzt - g.offline > 7 * 86400 ? schlecht(`${alter(jetzt, g.offline)}, bitte eine neue anlegen`) : gut(alter(jetzt, g.offline))]);
  return zeilen;
}

// Offene Einrichtungsschritte; verschwinden, sobald erledigt
export const offen = liste => liste.length > 0 && h('section', { class: 'karte warnung' }, h('h2', {}, 'Was fehlt noch?'),
  h('ul', {}, liste.map(o => h('li', {}, o.text, ' ', o.wo.startsWith('#/')
    ? h('a', { href: o.wo }, o.wo === '#/verwaltung' ? 'Zur Verwaltung' : 'Zur Seite') : h('span', { class: 'leise' }, `Anleitung: ${o.wo}`)))));

export default async function status({ lesen }) {
  return h('div', {}, seitenkopf('Status', 'Läuft alles? Hier sehen Sie, ob Sicherungen, Paperless und KI '
    + 'funktionieren. Rot heißt: bitte kümmern.'), await bereich(async neu => {
    const s = await lesen('/api/status');
    const p = s.paperless;
    const teil = (titel, zeilen) => karte(titel, tabelle(['Bereich', 'Stand'], zeilen));
    return h('div', {},
      h('p', { role: 'status' }, `Stand: ${zeit(s.zeit)} `, knopf('Aktualisieren', neu)),
      offen(s.offen),
      teil('FEE-Agent', [
        ['Programm', gut(`läuft, Version ${s.version}`)],
        ['Datenbank', s.datenbank ? gut('lesbar') : schlecht('nicht lesbar')],
        ...s.speicher.map(o => ['Freier Speicher', `${gb(o.frei)} von ${gb(o.gesamt)} GB`]),
        ['E-Rechnungs-Prüfung (KoSIT)', s.kosit ? gut(`verfügbar: ${s.kosit.validator}, ${s.kosit.konfiguration}`)
          : 'nicht verfügbar, E-Rechnungen bleiben ungeprüft'],
        ['Lokale KI', !s.ki_lokal ? 'nicht eingerichtet' : s.ki_lokal.erreichbar ? gut(`erreichbar, ${s.ki_lokal.modell}`)
          : schlecht(`nicht erreichbar (${s.ki_lokal.modell}): Profil ki-lokal aus, Modell fehlt oder lädt noch`)]]),
      teil('Sicherungen', [
        ['Automatische FEE-Sicherung', s.sicherung.aktiv ? gut('eingeschaltet') : 'ausgeschaltet'],
        ['Letzter automatischer Lauf', letzterLauf(s.sicherung.letzte)],
        ['Letzte erfolgreiche automatische', s.sicherung.erfolg ? alter(s.zeit, s.sicherung.erfolg) : 'Keine bekannt'],
        ['Letzte FEE-Sicherung von Hand', s.sicherung.von_hand ? datum(s.sicherung.von_hand) : 'Keine bekannt'],
        ...gesamt(s.zeit, s.gesamtsicherung)]),
      teil('Paperless', [
        ['Verbindung', p.stoerung ? schlecht(p.stoerung) : gut('erreichbar')],
        ['Übergabe neuer Dokumente', p.angehalten ? schlecht('nach einer Wiederherstellung angehalten')
          : p.aktiv ? gut('eingeschaltet') : 'ausgeschaltet'],
        ...ZAHLEN.map(([k, text]) => [text, String(p.zahlen[k])]),
        ['Offene Löschaufträge', String(p.loeschungen_offen)]]));
  }));
}
