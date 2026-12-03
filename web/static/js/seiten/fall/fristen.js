import { bereich, datum, dialog, feld, formular, frage, h, karte, knopf, melde, pfad, rest, senden,
  tabelle } from '../../kern.js';

// § 193 BGB: nur Hinweis, das gespeicherte (frühere) Datum bleibt
export const hinweis193 = f => f.hinweis_193 && !f.erledigt
  && h('div', { class: 'warnung' }, h('abbr', { title: 'Fällt das Fristende auf einen Samstag, Sonntag oder '
    + 'Feiertag, endet die Frist erst am nächsten Werktag.' }, '§ 193 BGB'), ': ', f.hinweis_193.text);

// Bundesland für Feiertage und was FEE-Agent nicht rechnen kann
export async function ortHinweis(lesen) {
  const o = await lesen('/api/fristen/ort');
  return o.hinweis && h('p', { class: o.bundesland ? 'leise' : 'warnung' }, o.hinweis);
}

export async function fristBearbeiten(f) {
  const datumFeld = feld('Datum', 'datum', { type: 'date', value: f.datum, required: true });
  const n = f.hinweis_193;
  return await dialog('Frist bearbeiten', [
    datumFeld,
    n && h('div', { class: 'warnung' }, n.text, ' ',
      knopf(`${datum(n.datum)} übernehmen`, () => { datumFeld.querySelector('input').value = n.datum; })),
    feld('Text', 'text', { art: 'textarea', value: f.text, maxlength: 500, required: true }),
    h('p', { class: 'leise' }, 'Erkannte Fristen („auto:") mit dem Original vergleichen. Im Portal erscheinen '
      + 'sie erst, wenn „auto:" am Anfang entfernt ist. Eine zugehörige Vorfrist wird mitgeändert.')],
  { pruefe: d => senden(pfad('mandates', f.mandate, 'fristen', f.id), d, 'PUT') });
}

let mitErledigten = false;

const fristenliste = ({ url, lesen }) => bereich(async neu => {
  const alle = await lesen(url('fristen'));
  return karte('Fristen',
    formular({ class: 'zeile' }, async d => {
      await senden(url('fristen'), { datum: d.datum, text: d.text, vorfrist_tage: d.vorfrist ? 7 : 0 });
      melde('Frist eingetragen');
      await neu();
    }, feld('Datum', 'datum', { type: 'date', required: true }),
    feld('Frist', 'text', { required: true, maxlength: 500 }),
    feld('Vorfrist 7 Tage', 'vorfrist', { type: 'checkbox', checked: true }),
    h('button', { type: 'submit', class: 'haupt' }, 'Eintragen')),
    feld('Erledigte anzeigen', 'erledigte', { type: 'checkbox', checked: mitErledigten,
      onchange: async e => { mitErledigten = e.target.checked; await neu(); } }),
    tabelle(['Datum', 'Frist', ''], alle.filter(f => mitErledigten || !f.erledigt).map(f => [
      h('span', { class: f.ueberfaellig && !f.erledigt && 'rot' },
        datum(f.datum), h('br'), f.erledigt ? 'erledigt' : rest(f.datum)),
      [f.text, f.text.startsWith('auto:') && h('div', { class: 'rot' }, '⚠️ Ungeprüft: mit dem Original vergleichen'),
        hinweis193(f)],
      h('div', { class: 'knoepfe' }, f.erledigt
        ? knopf('Wieder öffnen', async () => {
          await senden(url('fristen', f.id, 'oeffnen'));
          melde('Frist wieder geöffnet');
          await neu();
        }, '', f.text)
        : [knopf('Bearbeiten', async () => { if (await fristBearbeiten(f)) await neu(); }, '', f.text),
          knopf('Erledigt', async () => {
            if (!await frage('Frist erledigt?', `${datum(f.datum)}: ${f.text}`, 'Erledigt', 'haupt')) return;
            await senden(url('fristen', f.id, 'erledigt'));
            melde('Frist als erledigt vermerkt');
            await neu();
          }, '', f.text)])]), 'Keine offenen Fristen. Das ersetzt keine eigene Fristenkontrolle.'));
});

// Ohne slug: Termine ohne Zuordnung anlegen, alle anzeigen
export const termine = ({ slug = '', lesen }) => bereich(async neu => karte('Termine',
  formular({ class: 'zeile' }, async d => {
    await senden('/api/termine', { ...d, mandate: slug });
    melde('Termin eingetragen');
    await neu();
  }, feld('Datum', 'datum', { type: 'date', required: true }),
  feld('Uhrzeit (optional)', 'uhrzeit', { type: 'time' }),
  feld('Titel', 'titel', { required: true, maxlength: 200 }),
  h('button', { type: 'submit' }, 'Eintragen')),
  tabelle(['Datum', 'Titel', ''], (await lesen('/api/termine?mandate=' + encodeURIComponent(slug))).map(t => [
    [datum(t.datum), t.uhrzeit && ` ${t.uhrzeit}`],
    [t.titel, !slug && t.mandate && h('div', { class: 'leise' }, t.mandate)],
    knopf('Löschen', async () => {
      if (!await frage('Termin löschen', `${datum(t.datum)}: ${t.titel}`, 'Löschen')) return;
      await senden(pfad('termine', t.id), undefined, 'DELETE');
      melde('Termin gelöscht');
      await neu();
    }, 'gefahr', t.titel)]), 'Keine Termine.')));

export default async function fristen(ctx) {
  return h('div', {}, await Promise.all([ortHinweis(ctx.lesen), fristenliste(ctx), termine(ctx)]));
}
