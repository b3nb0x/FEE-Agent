// Einstellungen, Nutzer, Sicherung und Protokoll (nur Admin)
import { bereich, datum, dialog, entwuerfe, feld, formular, frage, h, karte, knopf, melde, menue, seitenkopf, senden,
  tabelle, zustand } from '../kern.js';
import { protokolltabelle } from './fall/protokoll.js';
import paperless from './paperless.js';
import autosicherung from './sicherung.js';
import unterschrifttexte from './unterschrifttexte.js';

// Vorsatz der Feldnamen → Bereich
const KI = {
  '': { slot: 'lokal', titel: 'Lokales Modell',
    hinweis: 'Nur Dienste auf diesem Rechner oder im eigenen Netz. Kann leer bleiben. Ob ein lokaler Dienst '
      + 'Daten selbst an eine Cloud weiterleitet, erkennt FEE-Agent nicht. Solche Dienste gehören in den Bereich Cloud.',
    anbieter: [['http://localhost:1234/v1', 'LM Studio (dieser Rechner)'],
      ['http://localhost:8080/v1', 'llama.cpp (dieser Rechner)'],
      ['http://localhost:11434/v1', 'Ollama (dieser Rechner)'], ['http://ollama:11434/v1', 'Ollama (Docker)']] },
  cloud_: { slot: 'cloud', titel: 'Cloud-Modell',
    hinweis: 'Nur in Fällen nutzbar, die ein Admin dafür freigibt. Wer Adresse oder Modell ändert, widerruft '
      + 'alle Freigaben. Vorher § 203 StGB, § 43e BRAO, DSGVO und Anbietervertrag klären.',
    anbieter: [['https://api.mistral.ai/v1', 'Mistral'], ['https://api.openai.com/v1', 'OpenAI'],
      ['https://api.anthropic.com/v1/', 'Claude'], ['https://openrouter.ai/api/v1', 'OpenRouter']] },
};
const KANZLEI = [['name', 'Kanzleiname'], ['strasse', 'Straße und Nr.'], ['plz', 'PLZ'], ['ort', 'Ort'],
  ['ansprechpartner', 'Ansprechpartner'], ['telefon', 'Telefon'], ['email', 'E-Mail'], ['iban', 'IBAN'],
  ['steuernummer', 'Steuernummer'], ['ust_id', 'USt-IdNr.']];

async function modell({ lesen }) {
  const s = await lesen('/api/settings');

  // Lokale KI im selben Gerät (Docker-Profil ki-lokal): Adresse und Modell zugleich
  const geraet = s.ki_im_geraet;

  function kiBereich(vor, { slot, titel, hinweis, anbieter }) {
    const modelle = h('datalist', { id: `modelle-${slot}` });
    const el = name => form.elements[vor + name];
    const eingaben = () => ({ slot, endpoint: el('endpoint').value, api_key: el('api_key').value });
    // Schlüssel und Modellliste gehören zum bisherigen Anbieter
    const andereAdresse = () => { el('api_key').value = ''; modelle.replaceChildren(); };
    return h('section', { 'aria-label': titel }, h('h3', {}, titel), h('p', { class: 'leise' }, hinweis),
      feld('Anbieter', vor + 'anbieter', { optionen: [['', 'Vorlage wählen …'],
        ...(!vor && geraet ? [[geraet.endpoint, 'Lokale KI im selben Gerät (Docker)']] : []), ...anbieter], onchange: e => {
        if (!e.target.value || el('endpoint').value === e.target.value) return;
        el('endpoint').value = e.target.value;
        andereAdresse();
        if (!vor && geraet && e.target.value === geraet.endpoint) el('model').value = geraet.model;
      } }),
      feld('Adresse (Endpoint)', vor + 'endpoint', { value: s[vor + 'endpoint'], type: 'url', maxlength: 500,
        oninput: andereAdresse }),
      feld('Modell', vor + 'model', { value: s[vor + 'model'], maxlength: 200, list: modelle.id }), modelle,
      feld('API-Key', vor + 'api_key', { value: s[vor + 'api_key'], type: 'password', autocomplete: 'off' }),
      h('div', { class: 'knoepfe' },
        knopf('Modelle laden', async () => {
          const namen = await senden('/api/models', eingaben());
          modelle.replaceChildren(...namen.map(n => h('option', { value: n })));
          melde(`${namen.length} Modelle gefunden. Sie erscheinen im Feld „Modell".`);
        }),
        knopf('Verbindung testen', async () => {
          const r = await senden('/api/test', { ...eingaben(), model: el('model').value });
          if (!r.ok) throw new Error(`Keine Verbindung: ${r.fehler}`);
          melde(`Verbindung klappt. Antwort: ${r.antwort}`);
        })));
  }

  const form = formular({}, async d => {
    // Neu laden: Ein anderer Admin kann das Cloud-Ziel inzwischen geändert haben
    const alt = await lesen('/api/settings');
    const ziel = x => `${x.cloud_endpoint.trim()} ${x.cloud_model.trim()}`;
    if (alt.cloud_endpoint && ziel(alt) !== ziel(d) && !await frage('Cloud-Ziel ändern?',
      'Alle Cloud-Freigaben werden widerrufen und laufende Cloud-Analysen abgebrochen. Bereits gesendete Daten '
      + 'lassen sich nicht zurückholen. Jeder Fall braucht danach eine neue Freigabe, auch wenn Sie das alte Ziel '
      + 'wieder eintragen.', 'Ändern und widerrufen')) return;
    const { widerrufen } = await senden('/api/settings', Object.fromEntries(['endpoint', 'model', 'api_key',
      'cloud_endpoint', 'cloud_model', 'cloud_api_key', 'stundensatz'].map(k => [k, d[k]])));
    melde('Einstellungen gespeichert.' + (widerrufen ? ` Widerrufene Cloud-Freigaben: ${widerrufen}` : ''));
  });
  form.append(...Object.entries(KI).map(([vor, b]) => kiBereich(vor, b)),
    h('h3', {}, 'Rechnungen'),
    feld('Stundensatz netto in € (Standard für Rechnungen)', 'stundensatz',
      { value: s.stundensatz, inputmode: 'decimal' }),
    h('p', {}, h('button', { type: 'submit', class: 'haupt' }, 'Speichern')));
  return karte('KI-Modelle und Stundensatz', form);
}

async function kanzlei({ lesen }, gespeichert) {
  const [k, ort] = await Promise.all([lesen('/api/kanzlei'), lesen('/api/fristen/ort')]);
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
        ['19', '19 % Umsatzsteuer'], ['klein', 'Kleinunternehmer (§ 19 UStG)']] }),
      feld('Bundesland (Feiertage für § 193 BGB)', 'bundesland', { value: k.bundesland,
        optionen: [['', 'Nicht eingestellt: nur bundesweite Feiertage'], ...Object.entries(ort.laender)] })),
    !k.bundesland && h('p', { class: 'warnung' }, ort.hinweis),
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
      'Ihr nicht gespeicherter Text geht verloren.', 'Ersetzen')) return;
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

const PASSWORT = { eigen: 'Eigenes Passwort', start: 'Startpasswort, noch nicht ersetzt',
  fehlt: 'Kein Passwort, Anmeldung nicht möglich' };

// Erst zeigen, dann die Liste neu laden: Der Server nennt das Startpasswort nur einmal
const zeigeStartpasswort = (name, startpasswort) => dialog(`Startpasswort für „${name}“`, [
  h('div', { class: 'warnung' }, 'Dieses Passwort wird nur jetzt angezeigt. Geben Sie es persönlich weiter. '
    + 'Nach dem ersten Anmelden muss ein eigenes Passwort festgelegt werden.'),
  feld('Startpasswort', 'startpasswort', { value: startpasswort, readonly: true, autocomplete: 'off',
    spellcheck: 'false', autofocus: true, onfocus: e => e.target.select() })], { ok: 'Schließen' });

const nutzer = ({ lesen }) => bereich(async neu => h('section', { class: 'karte offen' }, h('h2', {}, 'Nutzer'),
  h('p', { class: 'leise' }, 'Änderungen gelten sofort. Neue Konten und zurückgesetzte Passwörter '
    + 'bekommen ein Startpasswort. Ihr eigenes Passwort ändern Sie in der Seitenleiste unten unter „Passwort ändern“.'),
  tabelle(['Konto', 'Rolle', 'Passwort', ''], Object.entries(await lesen('/api/users')).map(([name, { role, passwort }]) => [
    h('strong', {}, name), role, h('span', { class: passwort === 'fehlt' && 'rot' }, PASSWORT[passwort]),
    menue(`Aktionen für das Konto „${name}"`,
      knopf(role === 'admin' ? 'Admin-Rechte entziehen' : 'Zum Admin machen', async () => {
        const rolle = role === 'admin' ? 'nutzer' : 'admin';
        if (!await frage('Rolle ändern', `„${name}" wird ${rolle}.`, 'Ändern')) return;
        await senden('/api/users/role', { username: name, role: rolle });
        await neu();
      }),
      name !== zustand.nutzer.user && knopf('Passwort zurücksetzen', async () => {
        if (!await frage('Passwort zurücksetzen', `„${name}“ wird überall abgemeldet und bekommt ein neues `
          + 'Startpasswort.', 'Zurücksetzen')) return;
        const r = await senden('/api/users/passwort', { username: name, role: '' });
        await zeigeStartpasswort(name, r.startpasswort);
        await neu();
      }),
      knopf('Konto löschen', async () => {
        if (!await frage('Konto löschen', `„${name}" kann sich dann nicht mehr anmelden. Das Passwort wird gelöscht.`,
          'Löschen')) return;
        await senden('/api/users/remove', { username: name, role: '' });
        await neu();
      }, 'gefahr'))]), ''),
  formular({ class: 'zeile' }, async d => {
    const r = await senden('/api/users', d);
    await zeigeStartpasswort(d.username, r.startpasswort);
    await neu();
  },
    feld('Benutzername', 'username', { required: true, autocomplete: 'off', autocapitalize: 'none' }),
    feld('Rolle', 'role', { optionen: [['nutzer', 'nutzer'], ['admin', 'admin']] }),
    h('button', { type: 'submit' }, 'Konto anlegen'))));

const sicherung = ({ lesen }) => karte('Sicherung von Hand und Export',
  h('p', { class: 'leise' }, 'Die Sicherung enthält Datenbank, API-Key und alle Fälle samt Archiv. Sie liegt auf '
    + 'diesem Rechner. Kopieren Sie sie regelmäßig auf einen externen Datenträger.'),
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
      if (!await frage('Unverschlüsselter Export', 'Die Datei enthält vertrauliche Falldaten, aber keine Dateien. '
        + 'Sie ersetzt keine Sicherung.', 'Herunterladen')) return;
      const daten = await lesen('/api/export');
      const ziel = URL.createObjectURL(new Blob([JSON.stringify(daten, null, 1)], { type: 'application/json' }));
      h('a', { href: ziel, download: `fee-agent-${daten.export_datum.replace(/[: ]/g, '-')}.json` }).click();
      setTimeout(() => URL.revokeObjectURL(ziel), 10000);
    })));

async function system({ lesen }) {
  const s = await lesen('/api/headroom');
  return karte('System', h('p', {}, `Freier Arbeitsspeicher: ${s.free_mb} von ${s.total_mb} MB · `
    + `Wartende Dateien: ${s.queue_length} · ${s.running ? 'Eine Datei wird gelesen' : 'Bereit'}`));
}

export default async function verwaltung(ctx) {
  let datenschutzNeu = async () => {};
  const teile = await Promise.all([modell(ctx), kanzlei(ctx, () => datenschutzNeu()),
    datenschutz(ctx, neu => { datenschutzNeu = neu; }), unterschrifttexte(ctx), nutzer(ctx)]);
  return h('div', {}, seitenkopf('Verwaltung', 'Einstellungen für die ganze Kanzlei: KI, Kanzleidaten, Nutzerkonten, '
    + 'Paperless (das Dokumentenarchiv) und Sicherungen. Nur Admins sehen diese Seite.'), teile, await paperless(ctx),
    await autosicherung(ctx), sicherung(ctx),
    await system(ctx),
    h('details', { class: 'karte' }, h('summary', {}, 'Protokoll (die letzten 100 Einträge)'),
      protokolltabelle(await ctx.lesen('/api/audit'), true)));
}
