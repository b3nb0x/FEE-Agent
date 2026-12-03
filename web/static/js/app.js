// Start, Navigation und Seitenwechsel. Jede Seite hat eine eigene Adresse (#/…).
import { dialogeSchliessen, entwuerfe, fokusFrei, fokusUeberschrift, formular, frage, h, istAdmin, knopf, lesen,
  meldeFehler, senden, zustand } from './kern.js';
import anmeldung from './seiten/anmeldung.js';
import archiv from './seiten/archiv.js';
import faelle from './seiten/faelle.js';
import fall from './seiten/fall.js';
import fristen from './seiten/fristen.js';
import heute from './seiten/heute.js';
import kanzleirechnungen from './seiten/kanzleirechnungen.js';
import passwort from './seiten/passwort.js';
import status from './seiten/status.js';
import suche from './seiten/suche.js';
import verwaltung from './seiten/verwaltung.js';
import werkzeuge from './seiten/werkzeuge.js';

// Adresse → [Seite, Name in der Navigation, Symbol, nur Admin]
const SEITEN = {
  heute: [heute, 'Heute', '🏠'],
  faelle: [faelle, 'Fälle', '📁'],
  fall: [fall],
  fristen: [fristen, 'Fristen', '⏰'],
  suche: [suche],
  passwort: [() => passwort({ fertig: passwortGeaendert })],
  werkzeuge: [werkzeuge, 'Werkzeuge', '🧰'],
  kanzleirechnungen: [kanzleirechnungen, 'Kanzleirechnungen', '💶', true],
  archiv: [archiv, 'Archiv', '🗄️', true],
  status: [status, 'Status', '🩺', true],
  verwaltung: [verwaltung, 'Verwaltung', '⚙️', true],
};
const ALLE = ['heute', 'faelle', 'fristen', 'werkzeuge'];
const KANZLEI = ['kanzleirechnungen', 'archiv', 'status', 'verwaltung'];

const kopf = document.getElementById('kopf');
const leiste = document.getElementById('leiste');
const inhalt = document.getElementById('inhalt');
const warnung = h('div', { class: 'warnung kopfwarnung', role: 'alert', hidden: true });
inhalt.before(warnung);
let ansicht = new AbortController();
let letzterNutzer = null;
let abgelaufen = false;  // Sitzung endete mitten in der Arbeit: auf der Anmeldeseite sagen

// Sprunglink ohne Adresswechsel: „#inhalt“ würde sonst die Seite „Heute“ laden
document.querySelector('.sprunglink').addEventListener('click', e => { e.preventDefault(); inhalt.focus(); });

// Unter 900 px ist die Seitenleiste ein ausklappbares Menü
const menueKnopf = h('button', { type: 'button', class: 'menueknopf', 'aria-expanded': 'false', 'aria-controls': 'leiste',
  onclick: () => menueOffen(menueKnopf.getAttribute('aria-expanded') !== 'true') },
h('span', { 'aria-hidden': 'true' }, '☰ '), 'Menü');
function menueOffen(offen, fokus = true) {
  menueKnopf.setAttribute('aria-expanded', String(offen));
  leiste.classList.toggle('offen', offen);
  if (offen) leiste.querySelector('a')?.focus();
  else if (fokus && leiste.contains(document.activeElement)) menueKnopf.focus();
}
// Auch ein Klick auf die schon offene Seite schließt das Menü (dann gibt es keinen Seitenwechsel)
leiste.addEventListener('click', e => { if (e.target.closest('a')) menueOffen(false, false); });
leiste.addEventListener('keydown', e => {
  if (e.key === 'Escape' && leiste.classList.contains('offen')) { menueOffen(false); menueKnopf.focus(); }
});

const eintrag = (k, aktiv) => h('li', {}, h('a', { href: '#/' + k, 'aria-current': k === aktiv && 'page' },
  h('span', { class: 'symbol', 'aria-hidden': 'true' }, SEITEN[k][2]), SEITEN[k][1]));

function zeigeKopf(aktiv) {
  kopf.hidden = leiste.hidden = false;
  document.body.classList.add('angemeldet');
  menueOffen(false, false);
  kopf.replaceChildren(menueKnopf, h('strong', { class: 'kopf-name' }, 'FEE-Agent'),
    formular({ role: 'search', class: 'suche' }, d => {
      if (d.q.trim()) location.hash = '#/suche/' + encodeURIComponent(d.q.trim());
    }, h('input', { name: 'q', type: 'search', placeholder: 'Alle Fälle durchsuchen (Name, Text, Frist …)',
      'aria-label': 'Alle Fälle durchsuchen' }), h('button', { type: 'submit' }, 'Suchen')));
  leiste.replaceChildren(
    h('div', { class: 'leiste-name' }, h('span', { 'aria-hidden': 'true' }, '⚖️ '), 'FEE-Agent'),
    h('nav', { 'aria-label': 'Hauptmenü' }, h('ul', {}, ALLE.map(k => eintrag(k, aktiv))),
      istAdmin() && [h('p', { class: 'leiste-titel', id: 'leiste-kanzlei' }, 'Kanzlei'),
        h('ul', { 'aria-labelledby': 'leiste-kanzlei' }, KANZLEI.map(k => eintrag(k, aktiv)))]),
    h('div', { class: 'leiste-nutzer' },
      h('p', {}, h('span', { 'aria-hidden': 'true' }, '👤 '), h('strong', {}, zustand.nutzer.user),
        h('span', { class: 'leise' }, istAdmin() ? ' · Admin' : ' · Mitarbeiter')),
      h('a', { href: '#/passwort', 'aria-current': aktiv === 'passwort' && 'page' },
        h('span', { class: 'symbol', 'aria-hidden': 'true' }, '🔑'), 'Passwort ändern'),
      knopf('Abmelden', abmelden)));
}

async function abmelden() {
  if (entwuerfe.size && !await frage('Abmelden',
    'Es gibt nicht gespeicherte Texte. Sie gehen verloren.', 'Trotzdem abmelden')) return;
  entwuerfe.clear();
  await senden('/api/logout');
  location.reload();  // auch im Arbeitsspeicher nichts zurücklassen
}

function setzeWarnung(texte) {
  const text = texte.map(t => `⚠️ ${t}`).join('\n');
  if (warnung.textContent !== text) warnung.textContent = text;  // sonst wird sie ständig neu vorgelesen
  warnung.hidden = !text;
}

// Auf jeder Seite, aber nur für Admins. Liest nur den gespeicherten Stand, nie NAS oder Paperless.
async function pruefeWarnungen(signal) {
  if (!istAdmin() || zustand.nutzer.startpasswort) { setzeWarnung([]); return; }
  const status = await Promise.allSettled(['/api/sicherung/status', '/api/paperless/status']
    .map(url => lesen(url, signal)));
  if (!signal.aborted) setzeWarnung(status.flatMap(s => s.value?.warnungen || []));
}

// wechsel = andere Seite: von oben beginnen, Überschrift fokussieren. Sonst (Neuaufbau nach einer Aktion)
// bleibt die Seite stehen, wo sie ist.
async function zeige(wechsel = true) {
  // Alte Ansicht zuerst vollständig beenden: Sie darf nichts mehr anzeigen
  ansicht.abort();
  const a = ansicht = new AbortController();
  dialogeSchliessen();
  if (wechsel) {
    document.title = 'FEE-Agent';  // nie den Namen des vorigen Falls stehen lassen
    inhalt.replaceChildren(h('p', { class: 'leise' }, 'Wird geladen …'));
  }
  pruefeWarnungen(a.signal);
  if (!zustand.nutzer || zustand.nutzer.startpasswort) {
    kopf.hidden = leiste.hidden = true;
    document.body.classList.remove('angemeldet');
    kopf.replaceChildren();
    leiste.replaceChildren();
    inhalt.replaceChildren(zustand.nutzer ? passwort({ fertig: angemeldet, abmelden })
      : anmeldung(angemeldet, abgelaufen && 'Ihre Sitzung ist abgelaufen. Bitte melden Sie sich erneut an.'));
    abgelaufen = false;
    inhalt.querySelector('[autofocus]').focus();  // autofocus wirkt nur beim ersten Laden
    return;
  }
  let teile;
  try { teile = location.hash.replace(/^#\/?/, '').split('/').map(decodeURIComponent); }
  catch { teile = []; }
  const name = Object.hasOwn(SEITEN, teile[0]) ? teile[0] : 'heute';
  const [seite, , , nurAdmin] = SEITEN[name];
  zeigeKopf(name === 'fall' ? 'faelle' : name);
  try {
    if (nurAdmin && !istAdmin()) throw new Error('Dafür sind Admin-Rechte erforderlich.');
    const el = await seite({
      teile: teile.slice(1),
      signal: a.signal,
      lesen: url => lesen(url, a.signal),
      neu: () => { if (!a.signal.aborted) zeige(false); },
      aktiv: () => !a.signal.aborted,
    });
    if (a.signal.aborted) return;
    const y = scrollY;
    inhalt.replaceChildren(el);
    document.title = `${el.dataset.titel || el.querySelector('h1')?.textContent || 'FEE-Agent'} – FEE-Agent`;
    scrollTo(0, wechsel ? 0 : y);
  } catch (e) {
    if (a.signal.aborted) return;
    // Ohne zusätzliche Meldung: Die Seite selbst nennt den Fehler
    inhalt.replaceChildren(h('section', { class: 'karte', role: 'alert' }, h('h1', {}, 'Das hat nicht geklappt'),
      h('p', {}, e.message),
      e.fallFehlt && h('p', {}, 'Archivierte Fälle stehen im ', istAdmin() ? h('a', { href: '#/archiv' }, 'Archiv')
        : 'Archiv', '. Dort kann ein Admin sie wiederherstellen.'),
      h('div', { class: 'knoepfe' }, knopf('Erneut versuchen', () => zeige()),
        h('a', { class: 'knopf', href: '#/faelle' }, 'Zu den Fällen'))));
  }
  if (wechsel || fokusFrei()) fokusUeberschrift(inhalt);
}

function angemeldet(nutzer) {
  if (letzterNutzer && letzterNutzer !== nutzer.user) entwuerfe.clear();
  letzterNutzer = nutzer.user;
  zustand.nutzer = nutzer;
  zeige();
}

function passwortGeaendert(nutzer) {
  angemeldet(nutzer);
  location.hash = '#/heute';
}

zustand.abgemeldet = () => {
  if (!zustand.nutzer) return;
  zustand.nutzer = null;
  abgelaufen = true;
  zeige();
};

window.addEventListener('hashchange', () => {
  if (!location.hash.startsWith('#/')) return;  // Sprunglink
  zeige();
});
window.addEventListener('unhandledrejection', e => { meldeFehler(e.reason); e.preventDefault(); });

const r = await fetch('/api/me').catch(() => null);
if (r?.ok) angemeldet(await r.json());
else zeige();
