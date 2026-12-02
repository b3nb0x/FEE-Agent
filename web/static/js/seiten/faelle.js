// Fallübersicht, nach Rechtsgebiet gruppiert
import { loeschDialog } from './archiv.js';
import { datum, dialog, feld, frage, h, istAdmin, knopf, leer, melde, menue, pfad, RECHTSGEBIETE, rest,
  seitenkopf, senden, STATUS, statusMarke } from '../kern.js';

const filter = { text: '', status: '' };  // bleibt beim Zurückkehren erhalten
const zu = new Set();                     // eingeklappte Gruppen

export const gebietsliste = () =>
  h('datalist', { id: 'rechtsgebiete' }, RECHTSGEBIETE.map(g => h('option', { value: g })));

export const kurzname = name => name.toLowerCase().replace(/ä/g, 'ae').replace(/ö/g, 'oe')
  .replace(/ü/g, 'ue').replace(/ß/g, 'ss').replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 80);

export async function anlegen() {
  let slug;
  const ok = await dialog('Neuer Fall', [
    feld('Name, z. B. Mustermann ./. Vermieter', 'anzeigename', { required: true, maxlength: 100,
      oninput: e => {
        const k = e.target.form.elements.slug;
        if (!k.dataset.eigen) k.value = kurzname(e.target.value);
      } }),
    feld('Rechtsgebiet', 'rechtsgebiet', { maxlength: 50, list: 'rechtsgebiete' }), gebietsliste(),
    feld('Kurzname (Ordnername, später nicht änderbar)', 'slug', { required: true, maxlength: 80,
      pattern: '[A-Za-z0-9_\\-]+', title: 'Buchstaben ohne Umlaute, Ziffern, - und _',
      oninput: e => { e.target.dataset.eigen = '1'; } }),
  ], { ok: 'Anlegen', pruefe: async d => { ({ slug } = await senden('/api/mandates', d)); } });
  if (ok) location.hash = '#/fall/' + encodeURIComponent(slug);
}

async function archivieren(m, ctx) {
  if (!await frage('Fall archivieren', `„${m.anzeigename}" ins Archiv verschieben?\n`
    + 'Er lässt sich dort wiederherstellen.', 'Archivieren')) return;
  try { await senden(pfad('mandates', m.slug), undefined, 'DELETE'); }
  catch (e) {
    if (e.status !== 409 || !/offene Frist/.test(e.message)) throw e;
    if (!await frage('Offene Fristen', `⚠️ ${e.message}.\nSie bleiben in der Wiedervorlage.`,
      'Trotzdem archivieren')) return;
    await senden(pfad('mandates', m.slug) + '?trotzdem=true', undefined, 'DELETE');
  }
  melde(`„${m.anzeigename}" archiviert`);
  ctx.neu();
}

const zeile = (m, ctx) => h('li', { class: 'fallkarte' },
  h('div', { class: 'fall-name' }, h('a', { href: '#/fall/' + encodeURIComponent(m.slug) }, m.anzeigename),
    statusMarke(m.status)),
  h('div', { class: 'leise' }, [m.aktenzeichen && `Az. ${m.aktenzeichen}`, `Kurzname ${m.slug}`].filter(Boolean).join(' · ')),
  h('div', { class: 'fall-fakten' },
    m.naechste_frist ? h('span', { class: rest(m.naechste_frist).includes('überfällig') ? 'rot' : '' },
      h('span', { 'aria-hidden': 'true' }, '⏰ '), `Nächste Frist ${datum(m.naechste_frist)} (${rest(m.naechste_frist)})`)
      : h('span', { class: 'leise' }, h('span', { 'aria-hidden': 'true' }, '⏰ '), 'Keine offene Frist'),
    h('span', { class: 'leise' }, h('span', { 'aria-hidden': 'true' }, '📄 '),
      `${m.dokumente} ${m.dokumente === 1 ? 'Datei' : 'Dateien'} · ${m.fristen_offen} offene ${m.fristen_offen === 1 ? 'Frist' : 'Fristen'}`)),
  istAdmin() && menue(`Weitere Aktionen für „${m.anzeigename}"`,
    knopf('Ins Archiv verschieben …', () => archivieren(m, ctx)),
    knopf('Endgültig löschen …', async () => {
      const zusatz = m.fristen_offen ? [h('p', { class: 'rot' }, `⚠️ Der Fall hat ${m.fristen_offen} offene `
        + `${m.fristen_offen === 1 ? 'Frist' : 'Fristen'}. Sie werden mitgelöscht.`)] : [];
      if (await loeschDialog({ slug: m.slug, richtwert: `${new Date().getFullYear() + 7}-01-01` },
        pfad('mandates', m.slug, 'loeschen'), zusatz)) ctx.neu();
    }, 'gefahr')));

export default async function faelle(ctx) {
  const alle = await ctx.lesen('/api/mandates');
  const liste = h('div');
  const zeige = () => {
    const q = filter.text.trim().toLowerCase();
    const gruppen = Map.groupBy
      ? Map.groupBy(alle.filter(passt), m => m.rechtsgebiet || '')
      : alle.filter(passt).reduce((g, m) => g.set(m.rechtsgebiet || '',
        [...(g.get(m.rechtsgebiet || '') || []), m]), new Map());
    function passt(m) {
      return (!filter.status || m.status === filter.status)
        && [m.slug, m.anzeigename, m.aktenzeichen, m.rechtsgebiet].join(' ').toLowerCase().includes(q);
    }
    const namen = [...gruppen.keys()].sort((a, b) => !a - !b || a.localeCompare(b, 'de'));
    liste.replaceChildren(...namen.map(g => h('details', { class: 'karte offen', open: !zu.has(g),
      ontoggle: e => (e.target.open ? zu.delete(g) : zu.add(g)) },
    h('summary', {}, `${g || 'Ohne Rechtsgebiet'} (${gruppen.get(g).length})`),
    h('ul', { class: 'fallliste' }, gruppen.get(g).map(m => zeile(m, ctx))))));
    if (!namen.length) liste.replaceChildren(h('div', { class: 'karte' }, alle.length
      ? leer('🔎', 'Kein Fall passt zum Filter. Ändern Sie den Suchbegriff oder wählen Sie Status „Alle“.')
      : leer('📁', 'Noch keine Fälle. Klicken Sie oben auf „Neuer Fall“, um den ersten anzulegen.')));
  };
  zeige();
  return h('div', {},
    seitenkopf('Fälle', 'Alle laufenden Mandate, sortiert nach Rechtsgebiet. Klicken Sie auf einen Fall, um seine '
      + 'Dateien, Fristen und Abrechnung zu sehen.', knopf('+ Neuer Fall', anlegen, 'haupt gross')),
    h('div', { class: 'zeile' },
      feld('Filtern nach Name, Aktenzeichen oder Rechtsgebiet', 'filter', { type: 'search',
        value: filter.text, oninput: e => { filter.text = e.target.value; zeige(); } }),
      feld('Status', 'status', { optionen: [['', 'Alle'], ...STATUS], value: filter.status,
        onchange: e => { filter.status = e.target.value; zeige(); } })),
    liste);
}
