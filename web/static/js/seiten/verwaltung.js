// Einstellungen, Nutzer, Sicherung und Protokoll (nur Admin)
import { bereich, datum, dialog, entwuerfe, feld, formular, frage, h, karte, knopf, melde, senden, tabelle,
  werte } from '../kern.js';
import { protokolltabelle } from './fall/protokoll.js';

const ANBIETER = [['', 'Vorlage wählen …'], ['http://localhost:1234/v1', 'LM Studio (dieser Rechner)'],
  ['http://localhost:8080/v1', 'llama.cpp (dieser Rechner)'], ['http://localhost:11434/v1', 'Ollama (dieser Rechner)'],
  ['http://ollama:11434/v1', 'Ollama (Docker)'], ['https://api.mistral.ai/v1', 'Mistral (Cloud)'],
  ['https://api.openai.com/v1', 'OpenAI (Cloud)'], ['https://api.anthropic.com/v1/', 'Claude (Cloud)'],
  ['https://openrouter.ai/api/v1', 'OpenRouter (Cloud)']];
const KANZLEI = [['name', 'Kanzleiname'], ['strasse', 'Straße und Nr.'], ['plz', 'PLZ'], ['ort', 'Ort'],
  ['ansprechpartner', 'Ansprechpartner'], ['telefon', 'Telefon'], ['email', 'E-Mail'], ['iban', 'IBAN'],
  ['steuernummer', 'Steuernummer'], ['ust_id', 'USt-IdNr.']];

async function modell({ lesen }) {
  const s = await lesen('/api/settings');
  const modelle = h('datalist', { id: 'modelle' });
  const form = formular({}, async d => {
    await senden('/api/settings', { endpoint: d.endpoint, model: d.model, api_key: d.api_key,
      stundensatz: d.stundensatz });
    melde('Einstellungen gespeichert');
  },
  feld('Anbieter', 'anbieter', { optionen: ANBIETER, onchange: e => {
    if (!e.target.value) return;
    const f = e.target.form.elements;
    // Schlüssel nie versehentlich an einen anderen Anbieter schicken
    if (f.endpoint.value !== e.target.value) f.api_key.value = '';
    f.endpoint.value = e.target.value;
  } }),
  feld('Adresse (Endpoint)', 'endpoint', { value: s.endpoint, required: true, type: 'url' }),
  feld('Modell', 'model', { value: s.model, required: true, list: 'modelle' }), modelle,
  feld('API-Key', 'api_key', { value: s.api_key, type: 'password', autocomplete: 'off' }),
  feld('Stundensatz netto in € (Standard für Rechnungen)', 'stundensatz',
    { value: s.stundensatz, inputmode: 'decimal' }),
  h('div', { class: 'knoepfe' }, h('button', { type: 'submit', class: 'haupt' }, 'Speichern'),
    knopf('Modelle laden', async () => {
      const { endpoint, api_key } = werte(form);
      const namen = await senden('/api/models', { endpoint, api_key, model: '' });
      modelle.replaceChildren(...namen.map(n => h('option', { value: n })));
      melde(`${namen.length} Modelle gefunden. Sie erscheinen im Feld „Modell".`);
    }),
    knopf('Verbindung testen', async () => {
      const { endpoint, api_key, model } = werte(form);
      const r = await senden('/api/test', { endpoint, api_key, model });
      if (!r.ok) throw new Error(`Keine Verbindung: ${r.fehler}`);
      melde(`Verbindung klappt. Antwort: ${r.antwort}`);
    })));
  return karte('KI-Modell und Stundensatz',
    s.extern !== false && h('div', { class: 'warnung' }, '⚠️ Ein Cloud-Modell ist eingestellt. Vor der Nutzung mit '
      + 'echten Mandaten § 203 StGB, § 43e BRAO und den Datenschutz klären.'), form);
}

async function kanzlei({ lesen }, gespeichert) {
  const k = await lesen('/api/kanzlei');
  return karte('Kanzlei und Rechnungen',
    h('p', { class: 'leise' }, 'Steuernummer oder USt-IdNr. ist Pflicht. Nur für deutsche Kanzleien und Empfänger. '
      + 'Die richtige Umsatzsteuer steuerlich klären.'),
    formular({}, async d => {
      await senden('/api/kanzlei', { ...d, zahlungsziel: Number(d.zahlungsziel) }, 'PUT');
      melde('Kanzleidaten gespeichert');
      await gespeichert();
    }, h('div', { class: 'zeile' }, KANZLEI.map(([n, t]) => feld(t, n, { value: k[n] })),
      feld('Zahlungsziel in Tagen', 'zahlungsziel', { type: 'number', min: 0, max: 365, value: k.zahlungsziel, required: true }),
      feld('Umsatzsteuer', 'steuer', { value: k.steuer, optionen: [['', 'Bitte wählen'],
        ['19', '19 % Umsatzsteuer'], ['klein', 'Kleinunternehmer (§ 19 UStG)']] })),
    h('button', { type: 'submit', class: 'haupt' }, 'Kanzleidaten speichern')));
}

const DATENSCHUTZ = '#datenschutz';  // Entwurfsschlüssel; „#" kommt in Kurznamen nicht vor

async function datenschutz({ lesen }, setzeNeu) {
  const hinweistext = text => h('pre', { tabindex: 0, role: 'region', 'aria-label': 'Datenschutzhinweis' }, text);
  const { vorlage } = await lesen('/api/datenschutz');
  let liste = async () => {};
  const form = formular({}, async d => {
    const { id } = await senden('/api/datenschutz', { text: d.text });
    if (form.elements.text.value === d.text) entwuerfe.delete(DATENSCHUTZ);  // sonst wurde weitergeschrieben
    melde(`Entwurf als Fassung ${id} gespeichert`);
    await liste();
  }, feld('Text bearbeiten', 'text', { art: 'textarea', rows: 18, maxlength: 50000, required: true,
    value: entwuerfe.get(DATENSCHUTZ) ?? vorlage,
    oninput: e => entwuerfe.set(DATENSCHUTZ, e.target.value) }),
  h('div', { class: 'knoepfe' }, h('button', { type: 'submit' }, 'Als neuen Entwurf speichern'),
    knopf('Vorlage laden', async () => uebernehmen((await lesen('/api/datenschutz')).vorlage))));

  async function uebernehmen(text) {
    if (entwuerfe.has(DATENSCHUTZ) && !await frage('Text ersetzen',
      'Dein nicht gespeicherter Text geht verloren.', 'Ersetzen')) return;
    entwuerfe.delete(DATENSCHUTZ);
    form.elements.text.value = text;
    form.elements.text.focus();
  }

  const fassungen = await bereich(async neu => {
    liste = neu;
    setzeNeu(neu);
    const d = await lesen('/api/datenschutz');
    const freigeben = async f => {
      const r = await dialog(`Fassung ${f.id} freigeben`, [
        h('div', { class: 'warnung' }, 'Das Anfrageformular wird damit eingeschaltet und zeigt diesen Text. '
          + 'FEE-Agent prüft ihn nicht rechtlich.'),
        hinweistext(f.text),
        feld('Dieser Text wurde rechtlich geprüft.', 'geprueft', { type: 'checkbox', required: true })],
      { ok: 'Freigeben' });
      if (!r) return;
      await senden('/api/datenschutz/freigeben', { id: f.id, geprueft: r.geprueft });
      melde('Freigegeben. Das Anfrageformular ist eingeschaltet.');
      await neu();
    };
    const stand = f => f.id === d.aktiv ? h('span', { class: 'gruen' }, `Aktiv seit ${datum(f.freigegeben_am)}`)
      : f.freigegeben_am ? `${datum(f.freigegeben_am)} bis ${datum(f.deaktiviert_am)} aktiv`
        : /\[\[|\]\]/.test(f.text) ? 'Entwurf, Platzhalter offen' : 'Entwurf';
    return h('div', {},
      h('p', { role: 'status' }, 'Anfrageformular: ', d.aktiv
        ? h('span', { class: 'gruen' }, `eingeschaltet (Fassung ${d.aktiv})`)
        : h('span', { class: 'rot' }, 'ausgeschaltet')),
      d.geaendert.length > 0 && h('div', { class: 'warnung' }, '⚠️ Diese Kanzleidaten wurden nach der Freigabe '
        + `geändert: ${d.geaendert.join(', ')}. Der freigegebene Text bleibt unverändert. Bitte prüfen, ob eine `
        + 'neue Fassung nötig ist.'),
      d.aktiv && h('p', {}, knopf('Anfrageformular ausschalten', async () => {
        if (!await frage('Anfrageformular ausschalten', 'Neue Online-Anfragen sind dann nicht mehr möglich. '
          + 'Zum Einschalten muss eine neue Fassung freigegeben werden.', 'Ausschalten')) return;
        await senden('/api/datenschutz/deaktivieren');
        melde('Anfrageformular ausgeschaltet');
        await neu();
      }, 'gefahr')),
      tabelle(['Fassung', 'Erstellt', 'Stand', ''], d.fassungen.map(f => [
        h('strong', {}, `Fassung ${f.id}`), `${datum(f.erstellt_am)}, ${f.erstellt_von}`,
        [stand(f), f.freigegeben_von && `, freigegeben von ${f.freigegeben_von}`],
        h('div', { class: 'knoepfe' },
          knopf('Ansehen', () => dialog(`Fassung ${f.id}`, hinweistext(f.text), { ok: 'Schließen' })),
          knopf('In den Editor laden', () => uebernehmen(f.text)),
          !f.freigegeben_am && !/\[\[|\]\]/.test(f.text) && knopf('Freigeben', () => freigeben(f)))]),
      'Noch keine Fassungen.'));
  });
  return karte('Datenschutzhinweis für Online-Anfragen',
    h('p', { class: 'leise' }, 'Das Anfrageformular ist aus, bis ein Admin einen rechtlich geprüften Text freigibt. '
      + 'Die Vorlage ist nur ein Entwurf. Alle Platzhalter in [[ ]] müssen vor der Freigabe ersetzt oder gestrichen sein. '
      + 'Gespeicherte Fassungen ändern sich nie.'),
    fassungen, form);
}

const nutzer = ({ lesen }) => bereich(async neu => karte('Nutzer',
  h('p', { class: 'leise' }, 'Nur freigegebene Linux-Konten können sich anmelden. Änderungen gelten sofort. '
    + 'Das Linux-Konto selbst bleibt unverändert.'),
  tabelle(['Konto', 'Rolle', ''], Object.entries(await lesen('/api/users')).map(([name, { role }]) => [
    h('strong', {}, name), role,
    h('div', { class: 'knoepfe' },
      knopf(role === 'admin' ? 'Admin-Rechte entziehen' : 'Zum Admin machen', async () => {
        const rolle = role === 'admin' ? 'nutzer' : 'admin';
        if (!await frage('Rolle ändern', `„${name}" wird ${rolle}.`, 'Ändern')) return;
        await senden('/api/users/role', { username: name, role: rolle });
        await neu();
      }),
      knopf('Zugriff entziehen', async () => {
        if (!await frage('Zugriff entziehen', `„${name}" kann sich dann nicht mehr anmelden.`, 'Entziehen')) return;
        await senden('/api/users/remove', { username: name, role: '' });
        await neu();
      }, 'gefahr'))]), ''),
  formular({ class: 'zeile' }, async d => { await senden('/api/users', d); await neu(); },
    feld('Linux-Konto', 'username', { required: true, autocomplete: 'off' }),
    feld('Rolle', 'role', { optionen: [['nutzer', 'nutzer'], ['admin', 'admin']] }),
    h('button', { type: 'submit' }, 'Freigeben'))));

const sicherung = ({ lesen }) => karte('Sicherung und Export',
  h('p', { class: 'leise' }, 'Die Sicherung enthält Datenbank, API-Key und alle Fälle samt Archiv. Sie liegt auf '
    + 'diesem Rechner. Kopiere sie regelmäßig auf einen externen Datenträger.'),
  h('div', { class: 'knoepfe' },
    knopf('Sicherung erstellen', async () => {
      const d = await dialog('Sicherung erstellen', [
        feld('Passwort (mindestens 12 Zeichen)', 'passwort', { type: 'password', autocomplete: 'new-password' }),
        feld('Passwort wiederholen', 'wiederholt', { type: 'password', autocomplete: 'new-password' }),
        feld('Ohne Passwort und unverschlüsselt sichern', 'offen', { type: 'checkbox' }),
        h('div', { class: 'warnung' }, 'Ohne das Passwort kann niemand die Sicherung wiederherstellen.')],
      { ok: 'Sichern', pruefe: async e => {
        if (e.offen ? e.passwort : e.passwort.length < 12) {
          throw new Error(e.offen ? 'Entweder ein Passwort oder unverschlüsselt sichern.'
            : 'Das Passwort braucht mindestens 12 Zeichen.');
        }
        if (e.passwort !== e.wiederholt) throw new Error('Die Passwörter sind verschieden.');
      } });
      if (!d) return;
      melde('Sicherung läuft …');
      const r = await senden('/api/sicherung', { passwort: d.passwort });
      melde(`${r.verschluesselt ? 'Verschlüsselte' : 'Unverschlüsselte'} Sicherung erstellt: ${r.datei}`);
    }, 'haupt'),
    knopf('Datenbank als JSON herunterladen', async () => {
      if (!await frage('Unverschlüsselter Export', 'Die Datei enthält vertrauliche Falldaten, aber keine Dokumente. '
        + 'Sie ersetzt keine Sicherung.', 'Herunterladen')) return;
      const daten = await lesen('/api/export');
      const ziel = URL.createObjectURL(new Blob([JSON.stringify(daten, null, 1)], { type: 'application/json' }));
      h('a', { href: ziel, download: `fee-agent-${daten.export_datum.replace(/[: ]/g, '-')}.json` }).click();
      setTimeout(() => URL.revokeObjectURL(ziel), 10000);
    })));

async function system({ lesen }) {
  const s = await lesen('/api/headroom');
  return karte('System', h('p', {}, `Freier Arbeitsspeicher: ${s.free_mb} von ${s.total_mb} MB · `
    + `Wartende Dokumente: ${s.queue_length} · ${s.running ? 'Ein Dokument wird gelesen' : 'Bereit'}`));
}

export default async function verwaltung(ctx) {
  let datenschutzNeu = async () => {};
  const teile = await Promise.all([modell(ctx), kanzlei(ctx, () => datenschutzNeu()),
    datenschutz(ctx, neu => { datenschutzNeu = neu; }), nutzer(ctx)]);
  return h('div', {}, h('h1', {}, 'Verwaltung'), teile, sicherung(ctx), await system(ctx),
    h('details', { class: 'karte' }, h('summary', {}, 'Protokoll (die letzten 100 Einträge)'),
      protokolltabelle(await ctx.lesen('/api/audit'), true)));
}
