// Ein Fall. Adresse: #/fall/<Kurzname>/<Bereich>
import { feld, formular, h, istAdmin, knopf, melde, pfad, senden, STATUS, statusMarke } from '../kern.js';
import { archivieren, gebietsliste } from './faelle.js';
import abrechnung from './fall/abrechnung.js';
import dokumente from './fall/dokumente.js';
import einwilligungen from './fall/einwilligungen.js';
import fristen from './fall/fristen.js';
import ki from './fall/ki.js';
import protokoll from './fall/protokoll.js';
import schriftverkehr from './fall/schriftverkehr.js';
import uebersicht from './fall/uebersicht.js';
import zusammenhaenge from './fall/zusammenhaenge.js';

// Adresse → [Reiter, Seite, nur Admin, Symbol, wozu der Bereich da ist]
const BEREICHE = {
  uebersicht: ['Übersicht', uebersicht, false, '📋', 'Akte, Kontakte und Notizen zu diesem Fall.'],
  dokumente: ['Dateien', dokumente, false, '📂', 'Alle Schreiben, Scans und E-Mails dieses Falls, nach Ordnern sortiert.'],
  fristen: ['Fristen', fristen, false, '⏰', 'Fristen und Termine dieses Falls. Erkannte Fristen bitte immer mit dem Original vergleichen.'],
  zusammenhaenge: ['Zusammenhänge', zusammenhaenge, false, '🕸️', 'Was die Dokumente dieses Falls verbindet: '
    + 'gemeinsame Normen, Daten, Beträge, Aktenzeichen und Beteiligte. Automatisch erkannt, bitte am Original prüfen.'],
  ki: ['KI-Analyse', ki, false, '🤖', 'Die KI fasst den Fall zusammen und beantwortet Fragen. Ergebnisse sind Vorschläge.'],
  schriftverkehr: ['Schriftverkehr', schriftverkehr, false, '✉️', 'Nachrichten über das beA und Diktate.'],
  einwilligungen: ['Einwilligungen', einwilligungen, false, '✍️', 'Unterschriften des Mandanten, z. B. Einwilligungen und Empfangsbestätigungen.'],
  abrechnung: ['Abrechnung', abrechnung, false, '💶', 'Zeiten erfassen und Rechnungen schreiben.'],
  protokoll: ['Protokoll', protokoll, true, '📜', 'Wer hat wann was in diesem Fall geändert.'],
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
    throw Object.assign(new Error(`Der Fall „${slug}" ist nicht vorhanden oder archiviert.`), { fallFehlt: true });
  }
  const url = (...teile) => pfad('mandates', slug, ...teile);
  const inhalt = await BEREICHE[name][1]({ ...ctx, slug, url, meta });
  const titel = h('span', {}, meta.anzeigename || slug);
  let marke = statusMarke(meta.status);
  const stammdaten = istAdmin() && h('details', {}, h('summary', {}, 'Stammdaten bearbeiten'),
    formular({}, async d => {
      const neu = await senden(url('meta'), d);
      if (ctx.aktiv()) {
        titel.textContent = neu.anzeigename || slug;
        marke.replaceWith(marke = statusMarke(neu.status));
      }
      melde('Stammdaten gespeichert');
    }, h('div', { class: 'zeile' },
      feld('Name', 'anzeigename', { value: meta.anzeigename, maxlength: 100 }),
      feld('Rechtsgebiet', 'rechtsgebiet', { value: meta.rechtsgebiet, maxlength: 50, list: 'rechtsgebiete' }),
      feld('Aktenzeichen', 'aktenzeichen', { value: meta.aktenzeichen, maxlength: 50 }),
      feld('Status', 'status', { optionen: STATUS, value: meta.status || 'laufend' }),
      h('button', { type: 'submit' }, 'Speichern')), gebietsliste()));
  return h('div', { 'data-titel': `${meta.anzeigename || slug} – ${BEREICHE[name][0]}` },
    h('div', { class: 'fallkopf' }, h('h1', {}, titel), marke,
      istAdmin() && knopf('Fall ins Archiv verschieben …', () => archivieren(
        { slug, anzeigename: titel.textContent }, () => { location.hash = '#/faelle'; }), 'rechts'),
      h('p', { class: 'leise' }, [meta.aktenzeichen && `Az. ${meta.aktenzeichen}`, meta.rechtsgebiet || 'Ohne Rechtsgebiet',
        `Kurzname ${slug}`].filter(Boolean).join(' · '))),
    stammdaten,
    h('nav', { class: 'reiter', 'aria-label': 'Bereiche des Falls' }, bereiche.map(([k, [text, , , symbol]]) =>
      h('a', { href: `#/fall/${encodeURIComponent(slug)}/${k}`, 'aria-current': k === name && 'page' },
        h('span', { 'aria-hidden': 'true' }, symbol, ' '), text))),
    h('p', { class: 'erklaerung' }, BEREICHE[name][4]),
    inhalt);
}
