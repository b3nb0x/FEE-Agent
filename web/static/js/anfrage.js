// Öffentliches Formular für Mandatsanfragen
import { feld, formular, h, karte, lesen, meldeFehler, senden } from './kern.js';

const AUS = 'Online-Anfragen sind derzeit nicht möglich. Bitte nimm direkt Kontakt mit der Kanzlei auf.';
const inhalt = document.getElementById('inhalt');
const zeige = (...kinder) => inhalt.replaceChildren(
  h('section', { class: 'karte' }, h('h1', {}, 'Mandatsanfrage'), kinder));

function zeigeFormular(info) {
  const hinweis = h('pre', { tabindex: 0, role: 'region', 'aria-label': 'Datenschutzhinweis' }, info.text);
  zeige(h('div', { class: 'warnung' }, 'Mit dem Absenden kommt noch kein Mandat zustande, und es werden keine Fristen '
    + 'überwacht. Bei eiligen Fristen bitte sofort direkt Kontakt aufnehmen.'),
  h('p', { class: 'leise' }, 'Deine Angaben werden in der Kanzlei gespeichert, um die Anfrage zu bearbeiten. '
    + 'Bitte schreibe nur, was dafür nötig ist.'),
  formular({}, async d => {
    if (!d.email.trim() && !d.telefon.trim()) {
      meldeFehler(new Error('Bitte E-Mail oder Telefon angeben.'));
      return;
    }
    try { await senden('/api/anfrage', { ...d, hinweis_id: info.id }); }
    catch (e) {
      if (e.status === 409) {
        // Nur den Hinweis austauschen: Die Eingaben bleiben stehen
        const neu = await lesen('/api/anfrage/info');
        if (!neu.aktiv) throw new Error(AUS);
        info = neu;
        hinweis.textContent = neu.text;
        hinweis.scrollTop = 0;
        hinweis.focus();
      }
      throw e;
    }
    inhalt.replaceChildren(h('section', { class: 'karte' }, h('h1', {}, 'Anfrage gesendet'),
      h('p', { role: 'status' }, 'Danke. Die Kanzlei hat deine Anfrage erhalten. Es besteht noch kein Mandat.')));
  }, feld('Name', 'name', { required: true, maxlength: 100, autocomplete: 'name' }),
  feld('E-Mail', 'email', { type: 'email', maxlength: 200, autocomplete: 'email' }),
  feld('Telefon', 'telefon', { type: 'tel', maxlength: 50, autocomplete: 'tel' }),
  feld('Worum geht es?', 'anliegen', { art: 'textarea', required: true, maxlength: 3000, rows: 8 }),
  karte('Datenschutzhinweis', hinweis),
  h('p', {}, h('button', { type: 'submit', class: 'haupt' }, 'Anfrage senden'))));
}

try {
  const info = await lesen('/api/anfrage/info');
  if (info.aktiv) zeigeFormular(info);
  else zeige(h('p', { role: 'status' }, AUS));
} catch (e) {
  zeige(h('p', { role: 'alert' }, `Das Formular konnte nicht geladen werden: ${e.message}`));
}
