// Eigenes Passwort ändern, nach dem Anmelden mit einem Startpasswort Pflicht
import { feld, formular, h, knopf, melde, senden, zustand } from '../kern.js';

// Ohne maxlength: Der Browser würde ein eingefügtes Passwort sonst still kürzen
export default function passwort({ fertig, abmelden }) {
  const pflicht = zustand.nutzer.startpasswort;
  const neu = { type: 'password', required: true, minlength: 12, autocomplete: 'new-password' };
  return h('section', { class: 'karte schmal' },
    h('h1', {}, pflicht ? 'Eigenes Passwort festlegen' : 'Passwort ändern'),
    h('p', { class: 'leise' }, pflicht && 'Erst danach können Sie FEE-Agent nutzen. ',
      'Mindestens 12 Zeichen, am besten mehrere Wörter. Auf anderen Geräten werden Sie abgemeldet.'),
    formular({}, async (d, form) => {
      if (d.neu !== d.wiederholt) throw new Error('Die neuen Passwörter sind verschieden.');
      const nutzer = await senden('/api/passwort', { bisher: d.bisher, neu: d.neu });
      form.reset();
      melde('Passwort geändert');
      fertig(nutzer);
    },
    // Für Passwortmanager, damit sie das richtige Konto aktualisieren
    feld('Benutzername', 'username', { value: zustand.nutzer.user, readonly: true, autocomplete: 'username' }),
    feld(pflicht ? 'Startpasswort' : 'Bisheriges Passwort', 'bisher',
      { type: 'password', required: true, autocomplete: 'current-password', autofocus: true }),
    feld('Neues Passwort', 'neu', neu),
    feld('Neues Passwort wiederholen', 'wiederholt', neu),
    h('div', { class: 'knoepfe' }, h('button', { type: 'submit', class: 'haupt' }, 'Passwort speichern'),
      pflicht && knopf('Abmelden', abmelden))));
}
