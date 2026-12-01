// Öffentliche Unterschriftsseite. Der Code bleibt nur im Arbeitsspeicher dieser Seite.
import { feld, formular, frage, h, knopf, meldeFehler, senden } from './kern.js';

const ARTEN = {
  kenntnis: ['Empfangsbestätigung', 'Empfang bestätigen', 'Du bestätigst nur, dass du diesen Text erhalten hast. '
    + 'Das ist keine Einwilligung.'],
  einwilligung: ['Einwilligung', 'Einwilligung erteilen', 'Du erteilst nur die oben beschriebene Einwilligung. '
    + 'Jede weitere Einwilligung braucht einen eigenen Vorgang.'],
  schweigepflicht: ['Entbindung von der Schweigepflicht', 'Von der Schweigepflicht entbinden',
    'Deine Erklärung gilt nur für die oben beschriebene Entbindung von der Schweigepflicht.'],
};
const inhalt = document.getElementById('inhalt');
const GUELTIG_MS = 15 * 60 * 1000;
// Ging nur die Antwort verloren, kann die Unterschrift trotzdem gespeichert sein
const UNKLAR = 'Der Code gilt nicht mehr. Ob eine Unterschrift gespeichert wurde, kann diese Seite nicht '
  + 'feststellen. Bitte frag in der Kanzlei nach.';
let ablauf = 0;

function zeige(...kinder) {
  clearTimeout(ablauf);
  inhalt.replaceChildren(h('section', { class: 'karte' }, kinder));
  inhalt.focus();
}

function ende(text) {
  zeige(h('h1', {}, 'Vorgang beendet'), h('p', { role: 'status' }, text),
    h('p', {}, 'Bitte gib das Gerät zurück.'), knopf('Neuen Code eingeben', start));
}

function start() {
  zeige(h('h1', {}, 'Unterschrift'),
    !window.isSecureContext && h('div', { class: 'warnung', role: 'alert' }, '⚠️ Die Verbindung ist nicht '
      + 'verschlüsselt. Andere im Netzwerk könnten mitlesen. Bitte die Seite über https:// öffnen.'),
    formular({}, async ({ code }) => {
      const v = await senden('/api/unterschrift/oeffnen', { code });
      zeigeVorgang(code, v);
    }, feld('Code von der Kanzlei', 'code', { required: true, maxlength: 40, autocomplete: 'off',
      autocapitalize: 'characters', spellcheck: 'false' }),
    h('p', {}, h('button', { type: 'submit', class: 'haupt' }, 'Weiter'))));
}

// Nur das fertige Bild zählt. Die Linie ist immer gleich dick, der Verlauf wird nicht gespeichert.
function zeichenflaeche() {
  const flaeche = h('canvas', { class: 'unterschrift', width: 600, height: 200, role: 'img',
    'aria-label': 'Feld zum Unterschreiben mit Finger, Stift oder Maus' });
  const stift = flaeche.getContext('2d');
  Object.assign(stift, { lineWidth: 3, lineCap: 'round', lineJoin: 'round', strokeStyle: '#000' });
  let aktiv = null, gezeichnet = false;
  const punkt = e => {
    const r = flaeche.getBoundingClientRect();
    return [(e.clientX - r.left) * 600 / r.width, (e.clientY - r.top) * 200 / r.height];
  };
  const los = e => { if (e.pointerId === aktiv) aktiv = null; };
  flaeche.addEventListener('pointerdown', e => {
    if (aktiv !== null || e.button > 0) return;
    aktiv = e.pointerId;
    flaeche.setPointerCapture(aktiv);
    stift.beginPath();
    stift.moveTo(...punkt(e));
    e.preventDefault();
  });
  flaeche.addEventListener('pointermove', e => {
    if (e.pointerId !== aktiv) return;
    stift.lineTo(...punkt(e));
    stift.stroke();
    gezeichnet = true;
  });
  flaeche.addEventListener('pointerup', los);
  flaeche.addEventListener('pointercancel', los);
  return { flaeche, leer: () => !gezeichnet,
    loeschen: () => { stift.clearRect(0, 0, 600, 200); gezeichnet = false; },
    bild: () => flaeche.toDataURL('image/png').split(',')[1] };
}

function zeigeVorgang(code, v) {
  const [art, aktion, bedeutung] = ARTEN[v.art];
  const z = zeichenflaeche();
  // Absenden und Beenden dürfen sich nie überschneiden
  let beschaeftigt = false;
  const einzeln = async aktion => {
    if (beschaeftigt) throw new Error('Bitte warten, der Vorgang läuft noch.');
    beschaeftigt = true;
    try { await aktion(); } finally { beschaeftigt = false; }
  };
  const getippt = h('div', { hidden: true }, feld('Deinen vollständigen Namen eintippen', 'name',
    { maxlength: 100, autocomplete: 'off' }));
  const gezeichnet = h('div', {}, z.flaeche, h('p', {}, knopf('Löschen', async () => z.loeschen())));

  zeige(v.kanzlei && h('p', { class: 'leise' }, v.kanzlei), h('h1', {}, art), h('h2', {}, v.titel),
    h('div', { class: 'volltext' }, v.text),
    h('p', {}, 'Name: ', h('strong', {}, v.name)),
    h('p', {}, h('strong', {}, bedeutung)),
    h('p', { class: 'leise' }, 'Gespeichert werden Name, dieser Text, Zeitpunkt, Art der Bestätigung und das Bild, '
      + 'falls du zeichnest. Druck, Tempo und Bewegung werden nicht gespeichert. '
      + 'Keine qualifizierte elektronische Signatur.'),
    formular({}, d => einzeln(async () => {
      const tippen = d.methode === 'getippt';
      if (!tippen && z.leer()) throw new Error('Bitte erst in das Feld unterschreiben.');
      try {
        await senden('/api/unterschrift/absenden', tippen
          ? { code, methode: 'getippt', name: d.name } : { code, methode: 'gezeichnet', bild: z.bild() });
      } catch (e) {
        if (e.status === 404) { ende(UNKLAR); return; }
        throw e;
      }
      ende('Danke. Deine Angaben wurden gespeichert.');
    }),
    feld('Wie möchtest du bestätigen?', 'methode', { optionen: [['gezeichnet', 'Unterschrift zeichnen'],
      ['getippt', 'Namen eintippen statt zeichnen']], onchange: e => {
      const tippen = e.target.value === 'getippt';
      getippt.hidden = !tippen;
      gezeichnet.hidden = tippen;
      getippt.querySelector('input').required = tippen;
    } }), gezeichnet, getippt,
    h('div', { class: 'knoepfe' }, h('button', { type: 'submit' }, aktion),
      knopf('Nicht unterschreiben', () => einzeln(async () => {
        if (!await frage('Nicht unterschreiben?', 'Der Vorgang endet, und es wird keine Unterschrift gespeichert.',
          'Nicht unterschreiben', '')) return;
        try { await senden('/api/unterschrift/beenden', { code }); }
        catch (e) {
          if (e.status !== 404) throw e;
          ende(UNKLAR);
          return;
        }
        ende('Es wurde keine Unterschrift gespeichert.');
      })))));
  ablauf = setTimeout(() => {
    ende(beschaeftigt ? UNKLAR : 'Die Zeit ist abgelaufen. Bitte wende dich an die Kanzlei.');
  }, GUELTIG_MS);
}

try { start(); } catch (e) { meldeFehler(e); }
