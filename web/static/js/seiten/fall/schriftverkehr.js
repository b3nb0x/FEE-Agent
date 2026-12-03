// beA-Ordner und Diktat
import { bereich, datum, dialog, feld, formular, h, istAdmin, karte, knopf, melde, senden,
  tabelle } from '../../kern.js';

const bea = ({ url, lesen }) => bereich(async neu => {
  const [entwuerfe, vorlagen] = await Promise.all([lesen(url('bea', 'outbox')), lesen('/api/vorlagen')]);
  return karte('beA (Anwaltspostfach)',
    h('p', { class: 'leise' }, 'FEE-Agent sendet nichts. Entwürfe liegen im Fallordner unter '
      + '„postausgang/bea-outbox". Signieren und senden müssen Sie im beA-Programm.'),
    tabelle(['Erstellt', 'Titel', 'Empfänger', 'Status'],
      entwuerfe.map(e => [datum(e.erstellt), e.titel, e.empfaenger || '–', e.status]), 'Keine Entwürfe.'),
    istAdmin() && h('div', { class: 'knoepfe' },
      knopf('Neuer Entwurf', async () => {
        const vorlage = feld('Vorlage einfügen (ersetzt den Text)', 'vorlage', {
          optionen: [['', 'Keine'], ...vorlagen.map(v => [v.name, v.name])],
          onchange: e => {
            const v = vorlagen.find(x => x.name === e.target.value);
            if (v) e.target.form.elements.text.value = v.text;
          } });
        if (await dialog('beA-Entwurf', [vorlagen.length ? vorlage : null,
          feld('Titel', 'titel', { required: true, maxlength: 200 }),
          feld('Empfänger (SAFE-ID, optional)', 'empfaenger', { maxlength: 200 }),
          feld('Text', 'text', { art: 'textarea', required: true, rows: 12 })],
        { pruefe: d => senden(url('bea', 'outbox'),
          { titel: d.titel, empfaenger: d.empfaenger, text: d.text }) })) await neu();
      }, 'haupt'),
      knopf('Posteingang in diesen Fall importieren', async () => {
        if (await dialog('beA-Posteingang importieren', h('p', {},
          '⚠️ ALLE Nachrichten im beA-Eingangsordner kommen in diesen Fall.\n'
          + 'Prüfen Sie vorher, dass dort nur Nachrichten zu diesem Fall liegen.'),
        { ok: 'Alle importieren', klasse: 'gefahr' }) === null) return;
        const r = await senden(url('bea', 'inbox'));
        if (!r.ok) throw new Error(r.fehler);
        melde(`${r.neu} Nachricht(en) importiert`);
        for (const f of r.fehlgeschlagen) melde(`⚠️ ${f.datei} nicht verarbeitet, bitte selbst prüfen: ${f.fehler}`, true);
      })));
});

const diktat = ({ url, aktiv }) => {
  const text = h('pre', { role: 'status' });
  return karte('Diktat',
    h('p', { class: 'leise' }, 'Wandelt eine Aufnahme auf diesem Server in eine Notiz um (benötigt whisper).'),
    formular({ class: 'zeile' }, async (_, form) => {
      const daten = new FormData(form);
      text.textContent = 'Wird umgewandelt …';
      try {
        const r = await senden(url('diktat'), daten);
        form.reset();
        melde('Diktat gespeichert');
        if (aktiv()) text.textContent = r.text;
      } catch (e) { text.textContent = ''; throw e; }
    }, feld('Audiodatei', 'file', { type: 'file', accept: 'audio/*', required: true }),
    h('button', { type: 'submit' }, 'Umwandeln')), text);
};

export default async function schriftverkehr(ctx) {
  return h('div', {}, await bea(ctx), diktat(ctx));
}
