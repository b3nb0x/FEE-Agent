import { bereich, datum, dialog, feld, formular, frage, h, istAdmin, karte, knopf, melde, senden,
  tabelle } from '../../kern.js';
import { kopie, uebergabeKnopf } from '../paperless.js';

// Fristen mit KI suchen: gleiche Ziele und Freigaben wie die KI-Analyse
async function kiFristen({ url, lesen, aktiv }, name, ausgabe) {
  const st = await lesen(url('ki-freigabe'));
  const { lokal, cloud } = st.ziele;
  const ort = z => [z.host, z.modell && `Modell ${z.modell}`].filter(Boolean).join(', ');
  const auswahl = [!lokal.grund && ['lokal', `Lokal (${ort(lokal)})`], st.aktiv && ['cloud', `Cloud (${ort(st)})`]]
    .filter(Boolean);
  if (!auswahl.length) {
    throw new Error(`Zurzeit ist keine KI nutzbar. Lokal: ${lokal.grund} Cloud: ${cloud.grund
      || 'Dieser Fall ist nicht freigegeben.'}`);
  }
  const d = await dialog('Fristen mit KI suchen', [
    h('p', {}, `Die KI liest den Text von „${name}" (höchstens 15.000 Zeichen) und schlägt Fristen vor. `
      + 'FEE-Agent übernimmt nur Vorschläge, deren Zitat wörtlich im Text steht, und rechnet Dauern selbst. '
      + 'Sie erscheinen unter Fristen als „KI, ungeprüft“, nie im Portal.'),
    feld('KI-Modell', 'ziel', { optionen: lokal.grund ? [['', 'Bitte wählen …'], ...auswahl] : auswahl, required: true })],
  { ok: 'Fristen suchen' });
  if (!d) return;
  const wolke = d.ziel === 'cloud';
  if (wolke && !await frage('Dokument an ein Cloud-Modell senden?', `Der Text von „${name}" geht an ${ort(st)}.\n`
    + 'Nur fortfahren, wenn Verschwiegenheitspflicht und Datenschutz geklärt sind.', 'Senden und suchen')) return;
  const { id } = await senden(url('dokumente', name, 'ki-fristen'),
    { ziel: d.ziel, extern_ok: wolke, freigabe_id: wolke ? st.id : null });
  for (;;) {
    const a = await lesen(url('analysen', id));
    if (!aktiv()) return;
    const laeuft = a.status === 'wartet' || a.status === 'laeuft';
    ausgabe.replaceChildren(karte(`Fristen mit KI: ${name}`, h('p', { role: 'status' },
      laeuft ? (a.status === 'wartet' ? 'Wartet auf eine andere KI-Anfrage …' : 'Die KI liest das Dokument … '
        + 'Lokal kann das einige Minuten dauern.') : a.status === 'fertig' ? 'Fertig.' : 'Nicht fertig geworden.'),
    a.fehler && h('p', { class: 'rot' }, a.fehler),
    a.ergebnis && [h('div', { class: 'warnung' }, 'KI-Vorschläge. Jede Frist mit dem Original vergleichen.'),
      h('pre', { tabindex: 0 }, a.ergebnis)]));
    if (!laeuft) return;
    await new Promise(ok => setTimeout(ok, 3000));
  }
}

export default async function dokumente(ctx) {
  const { url, lesen, aktiv } = ctx;
  const text = h('div');
  const kiAusgabe = h('div');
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
        d.text && !/\.xml$/i.test(d.name) && knopf('Fristen mit KI suchen', async () => {
          await kiFristen(ctx, d.name, kiAusgabe);
          kiAusgabe.scrollIntoView();
        }),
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
    liste, kiAusgabe, text);
}
