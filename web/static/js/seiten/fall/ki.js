// KI-Analyse. Nur hier werden Analysen gestartet, immer durch einen Klick.
import { bereich, datum, feld, formular, frage, h, karte, knopf, melde, meldeFehler, senden,
  tabelle } from '../../kern.js';

const SCHRITTE = [['analyse', 'Analyse'], ['planung', 'Planung'], ['recherche', 'Recherche'],
  ['pruefung', 'Prüfung'], ['darstellung', 'Darstellung']];
const STAND = { wartet: 'Wartet', laeuft: 'Läuft', fertig: 'Fertig', fehler: 'Fehler', abgebrochen: 'Abgebrochen' };
const aktivIst = a => a.status === 'wartet' || a.status === 'laeuft';

export default async function ki({ slug, url, lesen, signal }) {
  const anzeige = h('div');
  const weg = (...t) => url('analysen', ...t);
  let gewaehlt = 0;  // nur die zuletzt geöffnete Analyse darf die Anzeige ändern

  async function zeige(id) {
    const wahl = ++gewaehlt;
    for (;;) {
      const a = await lesen(weg(id));
      if (wahl !== gewaehlt) return;
      anzeige.replaceChildren(ansicht(a));
      if (!aktivIst(a)) { await liste.neu(); return; }
      await new Promise((ok, nein) => {
        const t = setTimeout(ok, 2000);
        signal.addEventListener('abort', () => { clearTimeout(t); nein(signal.reason); }, { once: true });
      });
      if (wahl !== gewaehlt) return;
    }
  }
  const verfolge = id => { zeige(id).catch(meldeFehler); };

  function ansicht(a) {
    const fertig = new Set(a.phasen.map(p => p.name));
    const dran = aktivIst(a) && SCHRITTE.find(([k]) => !fertig.has(k))?.[0];
    return karte(`Analyse vom ${datum(a.erstellt)}`,
      h('p', {}, h('strong', {}, a.frage)),
      h('p', { class: 'leise' }, `${a.modell} · ${a.nutzer}`),
      h('ol', { 'aria-label': 'Fortschritt', role: 'list' }, SCHRITTE.map(([k, name]) => h('li', {},
        fertig.has(k) ? h('span', { class: 'gruen' }, `${name}: fertig`)
          : k === dran ? `${name}: ${a.status === 'wartet' ? 'wartet auf eine andere Analyse' : 'läuft …'}`
            : h('span', { class: 'leise' }, name)))),
      a.fehler && h('p', { class: 'rot' }, a.fehler),
      a.status === 'abgebrochen' && h('p', { class: 'rot' }, 'Abgebrochen'),
      aktivIst(a) && knopf('Analyse abbrechen', async () => {
        if (!await frage('Analyse abbrechen', 'Bereits gesendete Daten lassen sich nicht zurückholen.',
          'Abbrechen')) return;
        await senden(weg(a.id, 'abbrechen'));
        verfolge(a.id);
      }, 'gefahr'),
      a.ergebnis && [h('div', { class: 'warnung' }, 'KI-Ergebnis. Fundstellen, Fristen und Schlussfolgerungen selbst prüfen.'),
        h('pre', { tabindex: 0 }, a.ergebnis)],
      a.phasen.map(p => h('details', {},
        h('summary', {}, 'Zwischenergebnis: ' + (Object.fromEntries(SCHRITTE)[p.name] || p.name)),
        h('pre', { tabindex: 0 }, p.output))));
  }

  const liste = { neu: async () => {} };
  const listeEl = await bereich(async neu => {
    liste.neu = neu;
    const alle = await lesen(weg());
    liste.laufend = alle.find(aktivIst);
    return karte('Bisherige Analysen', tabelle(['Datum', 'Frage', 'Status', ''], alle.map(a => [
      datum(a.erstellt), a.frage.slice(0, 150), STAND[a.status] || a.status,
      knopf('Öffnen', () => verfolge(a.id))]), 'Noch keine Analysen.'));
  });

  const { extern } = await lesen('/api/settings');
  const start = formular({}, async (d, form) => {
    // Direkt vor dem Start neu prüfen: Das Modell kann inzwischen geändert sein
    const cfg = await lesen('/api/settings');
    if (cfg.extern !== false && !await frage('Daten an ein Cloud-Modell senden?',
      `Inhalte aus „${slug}" gehen an ${new URL(cfg.endpoint).hostname}.\nNur fortfahren, wenn `
      + 'Verschwiegenheitspflicht und Datenschutz geklärt sind.', 'Senden und analysieren')) return;
    const { id } = await senden(weg(), { frage: d.frage, extern_ok: cfg.extern !== false });
    form.reset();
    melde('Analyse gestartet');
    await liste.neu();
    verfolge(id);
  }, feld('Frage oder Auftrag', 'frage', { art: 'textarea', required: true, maxlength: 20000 }),
  h('p', {}, h('button', { type: 'submit', class: 'haupt' }, 'Analyse starten')));

  const wissen = h('details', { class: 'karte', ontoggle: async e => {
    if (!e.target.open || e.target.dataset.geladen) return;
    e.target.dataset.geladen = '1';
    try {
      const [g, m] = await Promise.all([lesen(url('graph')), lesen(url('memory'))]);
      e.target.append(
        ...[['Normen', 'normen'], ['Daten', 'daten'], ['Beträge', 'betraege'], ['Aktenzeichen', 'aktenzeichen']]
          .map(([t, k]) => h('p', {}, h('strong', {}, t + ': '), (g.nodes[k] || []).join(', ') || '–')),
        h('p', {}, h('strong', {}, 'Gedächtnis:')),
        h('ul', {}, m.slice(-25).map(x => h('li', {}, `[${x.typ}] ${x.inhalt}`))));
    } catch (f) { delete e.target.dataset.geladen; meldeFehler(f); }
  } }, h('summary', {}, 'Was die KI zusätzlich aus dem Fall weiß'));

  if (liste.laufend) verfolge(liste.laufend.id);
  return h('div', {}, karte('Neue Analyse',
    extern !== false && h('div', { class: 'warnung' }, '⚠️ Ein Cloud-Modell ist eingestellt. Analysen übertragen '
      + 'Fallinhalte an den Anbieter. Vor jedem Start wird nachgefragt.'),
    h('p', { class: 'leise' }, 'Die Analyse läuft im Hintergrund weiter, auch wenn du die Seite verlässt. '
      + 'Das Ergebnis wird im Fall gespeichert.'), start), anzeige, listeEl, wissen);
}
