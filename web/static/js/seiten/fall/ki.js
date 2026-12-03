// KI-Analyse. Analysen starten nur hier, die KI-Fristsuche unter Dateien; immer durch einen Klick.
import { bereich, datum, dialog, feld, formular, frage, h, istAdmin, karte, knopf, melde, meldeFehler,
  senden, tabelle } from '../../kern.js';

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
      a.auftrag !== 'fristen' && h('ol', { 'aria-label': 'Fortschritt', role: 'list' }, SCHRITTE.map(([k, name]) => h('li', {},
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
        h('pre', { tabindex: 0, role: 'region', 'aria-label': 'KI-Ergebnis' }, a.ergebnis)],
      a.phasen.map(p => h('details', {},
        h('summary', {}, 'Zwischenergebnis: ' + (Object.fromEntries(SCHRITTE)[p.name] || p.name)),
        h('pre', { tabindex: 0, role: 'region', 'aria-label': 'Zwischenergebnis' }, p.output))));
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

  let fragetext = '';  // bleibt erhalten, wenn sich die Freigabe ändert

  const ziele = await bereich(async neu => {
    const st = await lesen(url('ki-freigabe'));
    const { lokal, cloud } = st.ziele;
    const ort = z => [z.host, z.modell && `Modell ${z.modell}`].filter(Boolean).join(', ');
    // Nach einem Fehler den aktuellen Stand zeigen, z. B. nach einem Widerruf
    const mitStand = async aktion => {
      try { return await aktion(); }
      catch (e) { await neu(); throw e; }
    };

    const auswahl = [
      !lokal.grund && ['lokal', `Lokal (${ort(lokal)})`],
      // Cloud nie ohne bewusste Auswahl
      lokal.grund && st.aktiv && ['', 'Bitte wählen …'],
      st.aktiv && ['cloud', `Cloud (${ort(st)})`],
    ].filter(Boolean);
    const start = auswahl.length ? formular({}, async d => mitStand(async () => {
      // Direkt vor dem Start neu prüfen: Freigabe und Modell können geändert sein
      const jetzt = await lesen(url('ki-freigabe'));
      const wolke = d.ziel === 'cloud';
      if (wolke && !jetzt.aktiv) throw new Error('Die Cloud-Freigabe gilt nicht mehr. Es wurde nichts gesendet.');
      if (wolke && !await frage('Daten an ein Cloud-Modell senden?',
        `Inhalte aus „${slug}" gehen an ${ort(jetzt)}.\nNur fortfahren, wenn `
        + 'Verschwiegenheitspflicht und Datenschutz geklärt sind.', 'Senden und analysieren')) return;
      const { id } = await senden(weg(), { frage: d.frage, ziel: d.ziel, extern_ok: wolke,
        freigabe_id: wolke ? jetzt.id : null });  // gilt nur für das gerade bestätigte Ziel
      fragetext = '';
      await neu();
      melde('Analyse gestartet');
      await liste.neu();
      verfolge(id);
    }),
    feld('Frage oder Auftrag', 'frage', { art: 'textarea', required: true, maxlength: 20000, value: fragetext,
      oninput: e => { fragetext = e.target.value; } }),
    feld('KI-Modell', 'ziel', { optionen: auswahl, required: true }),
    h('p', {}, h('button', { type: 'submit', class: 'haupt' }, 'Analyse starten')))
      : h('div', { class: 'warnung' }, h('strong', {}, 'In diesem Fall ist zurzeit keine KI-Analyse möglich.'),
        h('ul', {}, h('li', {}, `Lokal: ${lokal.grund}`),
          h('li', {}, `Cloud: ${cloud.grund || 'Dieser Fall ist nicht freigegeben. Das kann nur ein Admin ändern.'}`)));

    const erteilen = () => mitStand(async () => {
      const r = await dialog('Cloud-KI für diesen Fall freigeben', [
        h('p', {}, st.entwurf),
        feld('Fundstelle der Klärung, z. B. Aktenvermerk mit Datum (10 bis 500 Zeichen)', 'nachweis',
          { required: true, minlength: 10, maxlength: 500 }),
        feld('Ich bestätige den Text oben.', 'bestaetigt', { type: 'checkbox', required: true })],
      { ok: 'Freigeben' });
      if (!r) return;
      await senden(url('ki-freigabe'), { endpoint: st.endpoint, modell: cloud.modell,
        bestaetigt: r.bestaetigt, nachweis: r.nachweis });
      melde('Cloud-KI für diesen Fall freigegeben');
      await neu();
    });
    const widerrufen = () => mitStand(async () => {
      if (!await frage('Freigabe widerrufen', 'Wartende und laufende Cloud-Analysen dieses Falls werden '
        + 'abgebrochen, spätere Antworten verworfen. Eine schon gesendete Anfrage und bereits übermittelte Daten '
        + 'lassen sich nicht zurückholen.', 'Widerrufen')) return;
      await senden(url('ki-freigabe'), undefined, 'DELETE');
      melde('Freigabe widerrufen');
      await neu();
      await liste.neu();
    });
    const stand = f => f.widerrufen_am
      ? `Widerrufen ${datum(f.widerrufen_am)} von ${f.widerrufen_von}: ${f.grund}`
      : f.id === st.id ? h('span', { class: 'gruen' }, 'Aktiv')
        : h('span', { class: 'rot' }, 'Passt nicht mehr zu den Einstellungen');
    const offen = istAdmin() && st.verlauf.some(f => !f.widerrufen_am);

    return h('div', {},
      karte('Neue Analyse', h('p', { class: 'leise' }, 'Die Analyse läuft im Hintergrund weiter, auch wenn Sie die '
        + 'Seite verlassen. Das Ergebnis wird im Fall gespeichert.'), start),
      karte('Cloud-KI in diesem Fall',
        h('p', { role: 'status' }, st.aktiv ? [h('span', { class: 'gruen' }, 'Freigegeben: '), ort(st)]
          : [h('span', { class: 'rot' }, 'Nicht freigegeben. '), cloud.grund || `Eingerichtet: ${ort(cloud)}`]),
        st.aktiv && h('p', {}, st.text),
        istAdmin() && h('div', { class: 'knoepfe' },
          !st.aktiv && !cloud.grund && knopf('Cloud-KI freigeben', erteilen),
          offen && knopf('Freigabe widerrufen', widerrufen, 'gefahr')),
        istAdmin() && h('details', {}, h('summary', {}, 'Verlauf der Freigaben'),
          tabelle(['Erteilt', 'Ziel', 'Fundstelle', 'Stand'], st.verlauf.map(f => [
            `${datum(f.erteilt_am)} von ${f.erteilt_von}`, ort(f), f.nachweis, stand(f)]),
          'Noch keine Freigaben.'))));
  });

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
  return h('div', {}, ziele, anzeige, listeEl, wissen);
}
