// Empfangsbestätigungen und einzelne Einwilligungen. Unterschrieben wird auf einem anderen Gerät.
import { bereich, datum, dialog, feld, formular, frage, h, karte, knopf, melde, senden, tabelle } from '../../kern.js';

export const ARTEN = [['kenntnis', 'Empfangsbestätigung'], ['einwilligung', 'Einwilligung'],
  ['schweigepflicht', 'Entbindung von der Schweigepflicht']];
const artName = art => Object.fromEntries(ARTEN)[art] || art;
const uhr = s => new Date(s * 1000).toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' });
const lokal = ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname);

export default function einwilligungen({ url, lesen }) {
  const weg = (...t) => url('unterschriften', ...t);
  return bereich(async neu => {
    const { unterschriften, texte, offen } = await lesen(weg());

    const zeigeCode = (code, bis, name) => dialog('Code für die Unterschrift', [
      h('p', {}, 'Auf dem Tablet oder Handy diese Adresse öffnen:'),
      h('p', {}, h('strong', {}, `${location.origin}/unterschrift`)),
      h('p', { class: 'code' }, code),
      h('p', {}, `Für ${name}. Gültig bis ${uhr(bis)} Uhr, für eine Unterschrift.`),
      lokal && h('div', { class: 'warnung' }, 'Diese Adresse gilt nur auf diesem Rechner. Auf einem anderen Gerät '
        + 'die HTTPS-Adresse dieses Rechners im Netzwerk verwenden.'),
      !window.isSecureContext && h('div', { class: 'warnung' }, '⚠️ Ohne HTTPS ist die Verbindung nicht verschlüsselt. '
        + 'Für Unterschriften bitte HTTPS einrichten.'),
      h('div', { class: 'warnung' }, 'Prüfen Sie die Identität selbst, FEE-Agent kann das nicht. Geben Sie kein Gerät weiter, auf '
        + 'dem Sie angemeldet sind.')], { ok: 'Fertig' });

    const start = texte.length ? formular({ class: 'zeile' }, async d => {
      if (offen && !await frage('Neuen Code erstellen?', 'Der offene Code wird dadurch ungültig.', 'Erstellen')) return;
      const { code, bis } = await senden(weg('code'), { text_id: Number(d.text_id), name: d.name });
      await neu();
      await zeigeCode(code, bis, d.name);
      await neu();
    },
    feld('Text (je Vorgang nur einer)', 'text_id', { required: true, optionen: [['', 'Bitte wählen …'],
      ...texte.map(t => [t.id, `${artName(t.art)}: ${t.titel} (Nr. ${t.id})`])] }),
    feld('Name der unterschreibenden Person', 'name', { required: true, maxlength: 100, autocomplete: 'off' }),
    h('button', { type: 'submit', class: 'haupt' }, 'Code erstellen'))
      : h('p', {}, 'Noch keine freigegebenen Texte. Ein Admin kann sie in der Verwaltung anlegen und freigeben.');

    const widerrufen = async u => {
      if (!await frage('Widerruf eintragen?', `${artName(u.art)} „${u.titel}" von ${u.name}.\nDer Widerruf gilt nur für `
        + 'die Zukunft und lässt sich nicht rückgängig machen. Der Eintrag bleibt als widerrufener Nachweis erhalten.',
      'Widerruf eintragen')) return;
      await senden(weg(u.id, 'widerrufen'));
      melde('Widerruf eingetragen');
      await neu();
    };

    return karte('Einwilligungen und Empfangsbestätigungen',
      h('div', { class: 'warnung' }, 'Keine qualifizierte elektronische Signatur. Gibt Cloud-KI nicht frei. '
        + 'Die Identität prüfen Sie selbst.'),
      h('p', { class: 'leise' }, 'Eine Empfangsbestätigung ist keine Einwilligung. Jede Einwilligung braucht einen '
        + 'eigenen Text und einen eigenen Code.'),
      start,
      offen && h('p', { role: 'status' }, `Offener Code für ${offen.name} bis ${uhr(offen.bis)} Uhr: `
        + `${artName(offen.art)}, ${offen.titel}. `, knopf('Code abbrechen', async () => {
        await senden(weg('code'), undefined, 'DELETE');
        melde('Code abgebrochen');
        await neu();
      })),
      h('p', {}, knopf('Anzeige aktualisieren', neu)),
      tabelle(['Art', 'Titel', 'Name', 'Zeitpunkt', 'Methode', 'Stand', ''], unterschriften.map(u => [
        artName(u.art), h('strong', {}, u.titel), u.name, datum(u.unterschrieben_am),
        u.methode === 'getippt' ? 'Name eingetippt' : 'Gezeichnet',
        u.widerrufen_am ? h('span', { class: 'rot' }, `Widerrufen am ${datum(u.widerrufen_am)}`)
          : u.art === 'kenntnis' ? 'Empfang bestätigt' : 'Nicht widerrufen',
        h('div', { class: 'knoepfe' },
          h('a', { class: 'knopf', href: weg(u.id, 'ansicht'), target: '_blank', rel: 'noopener' }, 'Ansehen und drucken'),
          u.art !== 'kenntnis' && !u.widerrufen_am && knopf('Widerruf eintragen', () => widerrufen(u)))]),
      'Noch keine Einträge.'));
  });
}
