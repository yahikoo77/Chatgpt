import {walletCard, applePreview} from "./wallet.js";
const app = document.querySelector("#app");
const [, page, slug] = location.pathname.split("/");
let settings, restaurant, pollTimer;
const esc = value => String(value).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const $ = id => document.getElementById(id);
const drawings = {
  scan: '<path d="M3 9V4h5m8 0h5v5M3 15v5h5m13-5v5h-5M7 8h3v3H7zm7 0h3v3h-3zm-7 6h3v3H7zm7 0h3v3h-3z"/>',
  stamp: '<path d="M8 16h8l-1-4c0-2 2-3 2-6a5 5 0 0 0-10 0c0 3 2 4 2 6zm-4 0h16v4H4zm2 7h12"/>',
  cup: '<path d="M3 9h14v4a7 7 0 0 1-14 0zm14 1h2a3 3 0 0 1 0 6h-3M3 22h15M7 5q-2-2 0-4m5 4q-2-2 0-4"/>',
  check: '<path d="m5 12 4 4L19 6"/>',
};
function icon(name) {
  return '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">' + drawings[name] + '</svg>';
}
async function request(path, data, photo = false) {
  const options = data === undefined ? {} : {method:"POST", headers:{"X-Demo":"1","Content-Type":photo ? "image/jpeg" : "application/json"}, body:photo ? data : JSON.stringify(data)};
  let response;
  try { response = await fetch(path, options); }
  catch { throw new Error("Keine Verbindung zur Demo. Bitte die Verbindung prüfen."); }
  const value = await response.json();
  if (!response.ok) {
    const err = new Error(value.error || "Die Anfrage ist fehlgeschlagen.");
    err.status = response.status;
    throw err;
  }
  return value;
}
function styleFor(r) {
  return '--ink:' + r.farbe + ';--tint:' + r.akzent;
}
function ticket(r, count, goal, reward, sample = false) {
  const circles = Array.from({length:goal}, (_,i) => '<span class="seal ' + (i < count ? 'filled' : '') + '">' + (i < count ? icon("stamp") : i + 1) + '</span>').join("");
  return '<article class="ticket" style="' + styleFor(r) + '"><div class="ticket-top"><img alt="" src="/static/' + esc(r.logo) + '"><span>STEMPELKARTE</span></div><div class="restaurant-name">' + esc(r.name) + '</div><div class="ticket-rule"></div><div class="stamps" aria-label="' + count + ' von ' + goal + ' Stempeln">' + circles + '</div><div class="ticket-foot"><span>' + esc(reward) + '</span><b>' + count + ' / ' + goal + '</b></div></article>' + (sample ? '<div class="caption"><i></i> Beispielkarte</div>' : '');
}
function home(r) {
  const steps = [
    ["scan","Karte öffnen","Der Gast scannt den Restaurant-QR. Die Karte öffnet sich direkt im Browser."],
    ["stamp","Stempel geben","Das Personal prüft die Karte und bestätigt jeden Stempel beim Besuch."],
    ["cup","Belohnung einlösen","Ist die Karte voll, löst das Personal die Belohnung am Tresen ein."]
  ];
  app.innerHTML = '<section class="hero"><div class="intro"><p class="eyebrow"><i></i> Für die Gastronomie</p><h1>Die digitale<br><em>Stempelkarte.</em></h1><p class="lead">Aus einem Besuch wird ein Wiedersehen. Deine Gäste sammeln Stempel im Browser – ganz ohne App und Gästekonto.</p><a class="button" href="/demo/' + r.slug + '">Demo ausprobieren <b aria-hidden="true">→</b></a></div><div class="poster"><div class="poster-art" aria-hidden="true"></div>' + ticket(r, settings.online ? 4 : Math.min(2,r.stempelziel),r.stempelziel,r.belohnung,true) + '</div></section><section class="steps"><h2>So funktioniert’s</h2><div class="steps-grid">' + steps.map(([i,title,desc]) => '<div class="step"><span class="step-icon">' + icon(i) + '</span><h3>' + title + '</h3><p>' + desc + '</p></div>').join("") + '</div></section>';
}
function shell(label,title,body) {
  app.innerHTML = '<section class="surface"><p class="eyebrow"><i></i>' + esc(label) + '</p><h1>' + esc(title) + '</h1>' + body + '</section>';
}
function demoPage(r) {
  shell("Restaurant-Demo · Kiel",r.name,'<div class="paper centered"><h2>Hier beginnt die Karte</h2><p>Scanne diesen Restaurant-QR mit dem Gästehandy. ' + (settings.online ? 'Deine Testkarte startet mit vier von fünf Stempeln. Den letzten gibt das Personal.' : 'Den ersten Stempel gibt das Personal am Tresen.') + '</p><img class="qr" src="/qr/' + r.slug + '" alt="Restaurant-QR zum Öffnen der Karte"><a class="button" href="/r/' + r.slug + '">Gästekarte hier öffnen <b aria-hidden="true">→</b></a><p class="hint">' + (settings.online ? 'Direkter Link zur Karte' : 'Oder im WLAN eingeben') + '<br><strong>' + esc(settings.base) + '/r/' + r.slug + '</strong></p></div>');
}
function grouped(code) { return code.match(/.{1,4}/g).join("-"); }

function walletPreview(restaurant) {
  const dialog = $("wallet");
  let latest;

  function render() {
    const pass = applePreview(walletCard(restaurant, latest));
    const panel = $("wallet-card");
    panel.style.setProperty("--ink", pass.color);
    panel.style.setProperty("--tint", pass.accent);
    $("wallet-name").textContent = pass.name;
    $("wallet-count").textContent = pass.stamps + " von " + pass.goal;
    $("wallet-reward").textContent = pass.reward;
    $("wallet-label").textContent = pass.stamps === pass.goal ? "Jetzt einlösbar" : "Belohnung";
    if (panel.dataset.version === undefined) {
      $("wallet-logo").src = pass.logo;
      $("wallet-qr").src = pass.qr;
    }
    $("wallet-code").textContent = grouped(pass.serialNumber);
    panel.dataset.version = pass.version;
    $("wallet-error").hidden = true;
    panel.hidden = false;
  }

  function update() {
    try {
      if ($("wallet-fail").checked) {
        $("wallet-fail").checked = false;
        throw new Error("Simulierter Fehler beim Aktualisieren");
      }
      render();
    } catch {
      $("wallet-card").hidden = true;
      $("wallet-error").hidden = false;
    }
  }

  $("show-wallet").onclick = () => {
    update();
    dialog.showModal();
  };
  $("wallet-close").onclick = () => dialog.close();
  dialog.onclose = () => { $("wallet-fail").checked = false; };
  $("wallet-retry").onclick = update;

  // Auch bei einem Darstellungsfehler bleibt der letzte Serverstand verfügbar.
  return state => {
    latest = state;
    $("show-wallet").disabled = false;
    if (dialog.open && $("wallet-error").hidden) update();
  };
}

async function guest(r) {
  await request("/api/open",{restaurant:r.slug});
  shell(settings.online ? "Online-Demo · Fiktive Testkarte" : "Gästekarte", "Meine Stempelkarte", `
    <div id="progress"></div>
    <button id="show-wallet" disabled>Wallet-Vorschau · Simulation <b aria-hidden="true">→</b></button>
    <div class="paper centered">
      <h2>Am Tresen zeigen</h2>
      <p id="counter-help">Das Personal scannt deinen QR oder gibt diesen Karten-Code ein.</p>
      <img class="qr" src="/api/card-qr/${r.slug}" alt="QR deiner Gästekarte">
      <strong class="code" id="code"></strong>
    </div>
    <p class="hint">Öffne die Karte beim nächsten Besuch im selben Browser. Wenn du die Browserdaten löschst, verlierst du hier den Zugang.</p>
    <p id="sync" role="status"></p>
    <dialog id="wallet" aria-labelledby="wallet-title">
      <div class="wallet-header">
        <p class="eyebrow"><i></i>Lokale Simulation</p>
        <button id="wallet-close" class="text-button">Schließen</button>
      </div>
      <h2 id="wallet-title">Wallet-Vorschau fürs iPhone</h2>
      <article id="wallet-card" hidden>
        <div class="wallet-brand"><img id="wallet-logo" alt=""><strong id="wallet-name"></strong></div>
        <div class="wallet-fields" aria-live="polite">
          <div><small>Stempel</small><strong id="wallet-count"></strong></div>
          <div><small id="wallet-label"></small><strong id="wallet-reward"></strong></div>
        </div>
        <div class="wallet-barcode">
          <img class="qr" id="wallet-qr" alt="QR deiner Gästekarte">
          <strong class="code" id="wallet-code"></strong>
        </div>
      </article>
      <div id="wallet-error" role="alert" hidden>
        <p>Die Vorschau konnte nicht aktualisiert werden. Deine Buchung bleibt gespeichert.</p>
        <button id="wallet-retry">Vorschau erneut laden</button>
      </div>
      <p id="wallet-sync" role="status"></p>
      <p class="hint">Die Simulation zeigt deine Gästekarte im Browser. Sie legt keinen Pass auf deinem iPhone ab.</p>
      <details>
        <summary>Fehlerfall testen</summary>
        <label><input id="wallet-fail" type="checkbox"> Nächstes Vorschau-Update scheitern lassen</label>
      </details>
    </dialog>`);
  if (settings.online) {
    $("show-wallet").remove();
    $("wallet").remove();
    $("counter-help").textContent = "Zeige dem Personal deinen Karten-Code.";
  }
  const updatePreview = settings.online ? null : walletPreview(r);
  let lastVersion = -1;
  async function refresh() {
    clearTimeout(pollTimer);
    if (settings.online && document.hidden) {
      pollTimer = setTimeout(refresh, 2000);
      return;
    }
    try {
      const state = await request("/api/card/" + r.slug);
      if (state.version !== lastVersion) {
        $("progress").innerHTML = ticket(r,state.stamps,state.goal,state.reward) + '<p class="notice" role="status">' + (state.stamps === state.goal ? 'Karte voll! Deine Belohnung ist bereit.' : state.stamps === 0 && state.version > 0 ? 'Belohnung eingelöst. Du kannst wieder sammeln.' : state.stamps + ' von ' + state.goal + ' Stempeln gesammelt.') + '</p>';
        $("code").textContent = grouped(state.code);
        lastVersion = state.version;
        updatePreview?.(state);
      }
      $("sync").textContent = "";
      if (!settings.online) $("wallet-sync").textContent = "";
    } catch (error) {
      $("sync").textContent = error.message;
      if (!settings.online) $("wallet-sync").textContent = "Stand eventuell veraltet. " + error.message;
    }
    pollTimer = setTimeout(refresh, 2000);
  }
  await refresh();
}
function feedback(message) { $("feedback").textContent = message; }
function login(message = "") {
  shell("Personalbereich","Am Tresen anmelden",'<form class="paper" id="login"><label for="restaurant">Restaurant</label><select id="restaurant">' + settings.restaurants.map(r => '<option value="' + r.slug + '">' + esc(r.name) + '</option>').join("") + '</select><label for="password">Personal-Kennwort</label><input id="password" type="password" autocomplete="current-password" required><button>Anmelden <b aria-hidden="true">→</b></button><p class="feedback" id="feedback" role="status"></p></form>');
  feedback(message);
  $("login").onsubmit = async e => {
    e.preventDefault();
    try { const result = await request("/api/login",{restaurant:$("restaurant").value,password:$("password").value}); staff(result.restaurant); }
    catch (error) { feedback(error.message); }
  };
}
async function photoCode(file) {
  const picture = new Image();
  const url = URL.createObjectURL(file);
  try {
    picture.src = url;
    try { await picture.decode(); }
    catch { throw new Error("Foto nicht lesbar. Bitte den Karten-Code eingeben."); }
    const scale = Math.min(1,1400 / Math.max(picture.width,picture.height));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1,Math.round(picture.width * scale));
    canvas.height = Math.max(1,Math.round(picture.height * scale));
    canvas.getContext("2d").drawImage(picture,0,0,canvas.width,canvas.height);
    const blob = await new Promise(resolve => canvas.toBlob(resolve,"image/jpeg",0.82));
    if (!blob) throw new Error("Foto nicht lesbar.");
    return (await request("/api/photo",blob,true)).code;
  } finally { URL.revokeObjectURL(url); }
}
function staff(slug) {
  const r = settings.restaurants.find(r => r.slug === slug);
  shell("Personalbereich · " + r.name,"Karte prüfen",'<div class="paper"><form id="lookup"><fieldset id="fields"><label class="photo-button" for="photo">' + icon("scan") + ' Karten-QR fotografieren<input type="file" id="photo" accept="image/*" capture="environment"></label><p class="hint">Keine Kamera? Gib den Code von der Gästekarte ein.</p><label for="entry">Karten-Code</label><input id="entry" autocomplete="off" autocapitalize="characters" spellcheck="false" placeholder="XXXX-XXXX-XXXX" required maxlength="24"><button>Karte prüfen <b aria-hidden="true">→</b></button></fieldset></form><div id="checked"></div><p class="feedback" id="feedback" role="status"></p></div><button class="text-button" id="logout">Abmelden</button>');
  if (settings.online) {
    document.querySelector(".photo-button").remove();
    document.querySelector("#lookup .hint").textContent = "Gib den Code von der Testkarte ein.";
  }
  function fail(err) { if (err.status === 401) login(err.message); else feedback(err.message); }
  async function check(readCode) {
    $("fields").disabled = true;
    feedback("Karte wird geprüft …");
    try {
      // Unsere Karten verwenden Base32. Dort gibt es ein O, aber keine Null.
      const code = (await readCode()).replace(/[\s-]/g, "").toUpperCase().replaceAll("0", "O");
      const card = await request("/api/lookup",{code});
      $("lookup").hidden = true;
      const full = card.stamps === card.goal;
      $("checked").innerHTML = '<p class="eyebrow">Geprüfte Karte</p><h2>' + card.stamps + ' von ' + card.goal + ' Stempeln</h2><p>Karten-Code <strong>' + esc(grouped(code)) + '</strong><br>Belohnung: ' + esc(card.reward) + '</p><button id="confirm">' + (full ? "Belohnung einlösen" : "Stempel geben") + '</button><button class="text-button" id="next">Andere Karte prüfen</button>';
      feedback("");
      $("next").onclick = () => staff(slug);
      $("confirm").onclick = async () => {
        $("confirm").disabled = true;
        $("next").disabled = true;
        try {
          const result = await request("/api/" + (full ? "redeem" : "stamp"),{code,version:card.version});
          $("checked").innerHTML = '<div class="success-icon">' + icon("check") + '</div><h2>' + (result.repeat ? "Schon verbucht" : full ? "Belohnung eingelöst" : "Stempel gegeben") + '</h2><p>' + (result.repeat && full ? "Diese Belohnung wurde bereits eingelöst. " : "") + 'Neuer Stand: ' + result.stamps + ' von ' + result.goal + ' Stempeln.</p><button id="next">Nächste Karte prüfen</button>';
          $("next").onclick = () => staff(slug);
          feedback("");
        } catch (err) {
          if ($("confirm")) { $("confirm").disabled = false; $("next").disabled = false; }
          fail(err);
        }
      };
    } catch (err) {
      $("fields").disabled = false;
      if (!settings.online) $("photo").value = "";
      fail(err);
    }
  }
  $("lookup").onsubmit = e => { e.preventDefault(); const code = $("entry").value; check(() => code); };
  if (!settings.online) $("photo").onchange = e => { const file = e.target.files[0]; if (file) check(() => photoCode(file)); };
  $("logout").onclick = async () => {
    try { await request("/api/logout",{}); login(); } catch (err) { fail(err); }
  };
}
async function start() {
  settings = await request("/api/settings");
  if (settings.online) {
    document.querySelector("footer span:last-child").textContent = "Online-Demo · Fiktive Testdaten";
  }
  restaurant = settings.restaurants.find(r => r.slug === slug) || settings.restaurants[0];
  if (page === "r") await guest(restaurant);
  else if (page === "demo") demoPage(restaurant);
  else if (page === "personal") {
    try { staff((await request("/api/staff")).restaurant); }
    catch (error) { if (error.status === 401) login(); else throw error; }
  } else home(restaurant);
}
start().catch(error => shell("Lokale Demo","Verbindung prüfen",'<p>' + esc(error.message) + '</p><a href="">Erneut laden</a>'));
