// Startseite: was heute wichtig ist. Nur lesen (/api/heute), jede Kachel führt zur passenden Seite.
import { datum, euro, h, istAdmin, karte, knopf, leer, plus, rest, seitenkopf, statusMarke, tabelle,
  zustand } from '../kern.js';
import { anlegen } from './faelle.js';
import { offen } from './status.js';

const kachel = (href, symbol, zahl, text, klasse) => h('a', { class: `kachel ${klasse || ''}`, href },
  h('span', { class: 'kachel-symbol', 'aria-hidden': 'true' }, symbol),
  h('span', { class: 'kachel-zahl' }, String(zahl)), h('span', { class: 'kachel-text' }, text));

const gruss = () => {
  const s = new Date().getHours();
  return s < 11 ? 'Guten Morgen' : s < 18 ? 'Guten Tag' : 'Guten Abend';
};

export default async function heute(ctx) {
  const d = await ctx.lesen('/api/heute');
  const fall = (slug, bereich = '') => `#/fall/${encodeURIComponent(slug)}${bereich && '/' + bereich}`;
  const ueber = d.fristen.filter(f => f.ueberfaellig).length;
  const mitRechnung = [...new Set(d.rechnungen.map(r => r.mandate))];
  const summe = d.rechnungen.reduce((s, r) => s + r.brutto, 0);

  // „Was fehlt noch?“ von der Statusseite, nur für Admins; lädt nach, damit die Seite nicht wartet
  const einrichtung = h('div');
  if (istAdmin()) ctx.lesen('/api/status').then(s => einrichtung.replaceChildren(offen(s.offen) || ''), () => {});

  const kacheln = h('div', { class: 'kacheln' },
    kachel('#/fristen', '⏰', d.fristen.length, ueber ? `Fristen in den nächsten 7 Tagen, davon ${ueber} überfällig`
      : 'Fristen in den nächsten 7 Tagen', ueber > 0 && 'dringend'),
    kachel('#/faelle', '📥', d.dateien_neu, 'Neue Dateien in den letzten 7 Tagen'),
    kachel(mitRechnung.length === 1 ? fall(mitRechnung[0], 'abrechnung') : '#/faelle', '💶', d.rechnungen.length,
      d.rechnungen.length ? `Offene Rechnungen über ${euro(summe)}` : 'Offene Rechnungen'),
    d.ungeprueft > 0 && kachel('#/fristen', '🔍', d.ungeprueft, 'Automatisch erkannte Fristen noch prüfen',
      'hinweis'));

  const fristen = karte('Fristen in den nächsten 7 Tagen', tabelle(['Datum', 'Fall', 'Frist'], d.fristen.map(f => [
    h('span', { class: f.ueberfaellig && 'rot' }, datum(f.datum), h('br'), rest(f.datum)),
    h('a', { href: fall(f.mandate, 'fristen') }, f.anzeigename),
    [f.text, f.text.startsWith('auto:') && h('div', { class: 'rot' }, '⚠️ Ungeprüft: mit dem Original vergleichen')]]),
  leer('✅', 'In den nächsten 7 Tagen steht keine Frist an.', h('a', { href: '#/fristen' }, 'Alle Fristen ansehen'))));

  const zuletzt = karte('Zuletzt bearbeitete Fälle', d.zuletzt.length
    ? h('ul', { class: 'fallliste' }, d.zuletzt.map(f => h('li', { class: 'fallkarte' },
      h('div', { class: 'fall-name' }, h('a', { href: fall(f.slug) }, f.anzeigename), statusMarke(f.status)),
      h('div', { class: 'leise' }, `Zuletzt geändert am ${datum(f.zuletzt.slice(0, 10))}`))))
    : leer('📁', 'Noch keine Fälle. Legen Sie den ersten Fall an.', knopf(plus('Neuer Fall'), anlegen, 'haupt')),
  d.zuletzt.length > 0 && h('p', {}, h('a', { href: '#/faelle' }, 'Alle Fälle ansehen')));

  const tag = new Date().toLocaleDateString('de-DE', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' });
  return h('div', {},
    seitenkopf('Heute', `${gruss()}, ${zustand.nutzer.user}! Heute ist ${tag}. Hier sehen Sie auf einen Blick, `
      + 'was ansteht. Klicken Sie auf eine Kachel, um mehr zu sehen.'),
    einrichtung, kacheln, fristen, zuletzt);
}
