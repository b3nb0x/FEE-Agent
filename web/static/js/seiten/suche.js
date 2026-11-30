import { h, karte, tabelle } from '../kern.js';

const ZIEL = { Frist: 'fristen', Termin: 'fristen', Notiz: 'uebersicht', Kontakt: 'uebersicht',
  Aktenzeichen: 'uebersicht', 'MANDAT.md': 'uebersicht' };

export default async function suche(ctx) {
  const q = ctx.teile[0] || '';
  const treffer = q.length >= 3 ? await ctx.lesen('/api/suche?q=' + encodeURIComponent(q)) : [];
  return h('div', {}, h('h1', {}, q ? `Suche: ${q}` : 'Suche'),
    q.length < 3 ? h('p', { class: 'karte' }, 'Bitte oben mindestens 3 Zeichen eingeben.')
      : karte('', tabelle(['Fall', 'Fundort', 'Text'], treffer.map(t => [
        h('a', { href: `#/fall/${encodeURIComponent(t.mandate)}/${ZIEL[t.datei] || 'dokumente'}` }, t.mandate),
        t.datei, t.kontext]), 'Keine Treffer in aktiven Fällen.'),
      treffer.length >= 50 && h('p', { class: 'leise' }, 'Es gibt vielleicht weitere Treffer. Bitte genauer suchen.')));
}
