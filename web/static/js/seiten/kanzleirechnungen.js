// Rechnungen an die Kanzlei, ohne Fall (nur Admin)
import { bereich, datum, feld, formular, h, karte, knopf, kosit, melde, pfad, seitenkopf, senden, tabelle } from '../kern.js';
import { kopie, uebergabeKnopf } from './paperless.js';

export default async function kanzleirechnungen({ lesen }) {
  const liste = await bereich(async neu => karte('Gespeicherte Rechnungen',
    tabelle(['Datei', 'Hinzugefügt', 'Größe', 'E-Rechnung', ''], (await lesen('/api/kanzleirechnungen')).map(r => [
      [h('strong', {}, r.name), kopie(r.paperless)],
      datum(r.datum), r.bytes === null ? h('span', { class: 'rot' }, 'Datei fehlt') : `${Math.ceil(r.bytes / 1024)} KB`,
      /\.xml$/i.test(r.name) ? kosit(r.kosit) : '',
      r.bytes !== null && h('div', { class: 'knoepfe' },
        h('a', { class: 'knopf', href: pfad('kanzleirechnungen', r.name), download: r.name,
          'aria-label': `${r.name} herunterladen` }, 'Herunterladen'),
        uebergabeKnopf(r.paperless, pfad('kanzleirechnungen', r.name, 'paperless'), neu))]),
    'Noch keine Rechnungen.'),
    h('p', {}, knopf('Liste aktualisieren', neu))));
  return h('div', {}, seitenkopf('Rechnungen an die Kanzlei', 'Eingangsrechnungen der Kanzlei selbst (Miete, '
    + 'Software, Büromaterial), getrennt von den Fällen.'),
    h('p', { class: 'warnung' }, 'Aufbewahrung bitte mit der Steuerberatung klären. FEE-Agent löscht hier nichts. '
      + 'XML-Rechnungen prüft der KoSIT-Validator auf Form und Regeln der XRechnung, nicht auf steuerliche '
      + 'Richtigkeit. Abgelehnte Rechnungen bleiben als Beleg gespeichert.'),
    karte('Rechnung hinzufügen',
      h('p', { class: 'leise' }, 'PDF, XML oder Scan, höchstens 50 MB. Nur Admins sehen diesen Bereich. Die Dateien '
        + 'gehören zu keinem Fall und gehen nie an eine KI. Ist die Übergabe eingeschaltet, bekommt Paperless eine Kopie.'),
      formular({ class: 'zeile' }, async (_, form) => {
        const { name, kosit: k } = await senden('/api/kanzleirechnungen', new FormData(form));
        form.reset();
        melde(k?.status === 'abgelehnt' ? `„${name}“ gespeichert, aber als E-Rechnung abgelehnt` : `„${name}“ gespeichert`,
          k?.status === 'abgelehnt');
        liste.querySelector('section > p:last-child button')?.click();
      }, feld('Datei', 'file', { type: 'file', required: true }),
      h('button', { type: 'submit', class: 'haupt' }, 'Speichern'))),
    liste);
}
