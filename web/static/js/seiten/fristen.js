// Wiedervorlage und Termine über alle Fälle
import { bereich, datum, frage, h, karte, knopf, leer, melde, pfad, rest, seitenkopf, senden, tabelle } from '../kern.js';
import { fristBearbeiten, hinweis193, ortHinweis, termine } from './fall/fristen.js';

export default async function fristen(ctx) {
  const liste = await bereich(async neu => {
    const [alle, faelle] = await Promise.all([ctx.lesen('/api/fristen'), ctx.lesen('/api/mandates')]);
    const namen = new Map(faelle.map(m => [m.slug, m.anzeigename]));
    return karte('Offene Fristen', tabelle(['Datum', 'Fall', 'Frist', ''],
      alle.filter(f => !f.erledigt).map(f => [
        h('span', { class: f.ueberfaellig && 'rot' }, datum(f.datum), h('br'), rest(f.datum)),
        namen.has(f.mandate)
          ? h('a', { href: `#/fall/${encodeURIComponent(f.mandate)}/fristen` }, namen.get(f.mandate))
          : [f.mandate, h('div', { class: 'rot' }, 'Fall ist archiviert')],
        [f.text, f.text.startsWith('auto:') && h('div', { class: 'rot' }, '⚠️ Ungeprüft: mit dem Original vergleichen'),
          hinweis193(f)],
        h('div', { class: 'knoepfe' },
          knopf('Bearbeiten', async () => { if (await fristBearbeiten(f)) await neu(); }, '', f.text),
          knopf('Erledigt', async () => {
            if (!await frage('Frist erledigt?', `${namen.get(f.mandate) || f.mandate}\n${datum(f.datum)}: ${f.text}`,
              'Erledigt', 'haupt')) return;
            await senden(pfad('mandates', f.mandate, 'fristen', f.id, 'erledigt'));
            melde('Frist als erledigt vermerkt');
            await neu();
          }, '', f.text))]), leer('✅', 'Keine offenen Fristen. Das ersetzt keine eigene Fristenkontrolle.')));
  });
  return h('div', {}, seitenkopf('Fristen und Termine', 'Alle offenen Fristen und Termine aus allen Fällen, die '
    + 'nächste zuerst. Automatisch erkannte Fristen können falsch oder unvollständig sein. Neue Fristen tragen '
    + 'Sie im jeweiligen Fall unter „Fristen“ ein.'),
    await ortHinweis(ctx.lesen), liste, await termine({ ...ctx, slug: '' }),
    karte('Kalender', h('p', { class: 'leise' }, 'Die Datei enthält Fallnamen, Termintitel und Hinweise nach § 193 BGB, aber keine Fristtexte. '
      + 'Sie ist eine Momentaufnahme. Nicht ungeprüft in einen Cloud-Kalender importieren.'),
    h('a', { class: 'knopf', href: '/api/kalender.ics', download: 'fee-agent.ics' }, 'Kalenderdatei herunterladen')));
}
