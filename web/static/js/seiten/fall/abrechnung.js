// Zeiten, Rechnungsempfänger und Rechnungen
import { bereich, datum, euro, feld, formular, frage, h, heute, istAdmin, karte, knopf, melde, senden,
  tabelle } from '../../kern.js';

const stunden = min => `${(min / 60).toLocaleString('de-DE', { maximumFractionDigits: 2 })} Std.`;
const ZAHLUNG = { offen: 'Offen', bezahlt: 'Bezahlt', mahnung: 'Mahnung' };

const zeiten = ({ url, lesen }, rechnungenNeu) => bereich(async neu => {
  const { eintraege, summe } = await lesen(url('zeiten'));
  return karte('Zeiten',
    formular({ class: 'zeile' }, async d => {
      await senden(url('zeiten'), { ...d, minuten: Number(d.minuten) });
      await neu();
    }, feld('Datum', 'datum', { type: 'date', value: heute(), required: true }),
    feld('Minuten', 'minuten', { type: 'number', min: 1, max: 1440, required: true }),
    feld('Tätigkeit', 'text', { required: true, maxlength: 500 }),
    h('button', { type: 'submit' }, 'Eintragen')),
    tabelle(['Datum', 'Dauer', 'Tätigkeit', ''], eintraege.map(z => [
      datum(z.datum), `${z.minuten} Min.`, z.text,
      z.abgerechnet ? h('span', { class: 'gruen' }, 'Freigegeben') : istAdmin() && knopf('Löschen', async () => {
        if (!await frage('Zeit löschen', `${datum(z.datum)}: ${z.text}`, 'Löschen')) return;
        await senden(url('zeiten', z.id), undefined, 'DELETE');
        await neu();
      })]), 'Noch keine Zeiten.'),
    h('p', { class: 'leise' }, `Offen: ${stunden(summe.offen_min)} · Freigegeben: ${stunden(summe.abgerechnet_min)}`),
    istAdmin() && summe.offen_min > 0 && knopf('Offene Zeiten für die Rechnung freigeben', async () => {
      if (!await frage('Zeiten freigeben', 'Freigegebene Zeiten lassen sich nicht mehr löschen.', 'Freigeben')) return;
      await senden(url('zeiten', 'abrechnen'));
      await neu();
      await rechnungenNeu();
    }));
});

async function empfaenger({ url, lesen }) {
  const e = await lesen(url('empfaenger'));
  return karte('Rechnungsempfänger',
    h('p', { class: 'leise' }, 'Vor dem Erstellen speichern: Die Daten werden fest in die Rechnung übernommen. '
      + 'Für die XRechnung ist die E-Mail nötig, bei Behörden meist die Leitweg-ID.'),
    formular({}, async d => { await senden(url('empfaenger'), d, 'PUT'); melde('Empfänger gespeichert'); },
      h('div', { class: 'zeile' }, [['name', 'Name'], ['strasse', 'Straße und Nr.'], ['plz', 'PLZ'], ['ort', 'Ort'],
        ['email', 'E-Mail'], ['referenz', 'Referenz / Leitweg-ID']].map(([k, t]) => feld(t, k, { value: e[k] }))),
      h('button', { type: 'submit' }, 'Empfänger speichern')));
}

function rechnungen({ url, lesen }, setzeNeu) {
  return bereich(async neu => {
    setzeNeu(neu);
    const alle = await lesen(url('rechnungen'));
    const zahlung = (r, status) => knopf(ZAHLUNG[status], async () => {
      await senden(url('rechnungen', r.id, 'zahlung') + '?status=' + status);
      await neu();
    });
    return karte('Rechnungen',
      istAdmin() && formular({ class: 'zeile' }, async d => {
        if (!await frage('Rechnung erstellen', 'Aus allen freigegebenen, noch nicht berechneten Zeiten.\n'
          + 'Die Rechnung lässt sich danach nicht ändern oder löschen. Storno gibt es noch nicht.',
        'Rechnung erstellen', 'haupt')) return;
        const r = await senden(url('rechnungen'), { stundensatz: d.stundensatz });
        melde(`Rechnung ${r.nummer} erstellt`);
        await neu();
      }, feld('Stundensatz netto in € (leer = aus den Einstellungen)', 'stundensatz',
        { inputmode: 'decimal', placeholder: 'z. B. 180,00' }),
      h('button', { type: 'submit', class: 'haupt' }, 'Rechnung erstellen')),
      tabelle(['Nummer', 'Datum', 'Netto', 'Status', ''], alle.map(r => [
        h('strong', {}, r.nummer), datum(r.datum), euro(r.betrag),
        [ZAHLUNG[r.zahlstatus] || 'Offen', r.gezahlt_am && ` (${datum(r.gezahlt_am)})`],
        h('div', { class: 'knoepfe' },
          h('a', { class: 'knopf', href: url('rechnungen', r.id, 'druck'), target: '_blank', rel: 'noopener' }, 'Drucken'),
          knopf('XRechnung (ungeprüft)', async () => {
            if (!await frage('Ungeprüfte XRechnung', 'Das Format wurde noch nicht mit dem offiziellen KoSIT-Validator '
              + 'geprüft.\nDatei erst nach einer eigenen erfolgreichen Prüfung versenden.', 'Herunterladen', 'haupt')) return;
            const a = await fetch(url('rechnungen', r.id, 'xrechnung'));
            if (!a.ok) throw new Error((await a.json()).detail);
            const ziel = URL.createObjectURL(await a.blob());
            h('a', { href: ziel, download: `${r.nummer}-xrechnung-ungeprueft.xml` }).click();
            setTimeout(() => URL.revokeObjectURL(ziel), 10000);
          }),
          istAdmin() && Object.keys(ZAHLUNG).filter(s => s !== (r.zahlstatus || 'offen')).map(s => zahlung(r, s)))]),
      'Noch keine Rechnungen.'));
  });
}

export default async function abrechnung(ctx) {
  let rechnungenNeu = async () => {};
  const r = await rechnungen(ctx, neu => { rechnungenNeu = neu; });
  return h('div', {}, await zeiten(ctx, () => rechnungenNeu()), istAdmin() && await empfaenger(ctx), r);
}
