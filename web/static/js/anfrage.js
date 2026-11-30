// Öffentliches Formular für Mandatsanfragen
import { feld, formular, h, meldeFehler, senden } from './kern.js';

const inhalt = document.getElementById('inhalt');
inhalt.replaceChildren(h('section', { class: 'karte' }, h('h1', {}, 'Mandatsanfrage'),
  h('div', { class: 'warnung' }, 'Mit dem Absenden kommt noch kein Mandat zustande, und es werden keine Fristen '
    + 'überwacht. Bei eiligen Fristen bitte sofort direkt Kontakt aufnehmen.'),
  h('p', { class: 'leise' }, 'Deine Angaben werden in der Kanzlei gespeichert, um die Anfrage zu bearbeiten. '
    + 'Bitte schreibe nur, was dafür nötig ist.'),
  formular({}, async d => {
    if (!d.email.trim() && !d.telefon.trim()) {
      meldeFehler(new Error('Bitte E-Mail oder Telefon angeben.'));
      return;
    }
    await senden('/api/anfrage', d);
    inhalt.replaceChildren(h('section', { class: 'karte' }, h('h1', {}, 'Anfrage gesendet'),
      h('p', { role: 'status' }, 'Danke. Die Kanzlei hat deine Anfrage erhalten. Es besteht noch kein Mandat.')));
  }, feld('Name', 'name', { required: true, maxlength: 100, autocomplete: 'name' }),
  feld('E-Mail', 'email', { type: 'email', maxlength: 200, autocomplete: 'email' }),
  feld('Telefon', 'telefon', { type: 'tel', maxlength: 50, autocomplete: 'tel' }),
  feld('Worum geht es?', 'anliegen', { art: 'textarea', required: true, maxlength: 3000, rows: 8 }),
  h('p', {}, h('button', { type: 'submit', class: 'haupt' }, 'Anfrage senden')))));
