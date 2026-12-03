import { datenImText, h, karte, leer, meldeFehler, seitenkopf, tabelle } from '../kern.js';

const ZIEL = { Frist: 'fristen', Termin: 'fristen', Notiz: 'uebersicht', Kontakt: 'uebersicht',
  Aktenzeichen: 'uebersicht', 'MANDAT.md': 'uebersicht' };

// Der Server nennt Dateinamen; MANDAT.md ist die Akte des Falls
const fundort = d => (d === 'MANDAT.md' ? 'Akte' : Object.hasOwn(ZIEL, d) ? d : `Datei „${d}“`);

const zeigen = (treffer, leer) => tabelle(['Fall', 'Fundort', 'Text'], treffer.map(t => [
  h('a', { href: `#/fall/${encodeURIComponent(t.mandate)}/${ZIEL[t.datei] || 'dokumente'}` }, t.mandate),
  fundort(t.datei), datenImText(t.kontext)]), leer);

export default async function suche(ctx) {
  const q = ctx.teile[0] || '';
  const treffer = q.length >= 3 ? await ctx.lesen('/api/suche?q=' + encodeURIComponent(q)) : [];
  // Danach und getrennt, damit die eigenen Treffer nie auf Paperless warten
  const ergaenzung = h('div', { role: 'status' });
  if (q.length >= 3) {
    ctx.lesen('/api/suche/paperless?q=' + encodeURIComponent(q)).then(p => ergaenzung.replaceChildren(
      ...(p.hinweis ? [h('p', { class: 'warnung' }, p.hinweis)] : []),
      ...(p.treffer.length ? [karte('Weitere Treffer aus Paperless', zeigen(p.treffer, ''))] : [])), meldeFehler);
  }
  return h('div', {}, seitenkopf(q ? `Suche: ${q}` : 'Suche', 'Sucht in Dateien, Notizen, Fristen und Akten aller '
    + 'aktiven Fälle.'),
    q.length < 3 ? h('div', { class: 'karte' }, leer('🔍', 'Bitte geben Sie oben im Suchfeld mindestens 3 Zeichen ein und klicken Sie auf „Suchen“.'))
      : karte('', zeigen(treffer, leer('🔍', 'Keine Treffer in aktiven Fällen. Versuchen Sie ein anderes Wort.')),
        treffer.length >= 50 && h('p', { class: 'leise' }, 'Es gibt vielleicht weitere Treffer. Bitte genauer suchen.')),
    ergaenzung);
}
