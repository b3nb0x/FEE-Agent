// Texte für Unterschriften anlegen und freigeben (nur Admin)
import { bereich, datum, dialog, entwuerfe, feld, formular, frage, h, karte, knopf, melde, senden, tabelle,
  werte } from '../kern.js';
import { ARTEN } from './fall/einwilligungen.js';

const ENTWURF = '#unterschrifttext';  // „#" kommt in Kurznamen nicht vor
const artName = art => Object.fromEntries(ARTEN)[art] || art;
const volltext = text => h('pre', { tabindex: 0, role: 'region', 'aria-label': 'Text' }, text);

export default async function unterschrifttexte({ lesen }) {
  let liste = async () => {};
  const entwurf = entwuerfe.get(ENTWURF) || {};
  const merken = () => entwuerfe.set(ENTWURF, werte(form));
  const form = formular({ oninput: merken }, async d => {
    const { id } = await senden('/api/unterschrift-texte', { art: d.art, titel: d.titel, text: d.text });
    melde(`Text ${id} gespeichert`);
    if (JSON.stringify(werte(form)) === JSON.stringify(d)) {  // sonst wurde weitergeschrieben
      entwuerfe.delete(ENTWURF);
      form.elements.titel.value = form.elements.text.value = '';
    }
    await liste();
  },
  feld('Art', 'art', { optionen: ARTEN, value: entwurf.art ?? ARTEN[0][0] }),
  feld('Titel', 'titel', { required: true, maxlength: 100, value: entwurf.titel ?? '' }),
  feld('Text (bei Einwilligungen nur ein Zweck je Text)', 'text', { art: 'textarea', rows: 12, required: true,
    maxlength: 50000, value: entwurf.text ?? '' }),
  h('div', { class: 'knoepfe' }, h('button', { type: 'submit' }, 'Als neuen Text speichern'),
    knopf('Vorlage laden', async () => {
      const el = form.elements;
      if (el.text.value && !await frage('Text ersetzen?', 'Der Text im Feld geht verloren.', 'Ersetzen')) return;
      el.text.value = (await lesen('/api/unterschrift-texte')).vorlagen[el.art.value];
      merken();
    })));

  const texte = await bereich(async neu => {
    liste = neu;
    const { texte: alle } = await lesen('/api/unterschrift-texte');
    const freigeben = async t => {
      const r = await dialog(`Text ${t.id} freigeben`, [
        h('p', {}, `${artName(t.art)}: ${t.titel}`), volltext(t.text),
        h('div', { class: 'warnung' }, 'FEE-Agent prüft den Text nicht rechtlich.'),
        feld('Dieser Text wurde rechtlich geprüft.', 'geprueft', { type: 'checkbox', required: true })],
      { ok: 'Freigeben' });
      if (!r) return;
      await senden(`/api/unterschrift-texte/${t.id}/freigeben`, { geprueft: r.geprueft });
      await neu();
    };
    const deaktivieren = async t => {
      if (!await frage('Text deaktivieren?', 'Offene Codes zu diesem Text enden. Vorhandene Unterschriften bleiben '
        + 'erhalten. Zum erneuten Verwenden muss er neu gespeichert und freigegeben werden.', 'Deaktivieren')) return;
      await senden(`/api/unterschrift-texte/${t.id}/deaktivieren`);
      await neu();
    };
    return tabelle(['Text', 'Art', 'Stand', ''], alle.map(t => [
      h('strong', {}, `${t.titel} (Nr. ${t.id})`), artName(t.art),
      t.deaktiviert_am ? `Deaktiviert am ${datum(t.deaktiviert_am)}`
        : t.freigegeben_am ? h('span', { class: 'gruen' }, `Freigegeben am ${datum(t.freigegeben_am)}`) : 'Entwurf',
      h('div', { class: 'knoepfe' },
        knopf('Ansehen', () => dialog(`${t.titel} (Nr. ${t.id})`, volltext(t.text), { ok: 'Schließen' })),
        !t.freigegeben_am && knopf('Freigeben', () => freigeben(t)),
        t.freigegeben_am && !t.deaktiviert_am && knopf('Deaktivieren', () => deaktivieren(t), 'gefahr'))]),
    'Noch keine Texte.');
  });
  return karte('Texte für Unterschriften',
    h('p', { class: 'leise' }, 'Vorlagen für Einwilligungen enthalten nur Platzhalter. Jeder Text braucht eine rechtliche '
      + 'Prüfung, und alle [[ ]] müssen ersetzt sein. Gespeicherte Texte ändern sich nie. Der Hinweis für '
      + 'Online-Anfragen deckt vielleicht nicht das ganze Mandat ab.'),
    texte, form);
}
