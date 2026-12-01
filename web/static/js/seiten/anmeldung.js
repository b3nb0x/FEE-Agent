import { feld, formular, h, lesen, senden } from '../kern.js';

export default function anmeldung(fertig) {
  // Erst zeigen, wenn das Anfrageformular eingeschaltet ist
  const anfrage = h('p', { class: 'leise', hidden: true },
    h('a', { href: '/anfrage' }, 'Neue Mandatsanfrage stellen'));
  lesen('/api/anfrage/info').then(i => { anfrage.hidden = !i.aktiv; }, () => {});
  return h('section', { class: 'karte schmal' }, h('h1', {}, 'Anmelden'),
    h('p', { class: 'leise' }, 'Noch kein Konto oder Passwort vergessen? Wende dich an einen Admin der Kanzlei.'),
    formular({}, async (daten, form) => {
      try { fertig(await senden('/api/login', daten)); }
      finally { form.elements.password.value = ''; }
    },
    feld('Benutzername', 'username', { required: true, autocomplete: 'username', autocapitalize: 'none', autofocus: true }),
    feld('Passwort', 'password', { type: 'password', required: true, autocomplete: 'current-password' }),
    h('p', {}, h('button', { type: 'submit', class: 'haupt' }, 'Anmelden'))),
    anfrage);
}
