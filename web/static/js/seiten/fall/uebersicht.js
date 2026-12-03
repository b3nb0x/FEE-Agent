// Akte, Kontakte, Notizen und Portal
import { bereich, datum, dialog, entwuerfe, feld, formular, frage, h, istAdmin, karte, knopf, melde,
  senden, tabelle } from '../../kern.js';

const ROLLEN = [['mandant', 'Mandant'], ['gegner', 'Gegner'], ['gericht', 'Gericht'],
  ['zeuge', 'Zeuge'], ['sonstiges', 'Sonstiges']];
const NOTIZEN = [['telefonat', 'Telefonat'], ['notiz', 'Notiz'], ['aufgabe', 'Aufgabe']];

async function akte({ slug, url, lesen, aktiv }) {
  const stand = h('span', { class: 'leise', role: 'status' });
  // Ein Entwurf behält den Stand, auf dem er beruht. So erkennt der Server Konflikte.
  const a = entwuerfe.get(slug) || await lesen(url('akte'));
  const text = h('textarea', { 'aria-label': 'Akte', rows: 14, value: a.text, oninput: () => {
    a.text = text.value;
    entwuerfe.set(slug, a);
    stand.textContent = 'Nicht gespeichert';
  } });
  if (entwuerfe.has(slug)) stand.textContent = 'Nicht gespeichert';
  return karte('Akte',
    h('p', { class: 'leise' }, 'Die KI liest die ersten 8.000 Zeichen. Der Abschnitt „## Sachverhalt" '
      + 'erscheint im Mandantenportal. Frühere Fassungen bleiben im Fallordner unter „versionen".'),
    text,
    h('div', { class: 'zeile' }, knopf('Akte speichern', async () => {
      const gesendet = a.text;
      a.stand = (await senden(url('akte'), { text: gesendet, stand: a.stand }, 'PUT')).stand;
      if (a.text === gesendet) entwuerfe.delete(slug);  // sonst wurde weitergeschrieben
      melde('Akte gespeichert');
      if (aktiv()) stand.textContent = entwuerfe.has(slug) ? 'Nicht gespeichert' : '';
    }, 'haupt'), knopf('Verwerfen und neu laden', async () => {
      if (entwuerfe.has(slug) && !await frage('Änderungen verwerfen', 'Der nicht gespeicherte Text geht verloren.',
        'Verwerfen')) return;
      Object.assign(a, await lesen(url('akte')));
      entwuerfe.delete(slug);
      text.value = a.text;
      stand.textContent = '';
    }), stand));
}

const kontakte = ({ url, lesen }) => bereich(async neu => karte('Kontakte',
  tabelle(['Rolle', 'Name', 'Kontakt', ''], (await lesen(url('kontakte'))).map(k => [
    Object.fromEntries(ROLLEN)[k.rolle] || k.rolle, h('strong', {}, k.name), k.kontakt || '–',
    knopf('Löschen', async () => {
      if (!await frage('Kontakt löschen', `„${k.name}" löschen?\nDer Kontakt fehlt dann auch in der `
        + 'Kollisionsprüfung.', 'Löschen')) return;
      await senden(url('kontakte', k.id), undefined, 'DELETE');
      melde(`Kontakt „${k.name}" gelöscht`);
      await neu();
    }, 'gefahr', k.name)]), 'Noch keine Kontakte. Mandant und Gegner eintragen, damit Kollisionen erkannt werden.'),
  formular({ class: 'zeile' }, async d => {
    const r = await senden(url('kontakte'), d);
    await neu();
    if (r.kollision?.length) {
      await dialog('⚠️ Mögliche Interessenkollision', h('div', {},
        h('p', {}, 'Bitte vor der weiteren Bearbeitung prüfen:'),
        h('ul', {}, r.kollision.map(k => h('li', {}, `${k.name} ist ${k.rolle} in „${k.mandate}"`)))),
      { ok: 'Verstanden' });
    }
    melde(`Kontakt „${d.name.trim()}" hinzugefügt`);
  }, feld('Rolle', 'rolle', { optionen: ROLLEN }),
  feld('Name', 'name', { required: true, maxlength: 200 }),
  feld('Telefon, E-Mail oder Anschrift', 'kontakt', { maxlength: 300 }),
  h('button', { type: 'submit' }, 'Hinzufügen'))));

const notizen = ({ url, lesen }) => bereich(async neu => karte('Notizen und Telefonate',
  formular({ class: 'zeile' }, async d => { await senden(url('notes'), d); melde('Notiz hinzugefügt'); await neu(); },
    feld('Art', 'typ', { optionen: NOTIZEN }),
    feld('Text', 'inhalt', { required: true }),
    h('button', { type: 'submit' }, 'Hinzufügen')),
  tabelle(['Datum', 'Art', 'Text', ''], (await lesen(url('notes'))).reverse().map(n => [
    new Date(n.t * 1000).toLocaleDateString('de-DE'), Object.fromEntries(NOTIZEN)[n.typ] || n.typ, n.inhalt,
    knopf('Löschen', async () => {
      if (!await frage('Notiz löschen', 'Die Notiz wird endgültig gelöscht.', 'Löschen')) return;
      await senden(url('notes', n.id), undefined, 'DELETE');
      melde('Notiz gelöscht');
      await neu();
    }, 'gefahr', n.inhalt.slice(0, 60))]), 'Noch keine Notizen.')));

const portal = ({ url }) => karte('Mandantenportal',
  h('p', { class: 'leise' }, 'Der Link zeigt ohne Anmeldung den Abschnitt „Sachverhalt" und geprüfte Fristen. '
    + 'Er gilt 30 Tage. Öffnen Sie ihn vor dem Verschicken selbst.'),
  h('div', { class: 'knoepfe' },
    knopf('Portal-Link anzeigen', async () => {
      const r = await senden(url('portal'));
      await dialog('Portal-Link', [h('p', {}, `Gültig bis ${datum(r.gueltig_bis)}. Jeder mit dem Link kann die Seite sehen.`),
        feld('Link', 'link', { value: location.origin + r.url, readonly: true, onfocus: e => e.target.select() }),
        h('p', {}, h('a', { href: r.url, target: '_blank', rel: 'noopener' }, 'Vorschau öffnen'))], { ok: 'Fertig' });
    }),
    knopf('Link sperren', async () => {
      if (!await frage('Portal sperren', 'Der bisherige Link funktioniert dann nicht mehr.', 'Sperren')) return;
      await senden(url('portal'), undefined, 'DELETE');
      melde('Portal-Link gesperrt');
    }, 'gefahr')));

// Nur im noch leeren Fall. Verschwindet beim nächsten Öffnen der Übersicht, sobald etwas eingetragen ist.
async function naechsteSchritte({ slug, url, lesen }) {
  const [k, d] = await Promise.all([lesen(url('kontakte')), lesen(url('dokumente'))]);
  if (k.length || d.length) return null;
  const zu = (bereich, text) => h('a', { href: `#/fall/${encodeURIComponent(slug)}/${bereich}` }, text);
  return karte('Nächste Schritte', h('ol', {},
    h('li', {}, 'Mandant und Gegner weiter unten unter „Kontakte“ eintragen'),
    h('li', {}, zu('dokumente', 'Dateien hochladen')),
    h('li', {}, zu('fristen', 'Fristen eintragen'))));
}

export default async function uebersicht(ctx) {
  return h('div', {}, await Promise.all([naechsteSchritte(ctx).catch(() => null), akte(ctx), kontakte(ctx), notizen(ctx)]),
    istAdmin() && portal(ctx));
}
