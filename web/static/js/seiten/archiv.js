// Archiv: wiederherstellen oder endgültig löschen (nur Admin)
import { datum, dialog, entwuerfe, feld, h, knopf, leer, melde, menue, pfad, seitenkopf, senden, tabelle } from '../kern.js';

// Auch aus der Fall-Liste: a = { slug, richtwert }, url = Löschadresse (Archiv oder aktiver Fall)
export async function loeschDialog(a, url, zusatz = []) {
  let kennung;
  const ok = await dialog('Fall endgültig löschen', [...zusatz,
    h('div', { class: 'warnung' }, h('strong', {}, 'Das lässt sich nicht rückgängig machen. '),
      'Gelöscht werden alle Dateien, Fristen, Notizen, Kontakte, Termine, Zeiten und Analysen. '
      + 'Für übergebene Kopien in Paperless entsteht ein Löschauftrag. Er läuft im Hintergrund, und bis er erledigt '
      + 'ist, steht er in der Verwaltung. Kopien in Sicherungen, im beA-Posteingang, beim KI-Anbieter und aus der '
      + 'früheren Übergabe an Paperless bleiben bestehen.'),
    h('p', { class: 'leise' }, 'Handakten: 6 Jahre ab Ende des Jahres, in dem der Auftrag endete '
      + `(§ 50 BRAO). Richtwert (gerechnet ab Archivierung bzw. ab heute): ${datum(a.richtwert)}. Fälle mit Rechnungen sind `
      + '8 Jahre ab Ende des Rechnungsjahres gesperrt. Weitere Pflichten selbst prüfen.'),
    feld('Grund', 'grund', { required: true, optionen: [['', 'Bitte wählen'],
      ['test', 'Test- oder Fehlanlage (kein echter Fall)'],
      ['geprueft', 'Aufbewahrungspflichten geprüft, keine steht entgegen']] }),
    feld(['Tippen Sie zur Bestätigung den Kurznamen des Falls ein: ', h('strong', { class: 'kurzname' }, a.slug),
      ' (so heißt der Ordner des Falls)'], 'bestaetigung', { required: true, autocomplete: 'off', autocapitalize: 'none' }),
  ], { ok: 'Endgültig löschen', klasse: 'gefahr',
    pruefe: async d => { ({ kennung } = await senden(url, d, url.startsWith('/api/archiv') ? 'DELETE' : 'POST')); } });
  if (!ok) return false;
  entwuerfe.delete(a.slug);
  // Bleibt stehen: Die Kennung ist der einzige Nachweis, den man sich notieren kann
  melde(`Der Fall ist gelöscht. Löschkennung im Protokoll: ${kennung}`, false, { bleibt: true });
  return true;
}

async function loeschen(a, ctx) {
  if (await loeschDialog(a, pfad('archiv', a.name))) ctx.neu();
}

// Ohne Wiederherstellen, sonst begänne der Richtwert nach § 50 BRAO neu
async function widerruf(a, ctx) {
  const offen = (await ctx.lesen(pfad('archiv', a.name, 'unterschriften')))
    .filter(u => u.art !== 'kenntnis' && !u.widerrufen_am);
  if (!offen.length) { melde('Keine Einwilligung oder Entbindung ohne Widerruf.'); return; }
  const art = { einwilligung: 'Einwilligung', schweigepflicht: 'Entbindung von der Schweigepflicht' };
  const ok = await dialog(`Widerruf eintragen: ${a.anzeigename}`, [
    feld('Eintrag', 'uid', { required: true, optionen: [['', 'Bitte wählen …'], ...offen.map(u =>
      [u.id, `${art[u.art] || u.art}: ${u.titel}, ${u.name}, ${datum(u.unterschrieben_am)}`])] }),
    h('p', { class: 'leise' }, 'Der Widerruf gilt nur für die Zukunft und lässt sich nicht rückgängig machen. '
      + 'Der Eintrag bleibt als widerrufener Nachweis erhalten, der Fall bleibt archiviert.')],
  { ok: 'Widerruf eintragen', klasse: 'gefahr',
    pruefe: d => senden(pfad('archiv', a.name, 'unterschriften', d.uid, 'widerrufen')) });
  if (ok) { melde('Widerruf eingetragen'); ctx.neu(); }
}

export default async function archiv(ctx) {
  const alle = await ctx.lesen('/api/archiv');
  return h('div', {}, seitenkopf('Archiv', 'Fälle, die ins Archiv verschoben wurden. „Archivieren“ räumt einen Fall nur aus der '
    + 'Fallliste: Er bleibt vollständig erhalten und lässt sich jederzeit wiederherstellen. Der Status '
    + '„Abgeschlossen“ heißt dagegen nur, dass die Arbeit erledigt ist. Der Fall bleibt dann in der Fallliste.'),
    h('section', { class: 'karte offen' }, tabelle(['Fall', 'Archiviert am', ''], alle.map(a => [
      [h('strong', {}, a.anzeigename), h('div', { class: 'leise' }, a.slug)],
      datum(a.datum),
      h('div', { class: 'knoepfe' },
        knopf('Wiederherstellen', async () => {
          await senden(pfad('archiv', a.name, 'wiederherstellen'));
          melde(`„${a.anzeigename}" wiederhergestellt`);
          ctx.neu();
        }, '', a.anzeigename),
        menue(`Aktionen für „${a.anzeigename}"`, knopf('Widerruf eintragen …', () => widerruf(a, ctx)),
          knopf('Endgültig löschen …', () => loeschen(a, ctx), 'gefahr'))),
    ]), leer('🗄️', 'Das Archiv ist leer. Fälle kommen hierher, wenn Sie sie in der Fallliste über „Mehr“ oder im Fall selbst ins Archiv verschieben.'))));
}
