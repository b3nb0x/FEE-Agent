// Zeiten, Rechnungsempfänger und Rechnungen
import { bereich, datum, euro, feld, formular, frage, h, heute, istAdmin, karte, knopf, kosit, melde, menue, plus, senden,
  tabelle } from '../../kern.js';

const stunden = min => `${(min / 60).toLocaleString('de-DE', { maximumFractionDigits: 2 })} Std.`;
const ZAHLUNG = { offen: 'Offen', bezahlt: 'Bezahlt', mahnung: 'Mahnung' };
const ALS = { offen: 'Wieder offen', bezahlt: 'Als bezahlt markieren', mahnung: 'Mahnung vermerken' };
// Nur eine akzeptierte Datei gilt als geprüft. Der Server nennt das Ergebnis im Dateinamen.
const WARNUNG = {
  abgelehnt: ['Abgelehnte XRechnung', 'Der KoSIT-Validator hat diese Datei abgelehnt. Nicht versenden, '
    + 'erst die Meldungen klären.'],
  ungeprueft: ['Ungeprüfte XRechnung', 'Die Datei konnte nicht mit dem offiziellen KoSIT-Validator geprüft '
    + 'werden.\nDatei erst nach einer eigenen erfolgreichen Prüfung versenden.'],
};

const zeiten = ({ url, lesen }, rechnungenNeu) => bereich(async neu => {
  const { eintraege, summe } = await lesen(url('zeiten'));
  return karte('Zeiten',
    formular({ class: 'zeile' }, async d => {
      await senden(url('zeiten'), { ...d, minuten: Number(d.minuten) });
      melde('Zeit erfasst');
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
        melde('Zeit gelöscht');
        await neu();
      }, 'gefahr', `${datum(z.datum)} ${z.text}`)]), 'Noch keine Zeiten.'),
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
      + 'Für die XRechnung (elektronische Rechnung als XML-Datei) ist die E-Mail nötig, bei Behörden meist die '
      + 'Leitweg-ID: eine Kennung, die Ihnen die Behörde mitteilt.'),
    formular({}, async d => { await senden(url('empfaenger'), d, 'PUT'); melde('Empfänger gespeichert'); },
      h('div', { class: 'zeile' }, [['name', 'Name'], ['strasse', 'Straße und Nr.'], ['plz', 'PLZ'], ['ort', 'Ort'],
        ['email', 'E-Mail'], ['referenz', 'Referenz / Leitweg-ID']].map(([k, t]) => feld(t, k, { value: e[k] }))),
      h('button', { type: 'submit' }, 'Empfänger speichern')));
}

const ART = { rechnung: 'Rechnung', vorschuss: 'Vorschuss', storno: 'Storno' };
const AUSLAGEN = ['Fahrtkosten Kfz (Nr. 7003 VV RVG)', 'Fahrtkosten andere Verkehrsmittel (Nr. 7004 VV RVG)',
  'Tage- und Abwesenheitsgeld (Nr. 7005 VV RVG)', 'Dokumentenpauschale Kopien (Nr. 7000 VV RVG)'];

// Eine weitere Position. Bei RVG rechnet der Server den Betrag aus Satz und Gegenstandswert.
function posten(art) {
  const felder = {
    auslage: [feld('Auslage', 'text', { list: 'auslagen', required: true, maxlength: 300 }),
      feld('Betrag netto in €', 'betrag', { inputmode: 'decimal', required: true, placeholder: 'z. B. 12,60' })],
    vorschuss: [feld('Vorschuss für', 'text', { required: true, maxlength: 300, value: 'Vorschuss nach § 9 RVG' }),
      feld('Betrag netto in €', 'betrag', { inputmode: 'decimal', required: true })],
    rvg: [feld('VV-Nr.', 'vv', { required: true, pattern: '[0-9]{4}', placeholder: '3100', size: 5 }),
      feld('Gebühr', 'text', { required: true, maxlength: 300, placeholder: 'Verfahrensgebühr' }),
      feld('Satz', 'satz', { inputmode: 'decimal', required: true, placeholder: '1,3', size: 4 }),
      feld('Gegenstandswert in €', 'wert', { inputmode: 'decimal', required: true, placeholder: 'z. B. 5.000' })],
  }[art];
  const zeile = h('div', { class: 'zeile posten', 'data-art': art }, felder,
    knopf('Entfernen', () => zeile.remove()));
  return zeile;
}

const postenLesen = form => [...form.querySelectorAll('.posten')].map(z => Object.fromEntries(
  [['art', z.dataset.art], ...[...z.querySelectorAll('[name]')].map(x => [x.name, x.value])]));

function erstellen(url, alle, neu) {
  const vorschuesse = alle.filter(r => r.art === 'vorschuss' && r.zahlstatus === 'bezahlt'
    && !r.storniert_durch && !r.angerechnet_in);
  const liste = h('div', {});
  const nurRechnung = h('div', {},
    h('div', { class: 'zeile' }, feld('Freigegebene Zeiten übernehmen', 'zeiten', { type: 'checkbox', checked: true }),
      feld('Stundensatz netto in € (leer = aus den Einstellungen)', 'stundensatz',
        { inputmode: 'decimal', placeholder: 'z. B. 180,00' })),
    vorschuesse.length > 0 && h('fieldset', {}, h('legend', {}, 'Bezahlte Vorschüsse anrechnen (Schlussrechnung)'),
      vorschuesse.map(v => feld(`${v.nummer} vom ${datum(v.datum)}: ${euro(v.brutto)} brutto`, `v${v.id}`,
        { type: 'checkbox', 'data-id': v.id }))));
  const knopfVorschuss = knopf('Vorschussbetrag hinzufügen', () => liste.append(posten('vorschuss')));
  knopfVorschuss.hidden = true;
  const art = feld('Art', 'art', { optionen: [['rechnung', 'Rechnung'], ['vorschuss', 'Vorschussrechnung (§ 9 RVG)']],
    onchange: e => {
      const vorschuss = e.target.value === 'vorschuss';
      nurRechnung.hidden = vorschuss;
      knopfVorschuss.hidden = !vorschuss;
    } });
  return formular({}, async (d, form) => {
    const vorschuss = d.art === 'vorschuss';
    const body = { art: d.art, zeiten: !vorschuss && d.zeiten, stundensatz: d.stundensatz, pauschale: d.pauschale,
      positionen: postenLesen(form),
      vorschuesse: vorschuss ? [] : [...form.querySelectorAll('[data-id]')].filter(x => x.checked).map(x => Number(x.dataset.id)) };
    if (!await frage(vorschuss ? 'Vorschussrechnung erstellen' : 'Rechnung erstellen',
      (body.zeiten ? 'Mit allen freigegebenen, noch nicht berechneten Zeiten.\n' : '')
      + 'Die Rechnung lässt sich danach nicht ändern oder löschen, nur stornieren.',
      'Erstellen', 'haupt')) return;
    const r = await senden(url('rechnungen'), body);
    melde(r.kosit?.status === 'abgelehnt' ? `Rechnung ${r.nummer} erstellt, aber die E-Rechnung wurde abgelehnt`
      : `Rechnung ${r.nummer} erstellt`, r.kosit?.status === 'abgelehnt');
    await neu();
  }, art, nurRechnung,
  h('datalist', { id: 'auslagen' }, AUSLAGEN.map(t => h('option', { value: t }))),
  liste,
  h('div', { class: 'knoepfe' }, knopf('Auslage hinzufügen', () => liste.append(posten('auslage'))),
    knopf('RVG-Gebühr hinzufügen', () => liste.append(posten('rvg'))), knopfVorschuss),
  feld('Pauschale Nr. 7002 VV RVG (20 % der RVG-Gebühren dieser Rechnung, höchstens 20 €)', 'pauschale',
    { type: 'checkbox' }),
  h('p', { class: 'leise' }, 'Die Pauschale wird nur aus den RVG-Gebühren berechnet, nicht aus dem Zeithonorar '
    + '(dort gilt die Vergütungsvereinbarung). Auslagen sind umsatzsteuerpflichtig wie die Rechnung. '
    + 'Durchlaufende Posten (z. B. verauslagte Gerichtskosten) bitte nicht hier abrechnen. '
    + 'Die steuerliche und berufsrechtliche Prüfung bleibt bei Ihnen.'),
  h('button', { type: 'submit', class: 'haupt' }, 'Rechnung erstellen'));
}

function rechnungen({ url, lesen }, setzeNeu) {
  return bereich(async neu => {
    setzeNeu(neu);
    const alle = await lesen(url('rechnungen'));
    const zahlung = (r, status) => knopf(ALS[status], async () => {
      await senden(url('rechnungen', r.id, 'zahlung') + '?status=' + status);
      melde(status === 'bezahlt' ? `Zahlung für Rechnung ${r.nummer} vermerkt` : `Rechnung ${r.nummer}: ${ZAHLUNG[status]}`);
      await neu();
    }, '', `Rechnung ${r.nummer}`);
    const storno = r => knopf('Stornieren', async () => {
      const bezahlt = r.zahlstatus === 'bezahlt' ? '\nDie Rechnung ist bezahlt: Rückzahlung selbst veranlassen.' : '';
      if (!await frage('Rechnung stornieren', `Zu ${r.nummer} wird eine Stornorechnung mit neuer Nummer erstellt. `
        + `Das Original bleibt erhalten, seine Zeiten werden wieder frei.${bezahlt}`, 'Stornieren')) return;
      const s = await senden(url('rechnungen', r.id, 'storno'));
      melde(s.warnung || `Stornorechnung ${s.nummer} erstellt`, !!s.warnung);
      await neu();
    }, 'gefahr');
    const status = r => r.art === 'storno' ? `Storno zu ${r.storno_zu}`
      : r.storniert_durch ? `Storniert durch ${r.storniert_durch}`
        : [ZAHLUNG[r.zahlstatus] || 'Offen', r.gezahlt_am && ` (${datum(r.gezahlt_am)})`,
          r.angerechnet_in && `, angerechnet in ${r.angerechnet_in}`];
    const offenBearbeitbar = r => istAdmin() && r.art !== 'storno' && !r.storniert_durch && !r.angerechnet_in;
    return h('section', { class: 'karte offen' }, h('h2', {}, 'Rechnungen'),
      tabelle(['Nummer', 'Art', 'Datum', 'Netto', 'Status', 'E-Rechnung', ''], alle.map(r => [
        h('strong', {}, r.nummer), ART[r.art] || 'Rechnung', datum(r.datum),
        euro(r.art === 'storno' ? -r.betrag : r.betrag), status(r),
        kosit(r.kosit),
        h('div', { class: 'knoepfe' },
          h('a', { class: 'knopf', href: url('rechnungen', r.id, 'druck'), target: '_blank', rel: 'noopener',
            'aria-label': `Drucken: Rechnung ${r.nummer}` }, 'Drucken'),
          // Der häufigste Schritt steht sichtbar vor dem Menü
          offenBearbeitbar(r) && r.zahlstatus !== 'bezahlt' && zahlung(r, 'bezahlt'),
          menue(`Aktionen für Rechnung ${r.nummer}`, knopf('XRechnung herunterladen', async () => {
            const a = await fetch(url('rechnungen', r.id, 'xrechnung'));
            if (!a.ok) throw new Error((await a.json()).detail);
            const name = /filename="([^"]+)"/.exec(a.headers.get('content-disposition'))[1];
            const art = name.endsWith('-abgelehnt.xml') ? 'abgelehnt' : name.endsWith('-ungeprueft.xml') ? 'ungeprueft' : '';
            if (art && !await frage(...WARNUNG[art], 'Trotzdem herunterladen', 'haupt')) return neu();
            const ziel = URL.createObjectURL(await a.blob());
            h('a', { href: ziel, download: name }).click();
            setTimeout(() => URL.revokeObjectURL(ziel), 10000);
          }),
          // Storniert: erledigt; angerechnet: lehnt der Server ab (erst die Schlussrechnung stornieren)
          offenBearbeitbar(r) && Object.keys(ZAHLUNG)
            .filter(s => s !== (r.zahlstatus || 'offen') && s !== 'bezahlt')
            .map(s => zahlung(r, s)),
          offenBearbeitbar(r) && storno(r)))]),
      'Noch keine Rechnungen.'),
      alle.length > 0 && h('p', { class: 'leise' }, 'Unter „Mehr“: XRechnung herunterladen (die Rechnung als '
        + 'XML-Datei, die Behörden und viele Firmen verlangen)' + (istAdmin() ? ', Mahnung vermerken und Stornieren.' : '.')),
      !istAdmin() && h('p', { class: 'leise' }, 'Rechnungen erstellen, Zahlungen vermerken und Zeiten löschen darf '
        + 'nur ein Admin.'),
      istAdmin() && h('details', { class: 'neu-rechnung', open: !alle.length },
        h('summary', {}, plus('Neue Rechnung erstellen')), erstellen(url, alle, neu)));
  });
}

export default async function abrechnung(ctx) {
  let rechnungenNeu = async () => {};
  const r = await rechnungen(ctx, neu => { rechnungenNeu = neu; });
  return h('div', {}, await zeiten(ctx, () => rechnungenNeu()), istAdmin() && await empfaenger(ctx), r);
}
