import { datenImText, datum, karte, tabelle } from '../../kern.js';

export const protokolltabelle = (eintraege, mitFall) => tabelle(
  ['Zeit', 'Nutzer', ...(mitFall ? ['Fall'] : []), 'Aktion', 'Einzelheiten'],
  eintraege.map(e => [datum(e.zeit), e.user, ...(mitFall ? [e.mandate || '–'] : []), e.aktion, datenImText(e.detail || '–')]),
  'Noch keine Einträge.');

export default async function protokoll({ slug, lesen }) {
  return karte('Protokoll (die letzten 100 Einträge)',
    protokolltabelle(await lesen('/api/audit?mandate=' + encodeURIComponent(slug))));
}
