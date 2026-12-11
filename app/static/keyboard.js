"use strict";
/* =========================================================================
 * Quickscan – Bildschirmtastatur (für den Touchscreen der Anzeige)
 * =========================================================================
 *
 * Wofür: Barcode von Hand eingeben (Button oben rechts) und Notizen zu
 * Artikeln schreiben. Im Vollbild-Kiosk gibt es keine System-Tastatur,
 * deshalb bringt die Anzeige ihre eigene mit. Kein Framework, keine
 * Abhängigkeiten.
 *
 * Bedienung:
 *   * Deutsches Layout (QWERTZ) mit Umlauten und ß.
 *   * ⇧ = nächster Buchstabe groß; zweimal schnell antippen = Feststelltaste.
 *   * „?123“ schaltet auf Ziffern und Sonderzeichen (@ # € % & …), „ABC“ zurück.
 *   * ⌫ löscht das letzte Zeichen, „Leeren“ den ganzen Text.
 *   * Enter-Taste (Beschriftung je nach Zweck, z. B. „Speichern“) und
 *     „Abbrechen“ schließen die Tastatur.
 *
 * Schnittstelle (wird von app.js benutzt):
 *   OSK.open({ value, maxLength, enterLabel, physical, onChange(text), onEnter(text), onCancel() })
 *   OSK.close()      Tastatur ausblenden (ohne Rückruf)
 *   OSK.isOpen()
 *   OSK.height()     Höhe in Pixeln (damit app.js Platz schaffen kann)
 *
 * Der Text wird nur hier gehalten und über onChange gemeldet; die Anzeige
 * des Textes (Eingabefeld) macht der Aufrufer. Tastendrücke einer echten
 * Tastatur werden am Pi bewusst NICHT übernommen: Der Barcode-Scanner ist auch
 * eine Tastatur und würde sonst in das Feld tippen. Ausnahme physical: true –
 * die Liste läuft im Browser eines PCs (Webinterface), dort darf die echte
 * Tastatur mittippen (Enter = übernehmen, Esc = abbrechen, ⌫ = löschen).
 *
 * Aussehen: style.css, Abschnitt "Bildschirmtastatur" (#osk).
 */
const OSK = (() => {
  // Tastenreihen je Ebene. Sondertasten: ⇧ Umschalt, ⌫ Rückschritt,
  // sym/abc Ebenenwechsel, space Leertaste, clear Leeren, cancel, enter.
  const LETTERS = [
    ["1", "2", "3", "4", "5", "6", "7", "8", "9", "0", "ß", "⌫"],
    ["q", "w", "e", "r", "t", "z", "u", "i", "o", "p", "ü"],
    ["a", "s", "d", "f", "g", "h", "j", "k", "l", "ö", "ä"],
    ["⇧", "y", "x", "c", "v", "b", "n", "m", ",", ".", "-"],
    ["sym", "@", "space", "/", "clear", "cancel", "enter"],
  ];
  const SYMBOLS = [
    ["1", "2", "3", "4", "5", "6", "7", "8", "9", "0", "⌫"],
    ["@", "#", "€", "%", "&", "*", "-", "+", "(", ")", "="],
    ["!", "\"", "§", "$", "/", "?", "'", ":", ";", "_"],
    ["<", ">", "[", "]", "{", "}", "\\", "|", "~", "^", "°"],
    ["abc", ".", "space", ",", "clear", "cancel", "enter"],
  ];
  const LABELS = { "⌫": "⌫", "⇧": "⇧", sym: "?123", abc: "ABC", space: "Leertaste",
                   clear: "Leeren", cancel: "Abbrechen" };
  // CSS-Klasse der Sondertasten (k-…, Breite/Farbe in style.css); alle anderen: k-char
  const SPECIAL = { "⌫": "bs", "⇧": "shift", sym: "sym", abc: "abc", space: "space",
                    clear: "clear", cancel: "cancel", enter: "enter" };

  let el = null;          // <div id="osk">
  let opts = null;        // Optionen des aktuellen open()
  let text = "";
  let layer = "letters";  // letters | symbols
  let shift = false, caps = false, lastShift = 0;

  function build() {
    el = document.createElement("div");
    el.id = "osk";
    el.hidden = true;
    el.setAttribute("translate", "no");
    // Tastendruck: ein Listener für alle Tasten (Ereignis-Delegation)
    el.addEventListener("click", (e) => {
      const b = e.target.closest("button[data-k]");
      if (b) press(b.dataset.k);
    });
    // Tippen auf die Tastatur soll nie etwas dahinter auslösen
    el.addEventListener("pointerdown", (e) => e.stopPropagation());
    document.body.appendChild(el);
  }

  function render() {
    const rows = layer === "letters" ? LETTERS : SYMBOLS;
    const upper = shift || caps;
    el.innerHTML = rows.map((row) => `<div class="row">${row.map((k) => {
      let label = LABELS[k] || (upper && layer === "letters" ? k.toUpperCase() : k);
      if (k === "enter") label = (opts && opts.enterLabel) || "OK";
      const cls = ["key", "k-" + (SPECIAL[k] || "char")];
      if (k === "⇧" && (shift || caps)) cls.push("on");
      if (k === "⇧" && caps) cls.push("caps");
      const attr = k.replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");
      const lab = label.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
      return `<button type="button" class="${cls.join(" ")}" data-k="${attr}">${lab}</button>`;
    }).join("")}</div>`).join("");
  }

  function changed() {
    if (opts && opts.onChange) opts.onChange(text);
  }

  function press(k) {
    if (!opts) return;
    const max = opts.maxLength || 200;
    switch (k) {
      case "⌫": text = text.slice(0, -1); changed(); return;
      case "clear": text = ""; changed(); return;
      case "space": if (text.length < max) { text += " "; changed(); } return;
      case "sym": layer = "symbols"; render(); return;
      case "abc": layer = "letters"; render(); return;
      case "⇧": {
        const now = Date.now();
        if (caps) { caps = false; shift = false; }
        else if (shift && now - lastShift < 500) { caps = true; }   // zweimal schnell = Feststelltaste
        else { shift = !shift; }
        lastShift = now;
        render();
        return;
      }
      case "cancel": { const o = opts; close(); if (o.onCancel) o.onCancel(); return; }
      case "enter": { const o = opts, t = text; close(); if (o.onEnter) o.onEnter(t); return; }
      default: {
        if (text.length >= max) return;
        const upper = (shift || caps) && layer === "letters";
        text += upper ? k.toUpperCase() : k;
        if (shift && !caps) { shift = false; render(); }   // Umschalt gilt nur für ein Zeichen
        changed();
      }
    }
  }

  // Echte Tastatur (nur mit Option physical, siehe oben). capture: vor app.js,
  // damit dort weder der Browser-Scanner noch Esc-Schließen zusätzlich reagiert.
  window.addEventListener("keydown", (e) => {
    if (!opts || !opts.physical || e.metaKey) return;
    if (e.key === "Enter") press("enter");
    else if (e.key === "Escape") press("cancel");
    else if (e.key === "Backspace") press("⌫");
    else if (e.key.length === 1 && !(e.ctrlKey && !e.altKey)) {   // AltGr = Strg+Alt (z. B. @)
      if (text.length >= (opts.maxLength || 200)) return;
      text += e.key;
      changed();
    } else return;
    e.preventDefault();
    e.stopPropagation();
  }, true);

  function open(o) {
    if (!el) build();
    opts = o || {};
    text = String(opts.value || "");
    layer = "letters"; shift = false; caps = false;
    render();
    el.hidden = false;
    document.body.classList.add("osk-open");
    changed();
  }

  function close() {
    opts = null;
    if (el) el.hidden = true;
    document.body.classList.remove("osk-open");
  }

  return {
    open, close,
    isOpen: () => !!opts,
    height: () => (el && !el.hidden ? el.getBoundingClientRect().height : 0),
  };
})();
