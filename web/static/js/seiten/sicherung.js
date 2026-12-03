// Automatische verschlüsselte Sicherungen: Einrichtung und Status (nur Admin)
import { bereich, dialog, feld, formular, frage, h, karte, knopf, melde, senden, tabelle } from '../kern.js';

const zeit = s => s ? new Date(s * 1000).toLocaleString('de-DE', { dateStyle: 'medium', timeStyle: 'short' }) : '–';
const gruppen = f => f.match(/.{1,4}/g).join(' ');
const mb = b => `${(b / 1048576).toLocaleString('de-DE', { maximumFractionDigits: 1 })} MB`;
const gueltig = s => s ? `gültig bis ${zeit(s)}` : 'läuft nicht ab';
const warte = ms => new Promise(fertig => { setTimeout(fertig, ms); });

function stand(l) {
  if (l.status === 'laeuft') return 'Läuft …';
  if (l.status === 'fehler') return h('span', { class: 'rot' }, `Fehlgeschlagen: ${l.fehler}`);
  return [h('span', { class: 'gruen' }, 'Erfolgreich'), l.bytes > 0 && `, ${mb(l.bytes)}`,
    l.geloescht_am > 0 && `, gelöscht am ${zeit(l.geloescht_am)}`, l.fehler && ` (${l.fehler})`];
}

export default function autosicherung({ lesen, aktiv }) {
  return bereich(async neu => {
    const s = await lesen('/api/sicherung/status');
    const schritt = (nr, titel, fertig, ...inhalt) => h('section', { 'aria-label': titel },
      h('h3', {}, `${nr}. ${titel} `, h('span', { class: fertig ? 'gruen' : 'leise' }, fertig ? '(erledigt)' : '(offen)')),
      ...inhalt);

    const zielEinrichten = async () => {
      if (!await frage('Sicherungsziel einrichten?', `FEE-Agent legt im Ordner ${s.ziel_pfad} die Datei `
        + '„.fee-agent-ziel" an. Daran erkennt er das Ziel wieder. Das NAS muss eingehängt sein. '
        + 'Ein neues Ziel schaltet die Automatik aus.', 'Einrichten', 'haupt')) return;
      await senden('/api/sicherung/ziel');
      // Läuft im Hintergrund, weil ein NAS hängen kann
      for (let i = 0; i < 10 && aktiv(); i++) {
        await warte(500);
        const st = await lesen('/api/sicherung/status');
        if (!st.ziel_laeuft) break;
      }
      await neu();
    };

    const schluesselSpeichern = async text => {
      const k = await senden('/api/sicherung/schluessel/pruefen', { text });
      const r = await dialog('Fingerabdruck vergleichen', [
        h('p', {}, 'Vergleichen Sie jedes Zeichen mit dem Fingerabdruck auf dem Schlüsselgerät:'),
        h('pre', { tabindex: 0, role: 'region', 'aria-label': 'Fingerabdruck' }, gruppen(k.fingerabdruck)),
        h('p', {}, `Der Schlüssel ist ${gueltig(k.ablauf)}.`),
        h('div', { class: 'warnung' }, 'Speichern schaltet die Automatik aus. Danach ist ein neuer Kontrollcode '
          + 'nötig. Den alten privaten Schlüssel für alte Sicherungen aufheben.'),
        feld('Der Fingerabdruck stimmt auf beiden Geräten überein.', 'verglichen',
          { type: 'checkbox', required: true })], { ok: 'Schlüssel speichern' });
      if (!r) return;
      await senden('/api/sicherung/schluessel',
        { text, fingerabdruck: k.fingerabdruck, verglichen: r.verglichen }, 'PUT');
      melde('Öffentlicher Schlüssel gespeichert');
      await neu();
    };

    const schluesselForm = formular({}, d => schluesselSpeichern(d.text),
      feld('Datei mit dem öffentlichen Schlüssel (.asc)', 'datei', { type: 'file', accept: '.asc,.txt',
        onchange: async e => {
          const datei = e.target.files[0];
          if (datei) schluesselForm.elements.text.value = datei.size > 100000 ? '' : await datei.text();
          if (datei?.size > 100000) melde('Die Datei ist zu groß.', true);
        } }),
      feld('oder den Text einfügen. Nie den privaten Schlüssel!', 'text',
        { art: 'textarea', rows: 5, required: true, maxlength: 100000, spellcheck: 'false' }),
      h('p', {}, h('button', { type: 'submit' }, 'Schlüssel prüfen')));

    const codeErzeugen = async () => {
      const { nachricht, bis } = await senden('/api/sicherung/code');
      const adresse = URL.createObjectURL(new Blob([nachricht], { type: 'text/plain' }));
      await dialog('Verschlüsselter Kontrollcode', [
        h('p', {}, `Entschlüsseln Sie die Nachricht auf dem Schlüsselgerät und geben Sie den Code hier bis ${zeit(bis)} ein. `
          + 'Sie haben fünf Versuche.'),
        h('pre', { tabindex: 0, role: 'region', 'aria-label': 'Verschlüsselte Nachricht' }, nachricht),
        h('p', {}, h('a', { class: 'knopf', href: adresse, download: 'fee-kontrollcode.asc' }, 'Als Datei speichern'))],
      { ok: 'Fertig' });
      URL.revokeObjectURL(adresse);
      await neu();
    };

    const umschalten = async () => {
      if (s.aktiv && !await frage('Automatik ausschalten?', 'Danach gibt es keine automatischen Sicherungen und '
        + 'keine Warnungen mehr. Vorhandene Sicherungen bleiben erhalten.', 'Ausschalten')) return;
      await senden('/api/sicherung/aktiv', { aktiv: !s.aktiv }, 'PUT');
      melde(s.aktiv ? 'Automatik ausgeschaltet' : 'Automatik eingeschaltet');
      await neu();
    };

    return karte('Automatische Sicherung',
      h('p', { role: 'status' }, 'Automatik: ', s.aktiv ? h('span', { class: 'gruen' }, 'eingeschaltet')
        : 'ausgeschaltet. Bis sie eingerichtet ist, bitte regelmäßig von Hand sichern und die Datei extern kopieren.'),
      h('p', {}, `Letzte erfolgreiche automatische Sicherung: ${zeit(s.letzter_erfolg)}`),
      s.warnungen.map(w => h('div', { class: 'warnung' }, `⚠️ ${w}`)),
      !s.aktiv && s.aufraeumen && h('div', { class: 'warnung' }, `⚠️ ${s.aufraeumen}`),
      s.unbekannt > 0 && h('div', { class: 'warnung' }, `⚠️ Auf dem Ziel liegen ${s.unbekannt} automatische `
        + 'Sicherungen, die hier nicht erfasst sind, z. B. nach einer Wiederherstellung. FEE-Agent löscht sie nie.'),
      s.loeschung_offen > 0 && h('div', { class: 'warnung' }, h('strong', {}, 'Löschung in Sicherungen noch offen. '),
        `Am ${zeit(s.loeschung_am)} wurde zuletzt ein Fall endgültig gelöscht. ${s.loeschung_offen} erfasste `
        + 'automatische Sicherungen können gelöschte Fälle noch enthalten.'),
      h('p', { class: 'leise' }, 'Sicherungen von Hand, Offline-Kopien und andere Kopien kann FEE-Agent nicht erfassen. '
        + 'Auch sie können gelöschte Fälle enthalten.'),

      h('details', { open: !s.aktiv }, h('summary', {}, 'Einrichtung'),
        h('p', { class: 'leise' }, 'Die ausführliche Anleitung steht in docs/SICHERUNG.md.'),
        schritt(1, 'Sicherungsziel', s.ziel_am > 0,
          h('p', {}, s.ziel_pfad ? ['Ordner: ', h('strong', {}, s.ziel_pfad)]
            : 'FEE_BACKUP_EXTERN ist nicht gesetzt. Der Ordner lässt sich nur dort festlegen, nicht hier.'),
          s.ziel_am > 0 && h('p', { class: 'leise' }, `Zuletzt eingerichtet: ${zeit(s.ziel_am)}`),
          s.ziel_fehler && h('p', { class: 'rot', role: 'alert' }, s.ziel_fehler),
          s.ziel_laeuft && h('p', { role: 'status' }, 'Das Ziel wird gerade eingerichtet. Dauert es lange, antwortet '
            + 'das NAS vielleicht nicht. Seite später neu laden.'),
          s.ziel_pfad && !s.ziel_laeuft && knopf('Ziel einrichten', zielEinrichten)),
        schritt(2, 'Öffentlicher Schlüssel', !!s.fingerabdruck,
          s.fingerabdruck && [h('p', {}, 'Fingerabdruck: ', h('strong', {}, gruppen(s.fingerabdruck))),
            h('p', { class: 'leise' }, gueltig(s.ablauf))],
          h('details', { open: !s.fingerabdruck }, h('summary', {}, s.fingerabdruck ? 'Schlüssel ersetzen'
            : 'Schlüssel einfügen'), schluesselForm)),
        schritt(3, 'Kontrollcode', s.bestaetigt_am > 0,
          h('p', {}, s.bestaetigt_am ? `Zuletzt geprüft: ${zeit(s.bestaetigt_am)}`
            : 'Zeigt, dass Sie mit dem privaten Schlüssel wirklich entschlüsseln können.'),
          s.fingerabdruck && knopf('Neuen Code erzeugen', codeErzeugen),
          s.code_offen && formular({ class: 'zeile' }, async d => {
            try { await senden('/api/sicherung/code/pruefen', { code: d.code }); }
            catch (e) { if (e.status === 409) await neu(); throw e; }
            melde('Der Code stimmt');
            await neu();
          }, feld('Entschlüsselter Code', 'code', { required: true, maxlength: 100, autocomplete: 'off',
            spellcheck: 'false' }), h('button', { type: 'submit' }, 'Code prüfen'))),
        schritt(4, 'Einschalten', s.aktiv,
          !s.aktiv && s.hindernis && h('p', {}, `Noch nicht möglich: ${s.hindernis}.`),
          (s.aktiv || !s.hindernis) && knopf(s.aktiv ? 'Automatik ausschalten' : 'Automatik einschalten', umschalten,
            s.aktiv ? 'gefahr' : 'haupt'))),

      h('h3', {}, 'Letzte Läufe'),
      s.aktiv && h('div', { class: 'knoepfe' }, knopf('Jetzt automatisch sichern', async () => {
        await senden('/api/sicherung/jetzt');
        melde('Die Sicherung läuft im Hintergrund.');
        await neu();
      }, 'haupt'), knopf('Anzeige aktualisieren', neu)),
      tabelle(['Beginn', 'Auslöser', 'Ergebnis'], s.laeufe.map(l => [
        zeit(l.gestartet), l.art === 'zeitplan' ? 'Zeitplan' : 'Von Hand gestartet', stand(l)]),
      'Noch keine automatischen Sicherungen.'),

      h('h3', {}, 'Was geprüft wird und was nicht'),
      h('ul', {},
        h('li', {}, h('strong', {}, 'Geprüft vor dem Verschlüsseln: '), 'Die Sicherung wird vollständig entpackt. '
          + 'Alle Dateien, Prüfsummen und die Datenbank müssen stimmen.'),
        h('li', {}, h('strong', {}, 'Geprüft danach: '), 'Die Datei ist nur für den gespeicherten Schlüssel '
          + 'verschlüsselt. Die Kopie auf dem Ziel wird neu gelesen und verglichen.'),
        h('li', {}, h('strong', {}, 'Nicht geprüft: '), 'ob sich die fertige Datei entschlüsseln und wiederherstellen '
          + 'lässt. Der private Schlüssel ist nie auf diesem Rechner. Bitte jedes Vierteljahr auf dem Schlüsselgerät testen.')),
      h('p', { class: 'leise' }, `Aufbewahrung: Nach einer erfolgreichen Sicherung löscht FEE-Agent automatische `
        + `Sicherungen, die älter als ${s.tage} Tage sind. Die ${s.mindestens} neuesten guten bleiben immer. Sind diese `
        + 'nicht in Ordnung, wird nichts gelöscht. Pausen von mehr als 72 Stunden zwischen zwei Sicherungen zählen '
        + 'nicht mit. Deshalb bleiben manche länger.'));
  });
}
