import { feld, formular, h, senden } from '../kern.js';

export default function anmeldung(fertig) {
  return h('section', { class: 'karte schmal' }, h('h1', {}, 'Anmelden'),
    h('p', { class: 'leise' }, 'Mit deinem Linux-Konto auf diesem Rechner. Weitere Konten gibt ein Admin frei.'),
    formular({}, async (daten, form) => {
      try { fertig(await senden('/api/login', daten)); }
      finally { form.elements.password.value = ''; }
    },
    feld('Benutzername', 'username', { required: true, autocomplete: 'username', autofocus: true }),
    feld('Passwort', 'password', { type: 'password', required: true, autocomplete: 'current-password' }),
    h('p', {}, h('button', { type: 'submit', class: 'haupt' }, 'Anmelden'))),
    h('p', { class: 'leise' }, h('a', { href: '/anfrage' }, 'Neue Mandatsanfrage stellen')));
}
