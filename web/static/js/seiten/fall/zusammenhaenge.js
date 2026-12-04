// Zusammenhänge: Was verbindet die Dokumente eines Falls? Vom Begriff zu den Dokumenten und zurück.
import { fokusUeberschrift, h, karte, knopf, tabelle } from '../../kern.js';

const ARTEN = { Norm: 'Norm', Datum: 'Datum', Betrag: 'Betrag', Az: 'Aktenzeichen', Beteiligte: 'Beteiligte' };
const teile = nach => [nach.slice(0, nach.indexOf(':')), nach.slice(nach.indexOf(':') + 1)];

export default async function zusammenhaenge({ slug, url, lesen }) {
  const g = await lesen(url('graph'));
  if (!g.nodes.dokumente.length) {
    return karte('Zusammenhänge', h('p', { class: 'leise' }, 'Noch keine Dokumente mit erkanntem Text. ',
      h('a', { href: `#/fall/${encodeURIComponent(slug)}/dokumente` }, 'Dateien hochladen')));
  }
  const jeBegriff = new Map(), jeDokument = new Map();  // Begriff → Kanten, Dokument → Kanten
  const dazu = (m, schluessel, wert) => { if (!m.has(schluessel)) m.set(schluessel, []); m.get(schluessel).push(wert); };
  for (const k of g.edges) {
    dazu(jeBegriff, k.nach, k);
    dazu(jeDokument, k.von, k);
  }
  const begriffe = [...jeBegriff].sort((a, b) => b[1].length - a[1].length || a[0].localeCompare(b[0], 'de'));
  const name = nach => { const [art, wert] = teile(nach); return `${ARTEN[art] || art} ${wert}`; };

  const einzelheit = h('div');
  // Der gedrückte Knopf kann in der ersetzten Karte liegen: Fokus auf die neue Überschrift
  const zeige = k => { einzelheit.replaceChildren(k); fokusUeberschrift(k); };
  const stelle = k => (k.stelle ? `… ${k.stelle} …` : '–');
  const begriffKnopf = nach => knopf(name(nach), () => zeigeBegriff(nach));
  const dokumentKnopf = d => knopf(d, () => zeigeDokument(d));

  function zeigeBegriff(nach) {
    zeige(karte(`${name(nach)} – steht in ${jeBegriff.get(nach).length} Dokument(en)`,
      tabelle(['Dokument', 'Fundstelle'], jeBegriff.get(nach).map(k => [dokumentKnopf(k.von), stelle(k)]))));
  }

  function zeigeDokument(d) {
    const kanten = jeDokument.get(d) || [];
    const verwandt = new Map();  // anderes Dokument → gemeinsame Begriffe
    for (const k of kanten) {
      for (const x of jeBegriff.get(k.nach)) {
        if (x.von !== d) dazu(verwandt, x.von, k.nach);
      }
    }
    zeige(karte(`Dokument „${d}"`,
      h('h3', {}, 'Verbunden mit'),
      tabelle(['Dokument', 'Gemeinsam'], [...verwandt].sort((a, b) => b[1].length - a[1].length)
        .map(([x, gemeinsam]) => [dokumentKnopf(x), h('div', { class: 'knoepfe' }, gemeinsam.map(begriffKnopf))]),
      'Dieses Dokument teilt keinen erkannten Begriff mit einem anderen.'),
      h('h3', {}, 'Darin erkannt'),
      tabelle(['Begriff', 'Fundstelle'], kanten.map(k => [begriffKnopf(k.nach), stelle(k)]),
        'In diesem Dokument wurde nichts erkannt.')));
  }

  const suche = h('input', { type: 'search', 'aria-label': 'Begriffe filtern', placeholder: 'Filtern, z. B. § 626 oder Name' });
  const alle = h('input', { type: 'checkbox' });
  const liste = h('div');
  const fuelle = () => {
    const q = suche.value.trim().toLowerCase();
    const treffer = begriffe.filter(([nach, k]) => (alle.checked || q || k.length > 1) && name(nach).toLowerCase().includes(q));
    liste.replaceChildren(...[tabelle(['Art', 'Begriff', 'Dokumente'],
      // shortcut: höchstens 200 Zeilen, bei großen Akten hilft der Filter
      treffer.slice(0, 200).map(([nach, k]) => [ARTEN[teile(nach)[0]],
        knopf(teile(nach)[1], () => zeigeBegriff(nach), '', ARTEN[teile(nach)[0]]), String(k.length)]),
      q || alle.checked ? 'Kein Begriff passt.' : 'Kein Begriff steht in mehr als einem Dokument.'),
    treffer.length > 200 && h('p', { class: 'leise' }, `${treffer.length - 200} weitere – bitte filtern.`)].filter(Boolean));
  };
  suche.addEventListener('input', fuelle);
  alle.addEventListener('change', fuelle);
  fuelle();

  return h('div', {},
    karte('Was die Dokumente verbindet',
      h('div', { class: 'zeile' }, h('label', {}, 'Filter', suche),
        h('label', {}, alle, ' auch Begriffe aus nur einem Dokument')),
      liste),
    karte('Dokumente', h('div', { class: 'knoepfe' }, g.nodes.dokumente.map(dokumentKnopf))),
    einzelheit);
}
