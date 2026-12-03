import { bereich, datum, dialog, feld, frage, h, istAdmin, karte, knopf, leer, melde, menue, plus, senden } from '../../kern.js';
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
  if (wolke && !await frage('Datei an ein Cloud-Modell senden?', `Der Text von „${name}" geht an ${ort(st)}.\n`
    + 'Nur fortfahren, wenn Verschwiegenheitspflicht und Datenschutz geklärt sind.', 'Senden und suchen')) return;
  const { id } = await senden(url('dokumente', name, 'ki-fristen'),
    { ziel: d.ziel, extern_ok: wolke, freigabe_id: wolke ? st.id : null });
  melde('Die KI-Fristsuche läuft. Den Fortschritt sehen Sie unten auf dieser Seite.');
  for (let erster = true; ; erster = false) {
    const a = await lesen(url('analysen', id));
    if (!aktiv()) return;
    const laeuft = a.status === 'wartet' || a.status === 'laeuft';
    ausgabe.replaceChildren(karte(`Fristen mit KI: ${name}`, h('p', { role: 'status' },
      laeuft ? (a.status === 'wartet' ? 'Wartet auf eine andere KI-Anfrage …' : 'Die KI liest die Datei … '
        + 'Lokal kann das einige Minuten dauern.') : a.status === 'fertig' ? 'Fertig.' : 'Nicht fertig geworden.'),
    a.fehler && h('p', { class: 'rot' }, a.fehler),
    a.ergebnis && [h('div', { class: 'warnung' }, 'KI-Vorschläge. Jede Frist mit dem Original vergleichen.'),
      h('pre', { tabindex: 0, role: 'region', 'aria-label': 'KI-Vorschläge' }, a.ergebnis)]));
    if (erster) ausgabe.scrollIntoView();  // sofort zeigen, wo es weitergeht
    if (!laeuft) return;
    await new Promise(ok => setTimeout(ok, 3000));
  }
}


// Symbol und Wort je Dateityp. Symbole nur zur Zierde, das Wort steht immer dabei.
const TYPEN = [[/\.pdf$/i, '📕', 'PDF'], [/\.(jpe?g|png|tiff?|bmp)$/i, '🖼️', 'Bild'],
  [/\.(docx?|odt|rtf)$/i, '📝', 'Word'], [/\.(xlsx?|ods|csv)$/i, '📊', 'Excel'], [/\.eml$/i, '✉️', 'E-Mail'],
  [/\.xml$/i, '🧾', 'XML'], [/\.txt$/i, '📄', 'Text']];
const typ = name => TYPEN.find(([m]) => m.test(name))?.slice(1) || ['📄', 'Sonstiges'];
const ORDNER_SYMBOL = { eingang: '📥', schriftverkehr: '📨', gericht: '⚖️', vertraege: '📑', rechnungen: '💶',
  papierkorb: '🗑️' };
const groesse = b => b < 1024 * 1024 ? `${Math.max(1, Math.ceil(b / 1024))} KB`
  : `${(b / 1024 / 1024).toLocaleString('de-DE', { maximumFractionDigits: 1 })} MB`;
const TIEFE = 3;
const ZIEHEN = 'application/x-fee-dateien';  // eigene Art: fremde Texte lösen nichts aus

// Ordnerliste mit Hilfen: Weg (Brotkrumen), Tiefe, Pfadname für Auswahllisten
function ordnerHilfen(alle) {
  const nach = new Map(alle.map(o => [o.id, o]));
  const weg = o => (o.eltern ? [...weg(nach.get(o.eltern)), o] : [o]);
  const pfadname = o => weg(o).map(x => x.name).join(' › ');
  // Baumreihenfolge: Eltern vor Kindern
  const reihe = [];
  const einsortieren = eltern => alle.filter(o => o.eltern === eltern).forEach(o => { reihe.push(o); einsortieren(o.id); });
  einsortieren(null);
  return { nach, weg, pfadname, reihe, eingang: alle.find(o => o.fest === 'eingang'),
    papierkorb: alle.find(o => o.fest === 'papierkorb') };
}

// Mehrere Dateien nacheinander hochladen, mit Fortschritt
async function hochladen(ctx, dateien, ordner, stand, hinweise) {
  const fehler = [];
  hinweise.replaceChildren();
  for (const [i, datei] of dateien.entries()) {
    stand.textContent = `Datei ${i + 1} von ${dateien.length}: „${datei.name}" wird gespeichert und gelesen … `
      + 'Bei Scans kann das einige Minuten dauern.';
    const daten = new FormData();
    daten.append('file', datei);
    daten.append('ordner', ordner.id);
    try {
      const r = await senden(ctx.url('documents'), daten);
      const probleme = r.anhaenge_fehler || [];
      if (r.hinweis) hinweise.append(h('div', { class: 'warnung' }, `„${datei.name}": ${r.hinweis}`));
      if (probleme.length) {
        hinweise.append(h('div', { class: 'warnung' },
          `„${datei.name}": Nicht lesbare Anhänge (Fristen selbst prüfen): ${probleme.join('; ')}`));
      }
    } catch (e) {
      fehler.push(datei.name);
      hinweise.append(h('div', { class: 'warnung' }, `„${datei.name}" konnte nicht gespeichert werden: ${e.message}`));
    }
  }
  const ok = dateien.length - fehler.length;
  stand.textContent = `Fertig: ${ok} von ${dateien.length} ${dateien.length === 1 ? 'Datei' : 'Dateien'} `
    + `in „${ordner.name}" gespeichert.`;
  melde(stand.textContent, fehler.length > 0, { imDialog: false });
}

let laedt = false;  // auf Modulebene: nie zwei Uploads gleichzeitig, auch nach Seitenwechsel

// Dialog: Ordner wählen. Liefert die ID oder null.
async function zielWaehlen(hilfen, titel, ohne) {
  const d = await dialog(titel, [feld('Ordner', 'ordner', { required: true,
    optionen: [['', 'Bitte wählen …'], ...hilfen.reihe.filter(o => o.id !== ohne).map(o => [o.id, hilfen.pfadname(o)])] })],
  { ok: 'Verschieben' });
  return d && Number(d.ordner);
}

export default async function dokumente(ctx) {
  const { url, lesen, slug, meta } = ctx;
  const text = h('div');
  const kiAusgabe = h('div');
  const stand = h('p', { role: 'status', class: 'leise' });
  const hinweise = h('div');
  // Geöffneter Ordner steht in der Adresse (#/fall/<slug>/dokumente/<id>): Neuladen und Zurück-Taste
  let aktuell = Number(ctx.teile[2]) || null;  // null oder unbekannt = Eingang
  let ersterAufbau = true;
  let suche = '';
  let ansicht;
  // Nach dem Neuaufbau wäre der Fokus sonst verloren: Ordnerknopf oder Überschrift fokussieren.
  // Auf dem Handy ist der Baum zugeklappt, dann die Überschrift.
  const fokus = wahl => {
    const el = wahl === 'baum' && ansicht.querySelector('button.ordner[aria-current]');
    (el?.offsetParent ? el : ansicht.querySelector('h3'))?.focus({ preventScroll: true });
  };

  // von = bisheriger Ordner: dann bietet die Meldung „Rückgängig“ an
  const verschieben = async (namen, ziel, neu, von) => {
    await senden(url('dokumente', 'verschieben'), { namen, ordner: ziel.id });
    melde(namen.length === 1 ? `„${namen[0]}" liegt jetzt in „${ziel.name}"`
      : `${namen.length} Dateien liegen jetzt in „${ziel.name}"`, false,
    von && { aktion: ['Rückgängig', () => verschieben(namen, von, neu)] });
    await neu();
    fokus();
  };

  ansicht = await bereich(async neu => {
    const [alle, docs] = await Promise.all([lesen(url('ordner')), lesen(url('dokumente'))]);
    const hilfen = ordnerHilfen(alle);
    const ordner = hilfen.nach.get(aktuell) || hilfen.eingang;
    aktuell = ordner.id;
    const adresse = `#/fall/${encodeURIComponent(slug)}/dokumente/${ordner.id}`;
    if (location.hash !== adresse && ctx.aktiv()) history[ersterAufbau ? 'replaceState' : 'pushState'](null, '', adresse);
    ersterAufbau = false;
    const imPapierkorb = ordner.fest === 'papierkorb';
    const oeffnen = async (o, wahl) => {
      aktuell = o.id;
      suche = '';
      stand.textContent = '';
      hinweise.replaceChildren();
      await neu();
      fokus(wahl);
    };
    const hier = docs.filter(d => d.ordner === ordner.id);
    const auswahl = new Set();

    // ---- Ordnerbaum (links, auf dem Handy oben)
    const zweig = eltern => {
      const kinder = alle.filter(o => o.eltern === eltern);
      return kinder.length > 0 && h('ul', {}, kinder.map(o => h('li', {},
        h('button', { type: 'button', class: 'ordner', 'aria-current': o.id === ordner.id && 'true',
          onclick: () => oeffnen(o, 'baum'),
          ondragover: e => { if (e.dataTransfer.types.includes(ZIEHEN) && o.id !== ordner.id) e.preventDefault(); },
          ondrop: async e => {
            e.preventDefault();
            try { await verschieben(JSON.parse(e.dataTransfer.getData(ZIEHEN)), o, neu, ordner); }
            catch (f) { melde(f.message, true); }
          } },
        h('span', { 'aria-hidden': 'true' }, o.fest ? ORDNER_SYMBOL[o.fest] : '📁'), ' ', o.name,
        h('span', { class: 'anzahl', 'aria-label': `${o.anzahl} ${o.anzahl === 1 ? 'Datei' : 'Dateien'}` },
          String(o.anzahl))),
        zweig(o.id))));
    };
    const ordnerNeu = knopf(plus('Neuer Ordner'), async () => {
      const moeglich = hilfen.reihe.filter(o => o.fest !== 'papierkorb' && hilfen.weg(o).length < TIEFE);
      const d = await dialog('Neuer Ordner', [
        feld('Name', 'name', { required: true, maxlength: 60, autofocus: true }),
        feld('Anlegen in', 'eltern', { optionen: [['', 'Oberste Ebene'], ...moeglich.map(o => [o.id, hilfen.pfadname(o)])],
          value: ordner.fest !== 'eingang' && moeglich.some(o => o.id === ordner.id) ? String(ordner.id) : '' })],
      { ok: 'Anlegen' });
      if (!d) return;
      const r = await senden(url('ordner'), { name: d.name, eltern: d.eltern ? Number(d.eltern) : null });
      melde(`Ordner „${d.name.trim()}" angelegt`);
      await oeffnen({ id: r.id });
    });
    const baum = h('nav', { class: 'ordnerbaum', id: 'ordnerbaum', 'aria-label': 'Ordner' }, zweig(null), ordnerNeu);
    // Nur auf dem Handy sichtbar: Der Baum ist dort zugeklappt und öffnet sich mit diesem Knopf
    const baumKnopf = h('button', { type: 'button', class: 'baumknopf', 'aria-expanded': 'false',
      'aria-controls': 'ordnerbaum', onclick: () => {
        const offen = baumKnopf.getAttribute('aria-expanded') !== 'true';
        baumKnopf.setAttribute('aria-expanded', String(offen));
        baum.classList.toggle('offen', offen);
      } }, h('span', { 'aria-hidden': 'true' }, '📂 '), `Ordner: ${ordner.name}`, h('span', { class: 'leise' }, ' (wechseln)'));

    // ---- Kopf des Ordners: Brotkrumen und Ordner-Aktionen
    const krumen = h('nav', { 'aria-label': 'Sie sind hier' }, h('ol', { class: 'brotkrumen' },
      h('li', {}, h('a', { href: `#/fall/${encodeURIComponent(slug)}/uebersicht` }, meta?.anzeigename || slug)),
      hilfen.weg(ordner).map((o, i, w) => h('li', {}, i === w.length - 1
        ? h('span', { 'aria-current': 'page' }, o.name)
        : h('button', { type: 'button', class: 'verweis', onclick: () => oeffnen(o) }, o.name)))));
    const eigene = !ordner.fest && h('div', { class: 'knoepfe' },
      knopf('Umbenennen', async () => {
        const d = await dialog('Ordner umbenennen', [feld('Neuer Name', 'name',
          { required: true, maxlength: 60, value: ordner.name, autofocus: true })]);
        if (!d) return;
        await senden(url('ordner', ordner.id), { name: d.name }, 'PATCH');
        melde('Ordner umbenannt');
        await oeffnen(ordner);
      }),
      knopf('Ordner löschen', async () => {
        if (!await frage('Ordner löschen?', `Der Ordner „${ordner.name}" wird entfernt. Das geht nur, wenn er `
          + 'leer ist. Dateien werden dabei nie gelöscht.', 'Ordner löschen')) return;
        await senden(url('ordner', ordner.id), undefined, 'DELETE');
        melde(`Ordner „${ordner.name}" gelöscht`);
        await oeffnen({ id: ordner.eltern });
      }, 'gefahr'));
    const erklaerung = imPapierkorb
      ? h('div', { class: 'warnung' }, 'Dateien im Papierkorb bleiben erhalten: Akten müssen aufbewahrt werden, '
        + 'deshalb gibt es kein endgültiges Löschen. Mit „Wiederherstellen" kommt eine Datei zurück in den Eingang.')
      : ordner.fest === 'eingang' && h('p', { class: 'leise' }, 'Neue Dateien ohne gewählten Ordner landen hier. '
        + 'Sortieren Sie sie mit „In Ordner verschieben …" oder ziehen Sie sie mit der Maus auf einen Ordner.');

    // ---- Ablage: Dateien hierher ziehen oder auswählen
    const laden = async dateien => {
      if (laedt) {
        melde('Es werden gerade Dateien hochgeladen. Bitte warten Sie, bis das fertig ist, und versuchen Sie es dann erneut.', true);
        return;
      }
      laedt = true;
      try { await hochladen(ctx, dateien, ordner, stand, hinweise); } finally { laedt = false; }
      await neu();
      fokus();
    };
    const waehler = h('input', { type: 'file', multiple: true, hidden: true, onchange: async () => {
        const dateien = [...waehler.files];
        waehler.value = '';
        if (dateien.length) await laden(dateien);
      } });
    const ablage = !imPapierkorb && h('div', { class: 'ablage',
      ondragover: e => { if (e.dataTransfer.types.includes('Files')) { e.preventDefault(); ablage.classList.add('ziehen'); } },
      ondragleave: () => ablage.classList.remove('ziehen'),
      ondrop: async e => {
        if (!e.dataTransfer.files.length) return;
        e.preventDefault();
        ablage.classList.remove('ziehen');
        await laden([...e.dataTransfer.files]);
      } },
    h('p', { class: 'ablage-titel' }, h('span', { 'aria-hidden': 'true' }, '⬆️ '), `Dateien hierher ziehen oder `,
      h('button', { type: 'button', class: 'haupt', 'aria-describedby': 'ablage-hilfe',
        onclick: () => waehler.click() }, 'Datei auswählen'), waehler),
    h('p', { class: 'leise', id: 'ablage-hilfe' }, `Neue Dateien kommen in „${ordner.name}". PDF, Scan, Bild, Word, `
      + 'Excel, Text, E-Mail (.eml) oder XML (E-Rechnung), höchstens 50 MB je Datei. Anhänge von E-Mails kommen in '
      + 'denselben Ordner. Erkannte Fristen sind Vorschläge und müssen geprüft werden. In XML-Dateien werden nur '
      + 'Daten direkt nach dem Wort „Frist“ erkannt.'));

    // ---- Dateiliste
    const zaehler = h('span', { class: 'leise', role: 'status' });
    const sammel = knopf('Verschieben nach …', async () => {
      const ziel = await zielWaehlen(hilfen, `${auswahl.size} ${auswahl.size === 1 ? 'Datei' : 'Dateien'} verschieben`,
        ordner.id);
      if (ziel) await verschieben([...auswahl], hilfen.nach.get(ziel), neu, ordner);
    });
    // Ohne Rückfrage: Der Papierkorb ist umkehrbar, die Meldung bietet „Rückgängig“ an
    const sammelKorb = !imPapierkorb && knopf('In den Papierkorb',
      () => verschieben([...auswahl], hilfen.papierkorb, neu, ordner));
    const zeigeAuswahl = () => {
      sammel.disabled = !auswahl.size;
      if (sammelKorb) sammelKorb.disabled = !auswahl.size;
      zaehler.textContent = auswahl.size ? `${auswahl.size} ausgewählt` : '';
    };
    const zeilen = hier.map(d => {
      const [symbol, art] = typ(d.name);
      const haken = h('input', { type: 'checkbox', 'aria-label': `„${d.name}" auswählen`,
        onchange: () => { auswahl[haken.checked ? 'add' : 'delete'](d.name); zeigeAuswahl(); } });
      const aktionen = menue(`Aktionen für „${d.name}"`,
        d.text ? knopf('Text anzeigen', async () => {
          const r = await lesen(url('dokumente', d.name, 'text'));
          text.replaceChildren(karte(`Text: ${d.name}`, h('pre', { tabindex: 0, role: 'region', 'aria-label': `Text von ${d.name}` }, r.text)));
          text.scrollIntoView();
        }) : h('span', { class: 'leise' }, 'Kein Text erkannt'),
        d.text && !/\.xml$/i.test(d.name) && knopf('Fristen mit KI suchen', async () => {
          await kiFristen(ctx, d.name, kiAusgabe);
        }),
        !imPapierkorb && knopf('In den Papierkorb', () => verschieben([d.name], hilfen.papierkorb, neu, ordner)),
        istAdmin() && uebergabeKnopf(d.paperless, url('paperless') + '?name=' + encodeURIComponent(d.name), neu));
      return h('li', { draggable: 'true', 'data-name': d.name.toLocaleLowerCase('de'),
        ondragstart: e => {
          e.dataTransfer.setData(ZIEHEN, JSON.stringify(auswahl.has(d.name) ? [...auswahl] : [d.name]));
          e.dataTransfer.effectAllowed = 'move';
        } },
      haken, h('span', { class: 'symbol', 'aria-hidden': 'true' }, symbol),
      h('div', { class: 'datei' }, h('strong', {}, d.name),
        h('div', { class: 'leise' }, `${art} · ${datum(d.datum)} · ${groesse(d.bytes)}`),
        d.paperless && kopie(d.paperless)),
      h('div', { class: 'knoepfe' },
        h('a', { class: 'knopf', href: url('dokumente', d.name), download: d.name,
          'aria-label': `„${d.name}" herunterladen` }, 'Herunterladen'),
        imPapierkorb && knopf('Wiederherstellen', () => verschieben([d.name], hilfen.eingang, neu, ordner), 'haupt', d.name),
        knopf('In Ordner verschieben …', async () => {
          const ziel = await zielWaehlen(hilfen, `„${d.name}" verschieben`, ordner.id);
          if (ziel) await verschieben([d.name], hilfen.nach.get(ziel), neu, ordner);
        }, '', d.name),
        aktionen));
    });
    const nichts = imPapierkorb ? leer('🗑️', 'Der Papierkorb ist leer.')
      : leer('📭', 'Noch keine Dateien. Ziehen Sie Dateien hierher oder klicken Sie auf „Datei auswählen".');
    const keinTreffer = h('p', { class: 'leise', role: 'status' });
    const filtern = () => {
      const q = suche.trim().toLocaleLowerCase('de');
      let sichtbar = 0;
      for (const z of zeilen) { z.hidden = !z.dataset.name.includes(q); sichtbar += !z.hidden; }
      keinTreffer.textContent = !q || !zeilen.length ? '' : sichtbar ? `${sichtbar} von ${zeilen.length} Dateien angezeigt`
        : 'Keine Datei passt zur Suche.';
    };
    const alleHaken = h('input', { type: 'checkbox', onchange: () => {
      for (const z of zeilen) {
        const hk = z.querySelector('input[type=checkbox]');
        if (!z.hidden && hk.checked !== alleHaken.checked) { hk.checked = alleHaken.checked; hk.dispatchEvent(new Event('change')); }
      }
    } });
    const werkzeuge = zeilen.length > 0 && h('div', { class: 'zeile werkzeugleiste' },
      h('label', {}, 'Im Ordner suchen', h('input', { type: 'search', value: suche, placeholder: 'Name enthält …',
        oninput: e => { suche = e.target.value; filtern(); } })),
      h('label', { class: 'haken' }, alleHaken, 'Alle auswählen'), sammel, sammelKorb,
      knopf('Aktualisieren', neu), zaehler);  // z. B. für Dateien, die per beA oder E-Mail-Abruf kommen
    zeigeAuswahl();
    const liste = zeilen.length ? h('ul', { class: 'dateiliste' }, zeilen) : nichts;
    filtern();

    return h('div', { class: 'dateien' }, h('div', {}, baumKnopf, baum),
      h('div', { class: 'ordnerinhalt' }, krumen,
        h('div', { class: 'ordnerkopf' }, h('h3', { tabindex: -1 }, ordner.name), eigene), erklaerung, ablage, stand, hinweise,
        werkzeuge, liste, keinTreffer));
  });

  return h('div', {},
    // Ohne karte(): Das Menü „Mehr" darf über den Rand hinausragen
    h('section', { class: 'karte offen' }, h('h2', {}, 'Dateien'), h('p', { class: 'leise' }, 'Alle Dateien dieses '
      + 'Falls. Wählen Sie einen Ordner. Ordner helfen nur beim Sortieren: Die Dateien selbst werden dabei nie '
      + 'verändert oder gelöscht.'), ansicht),
    kiAusgabe, text);
}
