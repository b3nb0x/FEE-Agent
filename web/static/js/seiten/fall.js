// Ein Fall. Adresse: #/fall/<Kurzname>/<Bereich>
import { feld, formular, h, istAdmin, melde, pfad, senden, STATUS } from '../kern.js';
import { gebietsliste } from './faelle.js';
import abrechnung from './fall/abrechnung.js';
import dokumente from './fall/dokumente.js';
import einwilligungen from './fall/einwilligungen.js';
import fristen from './fall/fristen.js';
import ki from './fall/ki.js';
import protokoll from './fall/protokoll.js';
import schriftverkehr from './fall/schriftverkehr.js';
import uebersicht from './fall/uebersicht.js';

const BEREICHE = {
  uebersicht: ['Übersicht', uebersicht],
  dokumente: ['Dateien', dokumente],
  fristen: ['Fristen', fristen],
  ki: ['KI-Analyse', ki],
  schriftverkehr: ['Schriftverkehr', schriftverkehr],
  einwilligungen: ['Einwilligungen', einwilligungen],
  abrechnung: ['Abrechnung', abrechnung],
  protokoll: ['Protokoll', protokoll, true],  // nur Admin
};

export default async function fall(ctx) {
  const slug = ctx.teile[0] || '';
  const bereiche = Object.entries(BEREICHE).filter(([, [, , nurAdmin]]) => !nurAdmin || istAdmin());
  const name = bereiche.some(([k]) => k === ctx.teile[1]) ? ctx.teile[1] : 'uebersicht';
  let meta;
  try { meta = await ctx.lesen(pfad('mandates', slug, 'meta')); }
  catch (e) {
    if (e.status !== 404) throw e;
    // Nie stattdessen einen anderen Fall öffnen
    throw new Error(`Der Fall „${slug}" ist nicht vorhanden oder archiviert.`);
  }
  const url = (...teile) => pfad('mandates', slug, ...teile);
  const inhalt = await BEREICHE[name][1]({ ...ctx, slug, url, meta });
  const titel = h('h1', {}, meta.anzeigename || slug);
  const stammdaten = istAdmin() && h('details', {}, h('summary', {}, 'Stammdaten bearbeiten'),
    formular({}, async d => {
      const neu = await senden(url('meta'), d);
      if (ctx.aktiv()) titel.textContent = neu.anzeigename || slug;
      melde('Stammdaten gespeichert');
    }, h('div', { class: 'zeile' },
      feld('Name', 'anzeigename', { value: meta.anzeigename, maxlength: 100 }),
      feld('Rechtsgebiet', 'rechtsgebiet', { value: meta.rechtsgebiet, maxlength: 50, list: 'rechtsgebiete' }),
      feld('Aktenzeichen', 'aktenzeichen', { value: meta.aktenzeichen, maxlength: 50 }),
      feld('Status', 'status', { optionen: STATUS, value: meta.status || 'laufend' }),
      h('button', { type: 'submit' }, 'Speichern')), gebietsliste()));
  return h('div', {}, titel,
    h('div', { class: 'leise' }, [slug, meta.rechtsgebiet, meta.aktenzeichen && `Az. ${meta.aktenzeichen}`]
      .filter(Boolean).join(' · ')),
    stammdaten,
    h('nav', { class: 'reiter', 'aria-label': 'Bereiche des Falls' }, bereiche.map(([k, [text]]) =>
      h('a', { href: `#/fall/${encodeURIComponent(slug)}/${k}`, 'aria-current': k === name && 'page' }, text))),
    inhalt);
}
