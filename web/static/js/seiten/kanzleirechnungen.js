// Rechnungen an die Kanzlei, ohne Fall (nur Admin)
import { bereich, datum, feld, formular, h, karte, knopf, melde, pfad, senden, tabelle } from '../kern.js';
import { kopie, uebergabeKnopf } from './paperless.js';

export default async function kanzleirechnungen({ lesen }) {
  const liste = await bereich(async neu => karte('Gespeicherte Rechnungen',
    tabelle(['Datei', 'Hinzugefügt', 'Größe', ''], (await lesen('/api/kanzleirechnungen')).map(r => [
      [h('strong', {}, r.name), kopie(r.paperless)],
      datum(r.datum), r.bytes === null ? h('span', { class: 'rot' }, 'Datei fehlt') : `${Math.ceil(r.bytes / 1024)} KB`,
      r.bytes !== null && h('div', { class: 'knoepfe' },
        h('a', { class: 'knopf', href: pfad('kanzleirechnungen', r.name), download: r.name,
          'aria-label': `${r.name} herunterladen` }, 'Herunterladen'),
        uebergabeKnopf(r.paperless, pfad('kanzleirechnungen', r.name, 'paperless'), neu))]),
    'Noch keine Rechnungen.'),
    h('p', {}, knopf('Liste aktualisieren', neu))));
  return h('div', {}, h('h1', {}, 'Rechnungen an die Kanzlei'),
    h('p', { class: 'warnung' }, 'Aufbewahrung bitte mit der Steuerberatung klären. FEE-Agent löscht hier nichts '
      + 'und prüft die Rechnungen nicht.'),
    karte('Rechnung hinzufügen',
      h('p', { class: 'leise' }, 'PDF, XML oder Scan, höchstens 50 MB. Nur Admins sehen diesen Bereich. Die Dateien '
        + 'gehören zu keinem Fall und gehen nie an eine KI. Ist die Übergabe eingeschaltet, bekommt Paperless eine Kopie.'),
      formular({ class: 'zeile' }, async (_, form) => {
        const { name } = await senden('/api/kanzleirechnungen', new FormData(form));
        form.reset();
        melde(`„${name}“ gespeichert`);
        liste.querySelector('section > p:last-child button')?.click();
      }, feld('Datei', 'file', { type: 'file', required: true }),
      h('button', { type: 'submit', class: 'haupt' }, 'Speichern'))),
    liste);
}
