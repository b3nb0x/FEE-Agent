// RVG-Rechner und Vorlagen
import { bereich, dialog, euro, feld, formular, frage, h, istAdmin, karte, knopf, seitenkopf, senden, tabelle } from '../kern.js';

const SAETZE = [['1.3', 'Geschäftsgebühr, Nr. 2300 VV (1,3; Rahmen 0,5–2,5)'],
  [' 1.3', 'Verfahrensgebühr 1. Instanz, Nr. 3100 VV (1,3)'], ['1.2', 'Terminsgebühr 1. Instanz, Nr. 3104 VV (1,2)'],
  ['1.5', 'Einigungsgebühr, Nr. 1000 VV (1,5)'], ['1.0', 'Einigungsgebühr bei anhängigem Verfahren, Nr. 1003 VV (1,0)'],
  ['1.6', 'Verfahrensgebühr Revision, Nr. 3206 VV (1,6)'],
  ['2.3', 'Verfahrensgebühr Revision (BGH-Anwalt), Nr. 3208 VV (2,3)']];

// "10.000,50", "10000,50", "10000.50" und "10.000" eindeutig lesen, sonst null
export function zahl(text) {
  const t = text.replace(/[\s€]/g, '');
  if (/^\d{1,3}(\.\d{3})+(,\d{1,2})?$/.test(t) || /^\d+(,\d{1,2})?$/.test(t)) {
    return Number(t.replace(/\./g, '').replace(',', '.'));
  }
  return /^\d+\.\d{1,2}$/.test(t) ? Number(t) : null;
}

function rvg() {
  const ergebnis = h('p', { role: 'status' });
  return karte('RVG-Rechner',
    h('p', { class: 'leise' }, '§ 13 RVG, Stand 2025. Ohne Auslagen und Anrechnung. Bei älteren Aufträgen § 60 RVG prüfen.'),
    formular({}, async d => {
      ergebnis.textContent = '';
      const wert = zahl(d.wert);
      if (!wert) throw new Error('Bitte den Gegenstandswert so eingeben: 10.000 oder 10.000,50');
      const r = await senden('/api/rvg', { streitwert: wert, satz: Number(d.satz), ust: d.ust });
      ergebnis.textContent = `${euro(wert)}: einfache Gebühr ${euro(r.stufe)} × ${r.satz.toLocaleString('de-DE')} = `
        + euro(r.betrag) + (d.ust ? `, mit 19 % USt. ${euro(r.betrag_inkl_ust)}` : '');
    }, h('div', { class: 'zeile' },
      feld('Gegenstandswert in €', 'wert', { required: true, inputmode: 'decimal', placeholder: '10.000' }),
      feld('Gebühr', 'satz', { optionen: SAETZE }),
      feld('mit 19 % USt.', 'ust', { type: 'checkbox' }),
      h('button', { type: 'submit', class: 'haupt' }, 'Berechnen'))), ergebnis);
}

const vorlagen = ({ lesen }) => bereich(async neu => {
  const bearbeiten = async v => {
    const ok = await dialog(v ? 'Vorlage bearbeiten' : 'Neue Vorlage', [
      feld('Name', 'name', { value: v?.name, required: true, maxlength: 100, readonly: !!v }),
      feld('Text', 'text', { art: 'textarea', value: v?.text, required: true, maxlength: 5000, rows: 12 })],
    { pruefe: d => senden('/api/vorlagen', d) });
    if (ok) await neu();
  };
  return karte('Schriftsatz-Vorlagen',
    tabelle(['Name', 'Anfang', ''], (await lesen('/api/vorlagen')).map(v => [
      h('strong', {}, v.name), v.text.slice(0, 120),
      istAdmin() ? h('div', { class: 'knoepfe' }, knopf('Bearbeiten', () => bearbeiten(v), '', v.name),
        knopf('Löschen', async () => {
          if (!await frage('Vorlage löschen', `„${v.name}" endgültig löschen?`, 'Löschen')) return;
          await senden('/api/vorlagen/' + encodeURIComponent(v.name), undefined, 'DELETE');
          await neu();
        }, 'gefahr', v.name)) : '']), 'Noch keine Vorlagen.'),
    istAdmin() && h('p', {}, knopf('Neue Vorlage', () => bearbeiten())));
});

export default async function werkzeuge(ctx) {
  return h('div', {}, seitenkopf('Werkzeuge', 'Hilfsmittel für alle Fälle: Gebühren nach dem RVG ausrechnen und '
    + 'Textvorlagen für Schriftsätze.'), rvg(), await vorlagen(ctx));
}
