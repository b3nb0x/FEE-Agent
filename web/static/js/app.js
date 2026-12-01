// Start, Navigation und Seitenwechsel. Jede Seite hat eine eigene Adresse (#/…).
import { dialogeSchliessen, entwuerfe, formular, frage, h, istAdmin, knopf, lesen,
  meldeFehler, senden, zustand } from './kern.js';
import anmeldung from './seiten/anmeldung.js';
import archiv from './seiten/archiv.js';
import faelle from './seiten/faelle.js';
import fall from './seiten/fall.js';
import fristen from './seiten/fristen.js';
import kanzleirechnungen from './seiten/kanzleirechnungen.js';
import passwort from './seiten/passwort.js';
import status from './seiten/status.js';
import suche from './seiten/suche.js';
import verwaltung from './seiten/verwaltung.js';
import werkzeuge from './seiten/werkzeuge.js';

// Adresse → [Seite, Name in der Navigation, nur Admin]
const SEITEN = {
  faelle: [faelle, 'Fälle'],
  fall: [fall, ''],
  fristen: [fristen, 'Fristen'],
  suche: [suche, ''],
  passwort: [() => passwort({ fertig: passwortGeaendert }), ''],
  werkzeuge: [werkzeuge, 'Werkzeuge'],
  kanzleirechnungen: [kanzleirechnungen, 'Kanzleirechnungen', true],
  archiv: [archiv, 'Archiv', true],
  status: [status, 'Status', true],
  verwaltung: [verwaltung, 'Verwaltung', true],
};

const kopf = document.getElementById('kopf');
const inhalt = document.getElementById('inhalt');
const warnung = h('div', { class: 'warnung kopfwarnung', role: 'alert', hidden: true });
inhalt.before(warnung);
let ansicht = new AbortController();
let letzterNutzer = null;

function zeigeKopf(aktiv) {
  kopf.hidden = false;
  kopf.replaceChildren(
    h('strong', {}, 'FEE-Agent'),
    h('nav', { 'aria-label': 'Hauptmenü' }, Object.entries(SEITEN)
      .filter(([, [, name, admin]]) => name && (!admin || istAdmin()))
      .map(([k, [, name]]) => h('a', { href: '#/' + k, 'aria-current': k === aktiv && 'page' }, name))),
    formular({ role: 'search' }, d => {
      if (d.q.trim()) location.hash = '#/suche/' + encodeURIComponent(d.q.trim());
    }, h('input', { name: 'q', type: 'search', placeholder: 'Alle Fälle durchsuchen',
      'aria-label': 'Alle Fälle durchsuchen' })),
    h('span', { class: 'leise' }, `${zustand.nutzer.user} (${zustand.nutzer.role})`),
    h('a', { href: '#/passwort', 'aria-current': aktiv === 'passwort' && 'page' }, 'Passwort ändern'),
    knopf('Abmelden', abmelden));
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

async function zeige() {
  // Alte Ansicht zuerst vollständig beenden: Sie darf nichts mehr anzeigen
  ansicht.abort();
  const a = ansicht = new AbortController();
  dialogeSchliessen();
  document.title = 'FEE-Agent';  // nie den Namen des vorigen Falls stehen lassen
  inhalt.replaceChildren(h('p', { class: 'leise' }, 'Wird geladen …'));
  pruefeWarnungen(a.signal);
  if (!zustand.nutzer || zustand.nutzer.startpasswort) {
    kopf.hidden = true;
    kopf.replaceChildren();
    inhalt.replaceChildren(zustand.nutzer ? passwort({ fertig: angemeldet, abmelden }) : anmeldung(angemeldet));
    inhalt.querySelector('[autofocus]').focus();  // autofocus wirkt nur beim ersten Laden
    return;
  }
  let teile;
  try { teile = location.hash.replace(/^#\/?/, '').split('/').map(decodeURIComponent); }
  catch { teile = []; }
  const name = Object.hasOwn(SEITEN, teile[0]) ? teile[0] : 'faelle';
  const [seite, , nurAdmin] = SEITEN[name];
  zeigeKopf(name === 'fall' ? 'faelle' : name);
  try {
    if (nurAdmin && !istAdmin()) throw new Error('Dafür sind Admin-Rechte erforderlich.');
    const el = await seite({
      teile: teile.slice(1),
      signal: a.signal,
      lesen: url => lesen(url, a.signal),
      neu: () => { if (!a.signal.aborted) zeige(); },
      aktiv: () => !a.signal.aborted,
    });
    if (a.signal.aborted) return;
    inhalt.replaceChildren(el);
    document.title = `${el.querySelector('h1')?.textContent || 'FEE-Agent'} – FEE-Agent`;
  } catch (e) {
    if (a.signal.aborted) return;
    meldeFehler(e);
    inhalt.replaceChildren(h('section', { class: 'karte' }, h('h1', {}, 'Das hat nicht geklappt'),
      h('p', {}, e.message), knopf('Erneut versuchen', zeige)));
  }
}

function angemeldet(nutzer) {
  if (letzterNutzer && letzterNutzer !== nutzer.user) entwuerfe.clear();
  letzterNutzer = nutzer.user;
  zustand.nutzer = nutzer;
  zeige();
}

function passwortGeaendert(nutzer) {
  angemeldet(nutzer);
  location.hash = '#/faelle';
}

zustand.abgemeldet = () => {
  if (!zustand.nutzer) return;
  zustand.nutzer = null;
  zeige();
};

window.addEventListener('hashchange', () => {
  if (!location.hash.startsWith('#/')) return;  // Sprunglink
  zeige();
  inhalt.focus();
});
window.addEventListener('unhandledrejection', e => { meldeFehler(e.reason); e.preventDefault(); });

const r = await fetch('/api/me').catch(() => null);
if (r?.ok) angemeldet(await r.json());
else zeige();
