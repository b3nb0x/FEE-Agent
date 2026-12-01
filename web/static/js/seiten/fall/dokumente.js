import { bereich, datum, feld, formular, h, istAdmin, karte, knopf, melde, senden, tabelle } from '../../kern.js';
import { kopie, uebergabeKnopf } from '../paperless.js';

export default async function dokumente({ url, lesen, aktiv }) {
  const text = h('div');
  const liste = await bereich(async neu => karte('Dokumente',
    tabelle(['Datei', 'Hinzugefügt', 'Größe', ''], (await lesen(url('dokumente'))).map(d => [
      [h('strong', {}, d.name), kopie(d.paperless)], datum(d.datum), `${Math.ceil(d.bytes / 1024)} KB`,
      h('div', { class: 'knoepfe' },
        h('a', { class: 'knopf', href: url('dokumente', d.name), download: d.name }, 'Original'),
        d.text ? knopf('Text', async () => {
          const r = await lesen(url('dokumente', d.name, 'text'));
          text.replaceChildren(karte(`Text: ${d.name}`, h('pre', { tabindex: 0 }, r.text)));
          text.scrollIntoView();
        }) : h('span', { class: 'rot' }, 'Kein Text erkannt'),
        istAdmin() && uebergabeKnopf(d.paperless,
          url('paperless') + '?name=' + encodeURIComponent(d.name), neu))]), 'Noch keine Dokumente.'),
    h('p', {}, knopf('Liste aktualisieren', neu))));
  const ergebnis = h('div', { role: 'status' });
  return h('div', {},
    karte('Dokument hinzufügen',
      h('p', { class: 'leise' }, 'PDF, Scan, Bild, Word, Excel, Text, E-Mail (.eml) oder XML (E-Rechnung), '
        + 'höchstens 50 MB. In XML-Dateien werden nur Daten direkt nach dem Wort „Frist“ erkannt. '
        + 'Erkannte Fristen sind Vorschläge und müssen geprüft werden.'),
      formular({ class: 'zeile' }, async (_, form) => {
        const daten = new FormData(form);
        const name = daten.get('file').name;
        ergebnis.replaceChildren('Wird gelesen … Bei Scans kann das einige Minuten dauern.');
        try {
          const r = await senden(url('documents'), daten);
          form.reset();
          const probleme = r.anhaenge_fehler || [];
          melde(r.hinweis ? `„${name}" gespeichert` : `„${name}" verarbeitet`);
          if (probleme.length) melde(`⚠️ „${name}": ${probleme.length} Anhang/Anhänge nicht lesbar. Bitte selbst prüfen!`, true);
          if (!aktiv()) return;
          ergebnis.replaceChildren(...(r.hinweis ? [h('div', { class: 'warnung' }, r.hinweis)] : []), ...(probleme.length ? [h('div', { class: 'warnung' },
            'Nicht lesbare Anhänge (Fristen selbst prüfen): ' + probleme.join('; '))] : []));
          liste.querySelector('section > p:last-child button')?.click();
        } catch (e) {
          ergebnis.replaceChildren();
          throw new Error(`„${name}" konnte nicht gelesen werden: ${e.message}`);
        }
      }, feld('Datei', 'file', { type: 'file', required: true }),
      h('button', { type: 'submit', class: 'haupt' }, 'Hinzufügen')), ergebnis),
    liste, text);
}
