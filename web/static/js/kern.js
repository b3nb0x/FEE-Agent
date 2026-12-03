// Grundbausteine: Elemente, Serverzugriff, Meldungen, Dialoge, Formate.
// Sicherheit: Elemente nur mit h(). Texte werden nie als HTML gelesen.

export function h(tag, eig = {}, ...kinder) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(eig)) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'value' || k === 'checked') continue;  // erst nach den Kindern (select)
    else el.setAttribute(k, v === true ? '' : v);
  }
  el.append(...kinder.flat(Infinity).filter(x => x !== null && x !== undefined && x !== false));
  if ('value' in eig && eig.value !== undefined && eig.value !== null) el.value = eig.value;
  if ('checked' in eig) el.checked = !!eig.checked;
  return el;
}

// ---------------------------------------------------------------- Server

export const zustand = { nutzer: null, abgemeldet: () => {} };
// Zuletzt fokussiertes Element: Verschwindet es beim Neuaufbau, bekommt die Überschrift den Fokus
let letzterFokus = null;
document.addEventListener('focusin', e => { letzterFokus = e.target; });
export const fokusFrei = () => !document.activeElement || document.activeElement === document.body;
export const istAdmin = () => zustand.nutzer?.role === 'admin';
export const pfad = (...teile) => '/api/' + teile.map(encodeURIComponent).join('/');

async function anfrage(url, opt = {}) {
  let r;
  try { r = await fetch(url, opt); }
  catch (e) {
    if (e.name === 'AbortError') throw e;
    throw new Error('Der Server ist nicht erreichbar.');
  }
  const j = await r.json().catch(() => null);
  opt.signal?.throwIfAborted();
  if (r.status === 401 && !url.endsWith('/login')) {
    zustand.abgemeldet();
    throw new DOMException('abgemeldet', 'AbortError');
  }
  if (!r.ok) {
    const grund = j?.fehler || j?.detail;
    const fehler = new Error(typeof grund === 'string' ? grund
      : r.status === 422 ? 'Bitte die Eingaben prüfen.' : `Das hat nicht geklappt (Fehler ${r.status}). Bitte erneut versuchen.`);
    fehler.status = r.status;
    throw fehler;
  }
  return j;
}

// Lesen gehört immer zu einer Ansicht und wird beim Verlassen abgebrochen.
export const lesen = (url, signal) => anfrage(url, { signal });

// Schreiben läuft immer zu Ende, auch wenn die Ansicht inzwischen gewechselt hat.
export const senden = (url, daten, method = 'POST') => anfrage(url, {
  method,
  ...(daten instanceof FormData ? { body: daten }
    : daten === undefined ? {}
    : { body: JSON.stringify(daten), headers: { 'Content-Type': 'application/json' } }),
});

// ---------------------------------------------------------------- Meldungen

// Fehler bleiben stehen, bis sie geschlossen werden. aktion = [Beschriftung, Funktion], z. B. „Rückgängig“.
// imDialog: false für Meldungen aus dem Hintergrund (Upload), die nicht zum offenen Dialog gehören
export function melde(text, fehler = false, { aktion, bleibt = fehler, imDialog = true } = {}) {
  // Ein modaler Dialog verdeckt die Meldungen: Fehler dann im Dialog zeigen
  const offen = fehler && imDialog && [...document.querySelectorAll('dialog[open]')].at(-1);
  if (offen) {
    offen.querySelector('.dialogfehler')?.remove();
    offen.querySelector('h2').after(h('p', { class: 'dialogfehler', role: 'alert' }, text));
    return;
  }
  const weg = () => {
    if (el.contains(document.activeElement)) document.getElementById('inhalt').focus({ preventScroll: true });
    el.remove();
  };
  const el = h('div', { class: 'meldung' + (fehler ? ' fehler' : ''), role: fehler && 'alert' },
    h('span', { class: 'meldung-text' }, text),
    aktion && knopf(aktion[0], async () => { weg(); await aktion[1](); }),
    h('button', { type: 'button', class: 'zu', 'aria-label': 'Meldung schließen', onclick: weg },
      h('span', { 'aria-hidden': 'true' }, '✕')));
  document.getElementById('meldungen').append(el);
  if (bleibt) return;
  // Nicht verschwinden, solange die Maus darauf steht oder ein Knopf darin den Fokus hat
  let uhr;
  const start = () => { clearTimeout(uhr); uhr = setTimeout(() => el.remove(), aktion ? 30000 : 5000); };
  const halt = () => clearTimeout(uhr);
  for (const [an, aus] of [['mouseenter', 'mouseleave'], ['focusin', 'focusout']]) {
    el.addEventListener(an, halt);
    el.addEventListener(aus, start);
  }
  start();
}

export function meldeFehler(e) {
  if (e.name !== 'AbortError') melde(e.message || 'Das hat nicht geklappt. Bitte erneut versuchen.', true);
}

// Knopf mit Doppelklick-Schutz und Fehlermeldung. bezug unterscheidet gleichlautende Knöpfe für Vorlesehilfen.
export function knopf(text, aktion, klasse = '', bezug) {
  const b = h('button', { type: 'button', class: klasse, 'aria-label': bezug && `${text}: ${bezug}`, onclick: async () => {
    b.disabled = true;
    try { await aktion(); } catch (e) { meldeFehler(e); } finally {
      b.disabled = false;
      // Gesperrt konnte er den Fokus vom Dialog nicht zurückbekommen
      if (document.activeElement === document.body && b.isConnected) b.focus();
    }
  } }, text);
  return b;
}

// Formular: aktion(daten, form). Nur benannte Felder, Haken als true/false.
export function formular(eig, aktion, ...kinder) {
  const form = h('form', { ...eig, onsubmit: async e => {
    e.preventDefault();
    const b = form.querySelector('[type=submit]');
    if (b?.disabled) return;
    if (b) b.disabled = true;
    form.querySelector('.dialogfehler')?.remove();
    try { await aktion(werte(form), form); } catch (f) {
      meldeFehler(f);
      // Im Dialog: Der gesperrte Knopf hat den Fokus verloren, zurück ins erste Feld
      if (form.closest('dialog') && !form.querySelector('input:focus, select:focus, textarea:focus')) {
        form.querySelector('input:not([type=hidden]), select, textarea')?.focus();
      }
    }
    finally { if (b) b.disabled = false; }
  } }, ...kinder);
  return form;
}

export const werte = form => Object.fromEntries([...form.elements].filter(x => x.name)
  .map(x => [x.name, x.type === 'checkbox' ? x.checked : x.value]));

export function feld(text, name, eig = {}) {
  const { art = 'input', optionen, ...rest } = eig;
  const el = optionen
    ? h('select', { name, ...rest }, optionen.map(([wert, t]) => h('option', { value: wert }, t)))
    : h(art, { name, ...rest });
  if (optionen && rest.value !== undefined) el.value = rest.value;
  return rest.type === 'checkbox' ? h('label', { class: 'haken' }, el, text) : h('label', {}, text, el);
}

// ---------------------------------------------------------------- Dialoge

// Liefert die Feldwerte oder null. Mit pruefe(daten) bleibt der Dialog bei Fehlern offen.
export function dialog(titel, inhalt, { ok = 'Speichern', klasse = 'haupt', pruefe } = {}) {
  return new Promise(fertig => {
    let ergebnis = null;
    const form = formular({}, async daten => {
      if (pruefe) await pruefe(daten);
      ergebnis = daten;
      d.close();
    }, h('h2', { id: 'dialog-titel' }, titel), inhalt,
    h('div', { class: 'knoepfe' }, h('button', { type: 'submit', class: klasse }, ok),
      h('button', { type: 'button', autofocus: klasse === 'gefahr', onclick: () => d.close() }, 'Abbrechen')));
    const d = h('dialog', { 'aria-labelledby': 'dialog-titel',
      onclose: () => { d.remove(); fertig(ergebnis); } }, form);
    document.body.append(d);
    d.showModal();
  });
}

export const frage = async (titel, text, ok = 'Ja', klasse = 'gefahr') =>
  await dialog(titel, h('p', {}, text), { ok, klasse }) !== null;

export const dialogeSchliessen = () =>
  document.querySelectorAll('dialog[open]').forEach(d => d.close());

// ---------------------------------------------------------------- Formate

const zwei = n => String(n).padStart(2, '0');
export function heute() {  // Ortszeit; toISOString() liefert nachts das falsche Datum
  const d = new Date();
  return `${d.getFullYear()}-${zwei(d.getMonth() + 1)}-${zwei(d.getDate())}`;
}
export const datum = d => /^\d{4}-\d{2}-\d{2}/.test(d || '')
  ? d.slice(0, 10).split('-').reverse().join('.') + d.slice(10) : d || '–';
// Daten in gespeicherten Texten (Protokoll, Suche) deutsch anzeigen
export const datenImText = t => t.replace(/\b(\d{4})-(\d{2})-(\d{2})\b/g, '$3.$2.$1');
export function rest(d) {
  const n = Math.round((Date.parse(d) - Date.parse(heute())) / 86400000);
  return n < 0 ? `${-n} ${n === -1 ? 'Tag' : 'Tage'} überfällig` : n === 0 ? 'heute' : n === 1 ? 'morgen' : `in ${n} Tagen`;
}
export const euro = x => Number(x).toLocaleString('de-DE', { style: 'currency', currency: 'EUR' });

export function tabelle(koepfe, zeilen, leer) {
  if (!zeilen.length) return typeof leer === 'string' ? h('p', { class: 'leise' }, leer) : leer;
  return h('table', { class: 'karten' },
    koepfe.some(Boolean) && h('thead', {}, h('tr', {}, koepfe.map(k => h('th', { scope: 'col' }, k)))),
    // data-label: Auf dem Handy steht der Spaltenkopf vor jedem Wert (app.css)
    h('tbody', {}, zeilen.map(z => h('tr', {}, z.map((zelle, i) => h('td', { 'data-label': koepfe[i] || '' }, zelle))))));
}

export const karte = (titel, ...inhalt) =>
  h('section', { class: 'karte' }, titel && h('h2', {}, titel), ...inhalt);

// Seitentitel, ein Satz „Wozu ist das da?“ und höchstens eine Hauptaktion
export const seitenkopf = (titel, erklaerung, ...aktionen) => h('div', { class: 'seitenkopf' },
  h('div', {}, h('h1', {}, titel), erklaerung && h('p', { class: 'erklaerung' }, erklaerung)),
  aktionen.some(Boolean) && h('div', { class: 'knoepfe' }, aktionen));

// Leerer Zustand: Symbol, was das heißt und was man als Nächstes tut
export const leer = (symbol, text, ...aktion) => h('div', { class: 'leer' },
  h('span', { class: 'leer-symbol', 'aria-hidden': 'true' }, symbol), h('p', {}, text), aktion);

// „+ Neuer Fall“: Das Pluszeichen ist nur Zierde
export const plus = text => [h('span', { 'aria-hidden': 'true' }, '+ '), text];

// Menü „Mehr“ für seltene Aktionen. details ist nativ per Tastatur bedienbar; Esc, Klick daneben und
// Weitergehen mit Tab schließen. beschriftung = worauf sich die Aktionen beziehen.
export function menue(beschriftung, ...eintraege) {
  const zu = () => { m.open = false; m.firstChild.focus(); };
  const m = h('details', { class: 'menue',
    ontoggle: () => m.open && document.querySelectorAll('details.menue[open]')
      .forEach(x => { if (x !== m) x.open = false; }),
    onkeydown: e => { if (e.key === 'Escape' && m.open) zu(); },
    // Nur mit Ziel: Safari fokussiert Knöpfe beim Klick nicht, das Menü ginge sonst vor dem Klick zu
    onfocusout: e => { if (e.relatedTarget && !m.contains(e.relatedTarget)) m.open = false; } },
  h('summary', { 'aria-label': `Mehr: ${beschriftung}`, title: beschriftung },
    'Mehr', h('span', { 'aria-hidden': 'true' }, ' ▾')), h('div', { class: 'menue-inhalt' }, eintraege));
  // Vor der Aktion schließen (Erfassungsphase): Der Fokus steht dann auf „Mehr“, dorthin kehrt er aus Dialogen zurück
  m.lastChild.addEventListener('click', e => { if (e.target.closest('button, a')) zu(); }, true);
  return m;
}
document.addEventListener('click', e => document.querySelectorAll('details.menue[open]')
  .forEach(m => { if (!m.contains(e.target)) m.open = false; }));

export const STATUS = [['neu', 'Neu'], ['laufend', 'Laufend'], ['wartend', 'Wartend'],
  ['abgeschlossen', 'Abgeschlossen']];
export const statusMarke = s => h('span', { class: `marke status-${s || 'laufend'}` },
  Object.fromEntries(STATUS)[s || 'laufend'] || s);
export const RECHTSGEBIETE = ['Arbeitsrecht', 'Erbrecht', 'Familienrecht', 'Mietrecht',
  'Sozialrecht', 'Strafrecht', 'Verkehrsrecht', 'Vertragsrecht', 'Verwaltungsrecht'];

// ---------------------------------------------------------------- Entwürfe

// Nicht gespeicherte Texte, getrennt nach Fall. Nur im Arbeitsspeicher.
export const entwuerfe = new Map();
window.addEventListener('beforeunload', e => { if (entwuerfe.size) e.preventDefault(); });

// Fokus auf die erste Überschrift, ohne dass die Seite springt
export function fokusUeberschrift(el) {
  const u = el.querySelector('h1, h2, h3');
  if (!u) return;
  u.setAttribute('tabindex', '-1');
  u.focus({ preventScroll: true });
}

// Teil einer Seite, der sich einzeln neu laden lässt. Andere Formulare bleiben erhalten.
export async function bereich(bauen) {
  const el = h('div');
  const neu = async () => {
    const drin = el.contains(letzterFokus);
    el.replaceChildren(await bauen(neu));
    // Auch nach einem Dialog: Sein Knopf ist weg, und der auslösende Knopf war gesperrt
    if ((drin || !letzterFokus?.isConnected) && el.isConnected && fokusFrei()) fokusUeberschrift(el);
  };
  await neu();
  return el;
}

// KoSIT-Ergebnis einer E-Rechnung: kurz, Meldungen aufklappbar. Prüft Form und Regeln, nicht die Steuer.
export function kosit(e) {
  if (!e || e.status === 'ungeprueft') return h('span', { class: 'leise' }, 'E-Rechnung ungeprüft');
  if (e.status === 'fehler') return h('span', { class: 'rot' }, `KoSIT-Prüfung fehlgeschlagen: ${e.grund}`);
  const ok = e.status === 'akzeptiert';
  const titel = ok ? `KoSIT geprüft (${e.validator}, ${e.konfiguration})` : 'E-Rechnung abgelehnt (KoSIT)';
  const meldungen = [...e.fehler.map(m => `Fehler ${m.regel}: ${m.text}`),
    ...e.warnungen.map(m => `Warnung ${m.regel}: ${m.text}`)];
  if (!meldungen.length) return h('span', { class: ok ? 'gruen' : 'rot' }, titel);
  return h('details', {}, h('summary', { class: ok ? 'gruen' : 'rot' }, `${titel}, ${meldungen.length} Meldungen`),
    h('ul', {}, meldungen.map(m => h('li', {}, m))));
}
