"""Dashboard page. Live mode: served by scripts/serve.py and polls /api/*.
Static mode: render() embeds one result into a standalone HTML file."""
from __future__ import annotations

import json
from pathlib import Path


def page(payload: dict | None = None, token: str = "") -> str:
    data = json.dumps(payload, ensure_ascii=False, default=str).replace("</", "<\\/") if payload else "null"
    return TEMPLATE.replace("__TOKEN__", token).replace("__DATA__", data)


def render(payload: dict, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(page(payload), encoding="utf-8")
    return path


TEMPLATE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="color-scheme" content="dark light"><script>document.documentElement.dataset.theme=localStorage.getItem("theme")||"dark"</script>
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Trading Signals</title>
<style>
:root,[data-theme=light]{color-scheme:light;--bg:#efe7da;--card:#faf5ec;--soft:#f6efe3;--soft2:#f8f0e0;--ink:#3a3027;--ink2:#4a3f35;--mute:#857868;--line:#e2d8c6;--line3:#e3cfa8;--buy:#3d7a36;--buybg:#e2ecd3;--buyline:#b5cf9c;--buyrgb:61,122,54;--sell:#a33b2b;--sellbg:#f5ddd2;--sellline:#e3a993;--sellrgb:163,59,43;--wait:#6b5f52;--waitbg:#ece3d4;--warn:#92400e;--warnbg:#f6e6c0;--warnline:#e0b96a;--accent:#a4562a;--accent2:#7a3b22;--onacc:#faf5ec;--holdbg:#e7e9d3;--hold:#5b6b3a;--strongbg:#d3e5bf;--strongink:#2f5a2a;--weakbg:#f6e0c8;--weakink:#9a3412;--ok:#5a9a4a;--bad:#c0503a;--amber:#f59e0b;--idle:#b0a493;--idle2:#d8cdbb;--flashup:#9fd08a;--flashdn:#f0a08a;--shadow:rgba(58,48,39,.18)}
[data-theme=dark]{color-scheme:dark;--bg:#1c1f22;--card:#24282c;--soft:#2a2f33;--soft2:#2e2b25;--ink:#d6d2c9;--ink2:#bdb8ae;--mute:#8e8a82;--line:#353a3f;--line3:#4d4637;--buy:#86c08a;--buybg:#1f3326;--buyline:#3c5e43;--buyrgb:134,192,138;--sell:#e3907f;--sellbg:#3b2523;--sellline:#6b3e37;--sellrgb:227,144,127;--wait:#a7a299;--waitbg:#2e3337;--warn:#e0b26a;--warnbg:#3a3020;--warnline:#6b5630;--accent:#d0925f;--accent2:#a86a3e;--onacc:#1c1f22;--holdbg:#2c3224;--hold:#b4c189;--strongbg:#24402b;--strongink:#a5d6a0;--weakbg:#3d2c20;--weakink:#e8a77c;--ok:#6fae6c;--bad:#d06a58;--amber:#d9a03a;--idle:#6b675f;--idle2:#4a4f55;--flashup:#2f5d36;--flashdn:#6a3229;--shadow:rgba(0,0,0,.45)}
input,select,textarea{color:var(--ink);background:var(--card)}a{color:var(--accent)}
*{box-sizing:border-box}body{margin:0;font:14px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;background:var(--bg);color:var(--ink)}
header{position:sticky;top:0;z-index:60;background:var(--card);border-bottom:1px solid var(--line);padding:12px 24px;display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between}
h1{font-size:18px;margin:0}#clock{font-variant-numeric:tabular-nums;font-weight:800;font-size:20px;color:var(--accent);line-height:1.1;min-width:118px}#clock small{display:block;font-size:11px;font-weight:600;color:var(--mute)}.sub{color:var(--mute);font-size:12px}
.pill{display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;font-weight:600}.paper{background:var(--warnbg);color:var(--warn)}
.status{display:flex;gap:10px;align-items:center;flex-wrap:wrap;font-size:12px;color:var(--mute)}
.dot{width:9px;height:9px;border-radius:50%;display:inline-block;margin-right:4px;vertical-align:middle}
.live{background:var(--ok);box-shadow:0 0 0 3px var(--buybg)}.updating{background:var(--amber);animation:pulse 1s infinite}.error{background:var(--bad)}.static,.starting{background:var(--idle)}
@keyframes pulse{50%{opacity:.35}}
button.btn{border:1px solid var(--line);background:var(--card);border-radius:8px;padding:5px 10px;font:inherit;font-size:12px;cursor:pointer}button.btn:hover{background:var(--waitbg)}
nav{display:flex;gap:2px;padding:0 24px;background:var(--card);border-bottom:1px solid var(--line);overflow-x:auto}
nav button{border:0;background:none;padding:12px 13px;font:inherit;color:var(--mute);cursor:pointer;border-bottom:2px solid transparent;white-space:nowrap}
nav button.on{color:var(--ink);border-bottom-color:var(--accent);font-weight:600}
main{padding:20px 24px;max-width:1320px;margin:0 auto}
section{display:none}section.on{display:block}
h2{font-size:15px;margin:22px 0 8px}section>h2:first-child,section>div:first-child h2{margin-top:0}
.note{color:var(--mute);font-size:12px;margin:0 0 10px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px}
.tile{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px}
.tile .k{color:var(--mute);font-size:12px}.tile .v{font-size:18px;font-weight:600;margin-top:4px}.tile .d{font-size:12px;color:var(--mute);margin-top:2px}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);border-radius:10px;overflow:hidden}
th,td{padding:9px 10px;text-align:left;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:11px;text-transform:uppercase;letter-spacing:.03em;color:var(--mute);background:var(--soft);font-weight:600}
td.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}th.n{text-align:right}
tr.row{cursor:pointer}tr.row:hover td{background:var(--soft)}
tr.det td{background:var(--soft);padding:12px}tr.det{display:none}tr.det.open{display:table-row}
.act{font-weight:700;font-size:11px;padding:3px 8px;border-radius:6px;display:inline-block;min-width:44px;text-align:center;white-space:nowrap}
.BUY{background:var(--buybg);color:var(--buy)}.SELL{background:var(--sellbg);color:var(--sell)}.WAIT,.HOLD{background:var(--waitbg);color:var(--wait)}.HOLDX{background:var(--holdbg);color:var(--hold)}
.what{font-weight:600}.plain{color:var(--mute);font-size:12px;margin-top:2px}
.vline{font-size:12px;margin-top:4px;color:var(--ink2)}.vline b{color:var(--accent);font-weight:600;cursor:pointer}
.strip{display:flex;gap:2px}.strip span{width:20px;height:15px;border-radius:3px;display:inline-block}
.striph{display:flex;gap:2px;font-size:9px;color:var(--mute);text-transform:none;letter-spacing:0}.striph span{width:20px;text-align:center}
.conf{display:inline-block;width:42px;height:6px;background:var(--line);border-radius:3px;vertical-align:middle;margin-right:6px}.conf i{display:block;height:100%;border-radius:3px;background:var(--accent)}
.why{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:10px}
.box{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 12px}
.box h4{margin:0 0 6px;font-size:12px;text-transform:uppercase;letter-spacing:.03em;color:var(--mute)}
.box.verdict{grid-column:1/-1;border-color:var(--line3);background:var(--soft2)}.box.verdict p{margin:0;font-weight:500}
.box.fake{border-color:var(--line3);background:var(--soft2)}
.box ul{margin:0;padding-left:16px}.box li{margin:3px 0}
.box a{color:var(--ink)}.empty-s{color:var(--mute);font-size:12px}
.flag{color:var(--warn)}
.empty{background:var(--card);border:1px dashed var(--line);border-radius:10px;padding:16px;color:var(--mute)}
.news{display:grid;grid-template-columns:1fr 1fr;gap:16px}@media(max-width:900px){.news{grid-template-columns:1fr}}
.item{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 12px;margin-bottom:8px}
.item a{color:var(--ink);text-decoration:none;font-weight:500}.item a:hover{text-decoration:underline}
.meta{color:var(--mute);font-size:12px;margin-top:3px}
.sent{font-size:11px;font-weight:600;padding:1px 6px;border-radius:4px;white-space:nowrap}
.pos{background:var(--buybg);color:var(--buy)}.neg{background:var(--sellbg);color:var(--sell)}.neu{background:var(--waitbg);color:var(--wait)}
.up{color:var(--buy)}.down{color:var(--sell)}
.tools{display:flex;gap:8px;margin-bottom:10px;flex-wrap:wrap}
.tools input,.tools select{padding:7px 10px;border:1px solid var(--line);border-radius:8px;font:inherit;background:var(--card)}
.warnbox{background:var(--warnbg);color:var(--warn);border-radius:8px;padding:10px 12px;font-size:13px;margin-bottom:14px}
.cols{display:grid;grid-template-columns:2fr 1fr;gap:16px}@media(max-width:1000px){.cols{grid-template-columns:1fr}}
.acct{display:flex;gap:14px;flex-wrap:wrap;align-items:center;font-size:12px;color:var(--mute);padding:8px 24px;background:var(--soft);border-bottom:1px solid var(--line)}
.acct b{color:var(--ink)}.kill{border:1px solid var(--sellline);color:var(--sell);background:var(--card)}.kill.on{background:var(--sell);color:var(--onacc);border-color:var(--sell)}
.tb{display:grid;grid-template-columns:1fr 1fr;gap:3px;min-width:138px}
.tb button{border:1px solid var(--line);background:var(--card);border-radius:6px;font:inherit;font-size:11px;padding:3px 6px;cursor:pointer;white-space:nowrap}
.tb .rb{color:var(--buy);border-color:var(--buyline)}.tb .rs{color:var(--sell);border-color:var(--sellline)}.tb .pb,.tb .ps{color:var(--wait);border-style:dashed}
.tb button:disabled{opacity:.35;cursor:not-allowed}
.modal{position:fixed;inset:0;background:rgba(0,0,0,.5);display:none;align-items:flex-start;justify-content:center;padding-top:6vh;z-index:9}.modal.on{display:flex}
.ticket{background:var(--card);border-radius:12px;width:min(560px,94vw);max-height:88vh;overflow:auto;box-shadow:0 20px 50px rgba(0,0,0,.25)}
.ticket .hd{padding:14px 18px;font-weight:700;font-size:15px;border-bottom:1px solid var(--line)}.ticket .hd.real{background:var(--sellbg);color:var(--sell)}.ticket .hd.paper{background:var(--waitbg)}
.ticket .bd{padding:14px 18px;display:grid;grid-template-columns:1fr 1fr;gap:10px 14px}
.ticket label{font-size:12px;color:var(--mute);display:block}.ticket input[type=number],.ticket select{width:100%;padding:7px 9px;border:1px solid var(--line);border-radius:8px;font:inherit;margin-top:3px}
.ticket .full{grid-column:1/-1}.ticket .chk{display:flex;gap:8px;align-items:flex-start;font-size:13px;color:var(--ink)}.ticket .chk input{margin-top:3px}
.ticket .sum{background:var(--soft);border-radius:8px;padding:10px 12px;font-size:13px}.ticket .ft{padding:12px 18px;border-top:1px solid var(--line);display:flex;gap:8px;justify-content:flex-end;align-items:center}
.ticket .err{color:var(--sell);font-size:13px;margin-right:auto}
.btn.primary{background:var(--accent);color:var(--onacc);border-color:var(--accent)}.btn.danger{background:var(--sell);color:var(--onacc);border-color:var(--sell)}
.mode{font-size:10px;font-weight:700;padding:2px 6px;border-radius:4px}.mode.paper{background:var(--line);color:var(--ink2)}.mode.real{background:var(--sellbg);color:var(--sell)}
.lossbar{width:90px;height:6px;background:var(--line);border-radius:3px;display:inline-block;vertical-align:middle}.lossbar i{display:block;height:100%;border-radius:3px}
.stats{display:grid;grid-template-columns:1fr 1fr;gap:12px}@media(max-width:800px){.stats{grid-template-columns:1fr}}
.box.ai{border-color:var(--line3);background:var(--soft)}
.rc{display:grid;grid-template-columns:1fr 1fr;gap:3px 4px;margin-top:4px;font-size:11px;min-width:150px}.rc label{display:flex;gap:3px;align-items:center;white-space:nowrap;color:var(--ink2);cursor:pointer}
.rc .pair{grid-column:1/-1;display:grid;grid-template-columns:34px 1fr 1fr;gap:3px;align-items:center}.rc .pair span{color:var(--mute)}
.tb .cb{color:var(--onacc);background:var(--accent);border-color:var(--accent);font-weight:700}.tb .cs{color:var(--onacc);background:var(--accent2);border-color:var(--accent2);font-weight:700}
.tb .armed{background:var(--warnbg);color:var(--warn);border-color:var(--warnline);grid-column:1/-1}
.lq{white-space:nowrap;display:inline-block;padding:1px 5px;border-radius:5px}.lq b{font-weight:800}.lq small{font-size:11px;margin-left:4px;font-weight:700}
.lq.u small,.lq.u .ar{color:var(--buy)}.lq.d small,.lq.d .ar{color:var(--sell)}.lq.fu{animation:fu 1.4s ease-out}.lq.fd{animation:fd 1.4s ease-out}
.lqs{display:block;font-size:10px;color:var(--mute)}

.bestp{margin:0;padding:10px 24px;background:var(--soft);border-bottom:1px solid var(--line);font-size:12px}
.bestp .hd{display:flex;flex-wrap:wrap;gap:10px;align-items:center}.bestp .hd b.t{font-size:14px}
.bestp label.ck{display:inline-flex;gap:4px;align-items:center;cursor:pointer;padding:3px 8px;border:1px solid var(--line);border-radius:999px;background:var(--card)}
.bestp input[type=number]{width:100px;padding:4px 6px;border:1px solid var(--line);border-radius:6px;font:inherit}
.bestp select{padding:4px 6px;border:1px solid var(--line);border-radius:6px;font:inherit}
.bestp table{margin-top:8px;font-size:12px}.bestp td,.bestp th{padding:5px 8px}.bestp .sure{font-weight:800}
.bestp.on{box-shadow:inset 4px 0 0 var(--buy)}
.bot{margin:4px 0 12px;padding:8px 12px;border:1px solid var(--line);border-radius:8px;background:var(--soft)}.bot.on{border-color:var(--buy);box-shadow:inset 4px 0 0 var(--buy)}.bot .btn{margin-top:4px}.bt{font-weight:700}
tr.pos.win>td{background:rgba(var(--buyrgb),.09)}tr.pos.lose>td{background:rgba(var(--sellrgb),.09)}tr.pos.win>td:first-child{box-shadow:inset 5px 0 0 var(--buy)}tr.pos.lose>td:first-child{box-shadow:inset 5px 0 0 var(--sell)}
.lt{display:inline-block;padding:1px 6px;border-radius:5px;font-weight:800;font-size:14px}.lt.u{color:var(--buy)}.lt.d{color:var(--sell)}
.lt.fu{animation:fu 1.6s ease-out}.lt.fd{animation:fd 1.6s ease-out}@keyframes fu{0%{background:var(--flashup)}100%{background:transparent}}@keyframes fd{0%{background:var(--flashdn)}100%{background:transparent}}
.pl{font-weight:800;font-size:14px}.pl small{display:block;font-weight:600;font-size:11px}
.fresh{font-size:11px;color:var(--mute)}.fresh.stale{color:var(--sell);font-weight:700}
#cpanel .ct.win{box-shadow:inset 5px 0 0 var(--buy);background:rgba(var(--buyrgb),.06)}#cpanel .ct.lose{box-shadow:inset 5px 0 0 var(--sell);background:rgba(var(--sellrgb),.06)}
#cpanel{position:fixed;right:14px;bottom:14px;width:330px;max-height:72vh;overflow:auto;background:var(--card);border:1px solid var(--line3);border-radius:12px;box-shadow:0 8px 28px var(--shadow);z-index:40;display:none;font-size:12px}
#cpanel .ch{position:sticky;top:0;background:var(--accent);color:var(--onacc);padding:8px 12px;font-weight:700;display:flex;justify-content:space-between;align-items:center;cursor:pointer;border-radius:12px 12px 0 0}
#cpanel .ct{padding:9px 12px;border-bottom:1px solid var(--line)}#cpanel .ct:last-child{border-bottom:0}
#cpanel .g{display:grid;grid-template-columns:repeat(3,1fr);gap:4px 8px;margin:6px 0}#cpanel .g div{background:var(--soft);border-radius:6px;padding:4px 6px}#cpanel .g b{display:block;font-size:13px}
#cpanel .k{font-size:10px;color:var(--mute);text-transform:uppercase;letter-spacing:.03em}
#cpanel.min .ct{display:none}
@media(min-width:1300px){body.cp main{padding-right:350px}}
.rc .auto.cl label{color:var(--accent)}
.rc .pair.q4{grid-template-columns:30px 1fr 36px 1fr}
.rc .auto{grid-column:1/-1;display:flex;gap:10px}.rc .auto label{font-weight:600}
.rc input:disabled{opacity:.45;background:var(--waitbg)}
.rc input[type=text]{width:100%;padding:2px 5px;border:1px solid var(--line);border-radius:5px;font:inherit;font-size:11px;background:var(--card)}
.sw{display:inline-flex;align-items:center;gap:6px;cursor:pointer;user-select:none}.sw input{display:none}.sw i{width:30px;height:17px;border-radius:9px;background:var(--idle2);position:relative;transition:.15s}.sw i:after{content:"";position:absolute;left:2px;top:2px;width:13px;height:13px;border-radius:50%;background:var(--card);transition:.15s}
.sw input:checked+i{background:var(--ok)}.sw.red input:checked+i{background:var(--bad)}.sw input:checked+i:after{left:15px}.sw input:disabled+i{opacity:.4}
.hz{display:inline-flex;border:1px solid var(--line);border-radius:8px;overflow:hidden;margin-bottom:12px}.hz button{border:0;background:var(--card);padding:6px 14px;font:inherit;cursor:pointer}.hz button.on{background:var(--accent);color:var(--onacc)}
.sc{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:10px}
.scard{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px}.scard h3{margin:0 0 4px;font-size:14px;display:flex;justify-content:space-between;gap:8px}
.scard ul{margin:6px 0 0;padding-left:16px;font-size:12px;color:var(--ink2)}.scard li{margin:2px 0}
.est{white-space:nowrap;line-height:1.35}.est .ev{font-weight:800;font-size:14px}.est .tag{font-size:10px;letter-spacing:.04em;color:var(--mute);text-transform:uppercase}.est .lv{font-size:10px;color:var(--accent)}
.drv td{padding:3px 6px;font-size:12px}.drv .p{text-align:right;font-weight:700;white-space:nowrap}
.lb{font-size:11px;font-weight:700;padding:2px 7px;border-radius:5px;white-space:nowrap}
.lb.Strong{background:var(--strongbg);color:var(--strongink)}.lb.Good{background:var(--buybg);color:var(--buy)}.lb.Neutral{background:var(--waitbg);color:var(--wait)}.lb.Weak{background:var(--weakbg);color:var(--weakink)}.lb.Avoid{background:var(--sellbg);color:var(--sell)}
.heat td{padding:4px 3px;text-align:center;font-size:11px;min-width:34px}.heat td.nm{text-align:left;white-space:nowrap;font-size:12px;padding-left:8px}
.eff{font-size:11px;font-variant-numeric:tabular-nums;color:var(--mute)}
</style></head><body>
<header><div style="display:flex;gap:18px;align-items:center"><div id="clock" title="Present time in India (IST)"></div><div><h1>Trading Signals</h1><div class="status" id="status"></div></div></div>
<div style="display:flex;gap:10px;align-items:center"><span class="sub">Signals, not guarantees. Paper-trade first. Always respect the max loss.</span><button class="btn" id="themeBtn" onclick="toggleTheme()" title="Switch between the dark (easy on the eyes) and light page"></button></div></header>
<script>function themeLabel(){document.getElementById('themeBtn').textContent=document.documentElement.dataset.theme==='dark'?'☀ Light page':'☾ Dark page'}
function tickClock(){const d=new Date(),o={timeZone:'Asia/Kolkata'};document.getElementById('clock').innerHTML=d.toLocaleTimeString('en-IN',{...o,hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:true})+'<small>'+d.toLocaleDateString('en-IN',{...o,weekday:'short',day:'numeric',month:'short'})+' · IST</small>'}tickClock();setInterval(tickClock,1000)
function toggleTheme(){const t=document.documentElement.dataset.theme==='dark'?'light':'dark';document.documentElement.dataset.theme=t;localStorage.setItem('theme',t);themeLabel()}themeLabel()</script>
<div class="acct" id="acct" style="display:none"></div>
<div id="bestbar" style="display:none"></div>
<nav id="nav"></nav>
<div class="modal" id="modal"><div class="ticket" id="ticket"></div></div><aside id="cpanel"></aside><main id="main"><div class="empty">Loading… the first analysis can take 2 to 4 minutes after starting.</div></main><main id="askmain" style="padding-top:0"><section id="ask"><h2>Ask AI (runs on this Mac)</h2><p class="note">Your local model (Ollama) answers using the app's own data: live signals, open trades, option maths (fair premium, IV, time decay, delta, vega, break-even) calculated by the app, your past trades and the news archive with its scam / pump flags. Nothing leaves this Mac. On an 8 GB Mac an answer takes 20-90 seconds.</p>
<div id="asklog"></div>
<div class="tools" style="display:flex;gap:8px;align-items:flex-start;margin-top:10px"><textarea id="askq" rows="3" style="flex:1;border:1px solid var(--line);border-radius:8px;padding:8px;font:inherit" placeholder="e.g. Is the NIFTY put overpriced today? How much does it lose per day from time decay? What happened to my SENSEX trades before?"></textarea>
<div style="display:flex;flex-direction:column;gap:6px"><button class="btn" id="askgo" onclick="askSend()">Ask</button><button class="btn" onclick="ASKH=[];askDraw()">Clear</button></div></div></section></main>
<script id="data" type="application/json">__DATA__</script>
<script>
const EMBED=JSON.parse(document.getElementById('data').textContent);const LIVE=!EMBED;
let D=EMBED,ST=null,tab=location.hash.slice(1)||'overview',openRows=new Set();
const TFS=["5m","10m","20m","30m","1h","2h","3h","4h","1d","1M"];
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const num=(v,d=2)=>v==null||v===''?'–':Number(v).toLocaleString('en-IN',{maximumFractionDigits:d});
const inr=v=>v==null?'–':'₹'+num(v,0);
const pct=v=>v==null?'–':`<span class="${v>=0?'up':'down'}">${v>=0?'+':''}${num(v,1)}%</span>`;
const color=s=>{if(s==null)return 'var(--line)';const a=Math.min(1,Math.abs(s)*1.4);return s>=0?`rgba(var(--buyrgb),${.15+a*.85})`:`rgba(var(--sellrgb),${.15+a*.85})`};
const strip=tf=>'<div class="strip">'+TFS.map(t=>`<span title="${t}: ${tf&&tf[t]!=null?tf[t]:'n/a'}" style="background:${color(tf?tf[t]:null)}"></span>`).join('')+'</div>';
const striph='<div class="striph">'+TFS.map(t=>`<span>${t}</span>`).join('')+'</div>';
const vcls=v=>/SELL|BOOK PROFIT/.test(v)?'SELL':/BUY|AVERAGE/.test(v)?'BUY':/STOP|PARTIAL/.test(v)?'HOLDX':v==='HOLD'?'HOLDX':v;
const act=a=>`<span class="act ${vcls(a)}">${esc(a)}</span>`;
const conf=c=>`<span style="white-space:nowrap"><span class="conf"><i style="width:${c}%"></i></span>${c}%</span>`;
const sent=s=>s>0.15?'<span class="sent pos">positive</span>':s<-0.15?'<span class="sent neg">negative</span>':'<span class="sent neu">neutral</span>';
const ago=ts=>{if(!ts)return '–';const m=Math.round((Date.now()/1000-ts)/60);return m<1?'just now':m<60?m+' min ago':Math.round(m/60)+' h ago'};
const link=n=>`<a href="${esc(n.url)}" target="_blank" rel="noopener">${esc(n.title)}</a>`;
function list(items,f,empty){return items&&items.length?'<ul>'+items.map(f).join('')+'</ul>':`<div class="empty-s">${empty}</div>`}
const cut=(t,n)=>{t=String(t??'');return t.length>n?t.slice(0,n-1)+'…':t};
function flowSvg(f){if(!f||!f.inputs)return '';const n=f.inputs.length,RH=46,Hh=Math.max(n*RH+12,96),cy=Hh/2,col=e=>e>0.004?'var(--ok)':e<-0.004?'var(--bad)':'var(--idle)';
 const ac=f.action==='BUY'?['var(--buybg)','var(--buy)']:f.action==='SELL'?['var(--sellbg)','var(--sell)']:['var(--waitbg)','var(--wait)'];
 let g=`<svg viewBox="0 0 780 ${Hh}" width="100%" style="max-width:780px;display:block" font-family="inherit"><defs>${['g','r','n'].map((k,i)=>`<marker id="ar${k}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0,0L10,5L0,10z" fill="${['var(--ok)','var(--bad)','var(--idle)'][i]}"/></marker>`).join('')}</defs>`;
 f.inputs.forEach((x,i)=>{const y=6+i*RH,c=col(x.effect),m=x.effect>0.004?'g':x.effect<-0.004?'r':'n';
  g+=`<path d="M338,${y+20} C380,${y+20} 380,${cy} 418,${cy}" stroke="${c}" stroke-width="${(1+Math.min(4,Math.abs(x.effect)*25)).toFixed(1)}" fill="none" marker-end="url(#ar${m})" opacity=".85"/>`;
  g+=`<g>${x.url?`<a href="${esc(x.url)}" target="_blank">`:''}<rect x="4" y="${y}" width="334" height="40" rx="7" fill="var(--card)" stroke="${c}"/><text x="12" y="${y+16}" font-size="12" font-weight="600" fill="var(--ink)">${esc(cut(x.label,40))}</text><text x="330" y="${y+16}" font-size="11" text-anchor="end" fill="${c}" font-weight="700">${x.effect>0?'+':''}${Number(x.effect).toFixed(2)}</text><text x="12" y="${y+32}" font-size="11" fill="var(--mute)">${esc(cut(x.sub,54))}</text>${x.url?'</a>':''}</g>`});
 g+=`<rect x="420" y="${cy-28}" width="180" height="56" rx="9" fill="var(--soft)" stroke="var(--accent)" stroke-width="1.5"/><text x="510" y="${cy-5}" font-size="13" font-weight="700" text-anchor="middle" fill="var(--ink)">${esc(cut(f.center,24))}</text><text x="510" y="${cy+14}" font-size="11" text-anchor="middle" fill="var(--mute)">total score ${f.score>0?'+':''}${Number(f.score).toFixed(2)}</text>`;
 g+=`<path d="M600,${cy} L662,${cy}" stroke="${ac[1]}" stroke-width="2.5" marker-end="url(#ar${f.action==='BUY'?'g':f.action==='SELL'?'r':'n'})"/><rect x="664" y="${cy-22}" width="110" height="44" rx="9" fill="${ac[0]}" stroke="${ac[1]}"/><text x="719" y="${cy+5}" font-size="14" font-weight="800" text-anchor="middle" fill="${ac[1]}">${esc(f.action)}</text></svg>`;
 return g}
function linksBox(l){if(!l)return '';const it=l.items||[],ev=l.events||[];
 return `<div class="box"><h4>7. Related companies</h4>${(l.summary||[]).filter(x=>!/^(Court|Regulator|Fraud|Insolvency|Dispute|Plant|Management|Order|Deal|Strong|Weak|Upgrade|Downgrade)/.test(x)).map(x=>`<div class="sub" style="margin-bottom:3px">${esc(x)}</div>`).join('')}${it.length?'<ul>'+it.map(i=>`<li><b>${esc(i.name)}</b> <span class="sub">· ${esc(i.relation)} · ${esc(i.note)}</span><div class="sub">${i.news_score==null?'no recent news':'their news '+(i.news_score>0?'+':'')+i.news_score+' → effect here '+(i.effect>0?'+':'')+i.effect}${i.headline?': '+link(i.headline):''}</div></li>`).join('')+'</ul>':'<div class="empty-s">No known suppliers, customers or parent companies on file yet. With Claude on, they are added automatically.</div>'}</div>
 <div class="box ${ev.some(e=>e.severity<0)?'fake':''}"><h4>8. Court cases, regulators, disputes, orders (30 days)</h4>${ev.length?'<ul>'+ev.map(e=>`<li><b>${esc(e.label)}</b> <span class="sub">· ${esc(e.about)} · ${esc(e.date)}</span><div class="sub">${link(e)} <span class="${e.severity>0?'up':'down'}">${e.severity>0?'good':'bad'} for the company</span></div></li>`).join('')+'</ul>':'<div class="empty-s">No court cases, regulator action, disputes or big orders found in trusted news.</div>'}</div>`}
const EK=[];let LE=null;
const sinr=v=>v==null?'–':(v>=0?'+':'−')+'₹'+num(Math.abs(v),0);
function estCell(r){const e=r.est;if(!e)return '<span class="sub">–</span>';if(r._ei==null){r._ei=EK.length;EK.push(r._ek)}
 const L=LE&&LE.rows[r._ek];const ex=L?L.expected:e.expected,wp=L?L.win_prob:e.win_prob;
 return `<div class="est" data-ei="${r._ei}"><div class="tag">estimate · ${esc(e.per)}</div><div class="ev ${ex>=0?'up':'down'}">${sinr(ex)}</div>
 <div class="sub">win ${wp}% · <span class="up">+₹${num(e.profit_at_target,0)}</span> / <span class="down">−₹${num(e.loss_at_stop,0)}</span></div><div class="sub">today ±₹${num(e.range_today,0)}</div>${L&&L.live_notes&&L.live_notes.length?`<div class="lv">live: ${esc(L.live_notes.join(' · '))}</div>`:''}</div>`}
function estBox(r){const e=r.est;if(!e)return '';const L=LE&&LE.rows[r._ek];
 return `<div class="box" style="grid-column:1/-1"><h4>9. Estimated profit per lot (approximate, changes with the market)</h4>
 <p style="margin:0 0 6px">For <b>${esc(e.per)}</b>: about <b class="up">+₹${num(e.profit_at_target,0)}</b> if the target is hit, about <b class="down">−₹${num(e.loss_at_stop,0)}</b> if the stop is hit, charges ≈ ₹${num(e.charges,0)}.
 Win chance <b>${L?L.win_prob:e.win_prob}%</b>, so the expected result is <b class="${(L?L.expected:e.expected)>=0?'up':'down'}">${sinr(L?L.expected:e.expected)}</b>. A normal day moves this about ±₹${num(e.range_today,0)} per lot.</p>
 <table class="drv"><thead><tr><th>What changes the win chance</th><th class="n">Points</th><th>Detail</th></tr></thead><tbody>${e.drivers.map(d=>`<tr><td>${esc(d.label)}</td><td class="p ${d.points>0?'up':d.points<0?'down':''}">${d.points>0?'+':''}${d.points}</td><td class="sub">${esc(d.note)}</td></tr>`).join('')}
 ${L&&L.live_notes&&L.live_notes.length?`<tr><td>Live since the scan</td><td class="p"></td><td class="sub">${esc(L.live_notes.join(' · '))}</td></tr>`:''}</tbody></table>
 <div class="sub" style="margin-top:6px">This is an estimate from VIX, Nifty trend, market breadth, volume, open interest, buy vs sell quantity and news, not a promise. It refreshes every 30 seconds with live VIX, Nifty and news. When Claude SL or Claude exit is on, Claude sees this same estimate and says in its reason how it used it.</div></div>`}
function why(r){const w=r.why||{};let h='<div class="why">';
 h+=`<div class="box verdict"><h4>6. Verdict</h4><p>${esc(w.verdict)}</p>${(w.position||[]).map(p=>`<div class="sub" style="margin-top:4px">${esc(p)}</div>`).join('')}${w.fundamentals?`<div class="sub" style="margin-top:4px">Company financials: ${esc(w.fundamentals)}</div>`:''}<div class="sub" style="margin-top:4px">Scores: chart ${r.tech}, news ${r.news}, social ${r.social} → overall ${r.score} (BUY ≥ +0.20, SELL ≤ −0.20)</div></div>`;
 if(w.flow)h+=`<div class="box" style="grid-column:1/-1"><h4>How it connects (green pushes towards buy, red towards sell; thicker = stronger)</h4>${flowSvg(w.flow)}</div>`;
 if(r.ai)h+=`<div class="box ai"><h4>Claude's view</h4><p style="margin:0"><b>${esc(r.ai.action)}</b> · ${r.ai.agree?'agrees with the signal':'disagrees with the signal'} · ${r.ai.confidence}% confident</p><div style="margin-top:4px">${esc(r.ai.summary)}</div><div class="sub" style="margin-top:4px">Risk: ${esc(r.ai.risk)}</div></div>`;
 h+=`<div class="box"><h4>1. Chart reasons</h4>${list(w.chart,x=>`<li>${esc(x)}</li>`,'No chart data')}</div>`;
 h+=`<div class="box"><h4>2. News (trusted sources)</h4>${(w.news_summary||[]).map(x=>`<div class="sub">${esc(x)}</div>`).join('')}${list(w.news,n=>`<li>${link(n)} <span class="sub">${esc(n.source)} · ${n.age_h}h ago</span> ${sent(n.sentiment)}</li>`,'')}</div>`;
 h+=`<div class="box fake"><h4>3. Fake or manipulative news found</h4>${(w.fake_summary||[]).map(x=>`<div class="flag" style="font-size:12px;margin-bottom:4px">${esc(x)}</div>`).join('')}${list(w.fake,n=>`<li>${link(n)} <span class="sub">${esc(n.source)}</span><div class="sub flag">${esc((n.flags||[]).join(' · '))}</div><div class="sub">${esc(n.treatment)}</div></li>`,(w.fake_summary||[]).length?'':'Nothing suspicious found for this name.')}</div>`;
 h+=`<div class="box"><h4>4. Discussions (Reddit)</h4>${list(w.social,n=>`<li>${link(n)} <span class="sub">${esc(n.source)} · ${n.engagement} votes+comments</span> ${sent(n.sentiment)}</li>`,'No recent discussions found. Social counts for only 15%.')}</div>`;
 h+=`<div class="box"><h4>5. World events affecting markets</h4>${list(w.world,n=>`<li>${link(n)} <span class="sub">${esc(n.source)}</span> ${sent(n.sentiment)}</li>`,'No major world news picked up.')}</div>`;
 h+=linksBox(w.links);
 h+=estBox(r);
 return h+'</div>'}
function table(id,rows,cols,empty){if(!rows||!rows.length)return `<div class="empty">${empty}</div>`;
 let h='<table><thead><tr>'+cols.map(c=>`<th class="${c.n?'n':''}">${c.h}</th>`).join('')+'</tr></thead><tbody>';
 rows.forEach(r=>{const k=id+':'+r.key+':'+(r.what||'');const o=openRows.has(k);
  h+=`<tr class="row" data-k="${esc(k)}">`+cols.map(c=>`<td class="${c.n?'n':''}">${c.f(r)}</td>`).join('')+`</tr><tr class="det ${o?'open':''}"><td colspan="${cols.length}">${why(r)}</td></tr>`});
 return h+'</tbody></table>'}
const C={act:{h:'Action',f:r=>act(r.action)},
 what:{h:'What to do · why',f:r=>`<div class="what">${esc(r.what)}</div><div class="plain">${esc(r.plain)}</div><div class="vline">${esc((r.why&&r.why.verdict)||'')} <b>Show all reasons ▾</b></div>`},
 entry:{h:'Entry',n:1,f:r=>num(r.entry)},stop:{h:'Stop-loss',n:1,f:r=>num(r.stop)},target:{h:'Target',n:1,f:r=>num(r.target)},
 conf:{h:'Confidence',f:r=>conf(r.confidence)},tf:{h:striph,f:r=>strip(r.timeframes)}};
C.trade={h:'Trade',f:r=>tradeBtns(r)};
const lotCol={h:'Lot',n:1,f:r=>`${r.lot}${r.units&&r.units!==r.lot?`<div class="sub" style="font-size:10px">= ${num(r.units,0)} ${esc(unitName(r))}</div>`:''}`};
function unitName(r){const k=String(r.underlying||r.key||'').toUpperCase();return /^GOLD/.test(k)?'× (price per 10 g)':/^SILVER|^COPPER|^ZINC|^LEAD|^ALUMIN/.test(k)?'kg':/^CRUDE/.test(k)?'barrels':/^NATURALGAS|^NATGAS/.test(k)?'mmBtu':'units'}
function moneyCell(r){const ex=r.order||{},u=r.units||r.lot||1,v=lqv(ex.exchange,ex.token);const cv=v?Math.round(v*u):r.contract_value;
 return `<b>${inr(r.margin_approx)}</b><div class="sub" style="font-size:10px">margin ≈</div><div class="sub">value ${inr(cv)}</div>`}
C.est={h:'Est. profit / lot',n:1,f:r=>estCell(r)};
C.ltp={h:'Live',n:1,f:r=>{const o=r.order||{};const opt=/option/.test(o.kind||'')||o.kind==='future';
 return (o.token?lq(o.exchange,o.token,r.premium||r.price):lq(r.u_ex,r.u_token,r.price))+(opt&&r.u_token?`<span class="lqs">${esc(r.underlying||r.key)} ${lq(r.u_ex,r.u_token,r.price)}</span>`:'')}};
const TABS=[["overview","Overview"],["ask","Ask AI"],["analysis","Analysis"],["positions","Positions"],["daily","Daily P&L"],["journal","Journal"],["logs","Logs"],["chart","Pattern chart"],["holdings","My holdings"],["stocks","Stocks"],["commodities","Commodities"],["futures","Futures"],["indexopt","Index options"],["comopt","Commodity options"],["options","Stock options"],["news","News"],["all","All data"]];
function drawStatus(){const el=document.getElementById('status');
 if(!LIVE){el.innerHTML=`<span><span class="dot static"></span>Snapshot · ${esc(D&&D.generated)}</span><span>Start <code>python scripts/serve.py</code> for the live dashboard</span>`;return}
 if(!ST){el.innerHTML='<span><span class="dot starting"></span>Connecting…</span>';return}
 const nx=ST.next_update_ts?Math.max(0,Math.round((ST.next_update_ts-Date.now()/1000)/60)):null;
 const lbl={live:'Live',updating:'Updating now…'+(ST.progress?' ('+ST.progress+')':''),error:'Last update failed',starting:'Starting…'}[ST.state]||ST.state;
 el.innerHTML=`<span><span class="dot ${ST.state}"></span>${lbl}</span><span>Updated ${ago(ST.last_update_ts)}</span>${ST.state!=='updating'&&nx!=null?`<span>Next update in ${nx} min</span>`:''}<span>${esc(ST.market&&ST.market.label)}</span>${D?`<span>${esc(D.data_note)}</span>`:''}<span id="lqst"></span><button class="btn" id="rf" title="Re-run the full analysis (charts, news, signals). Prices update by themselves every 2 seconds.">Refresh analysis</button>${ST.last_error?`<span class="flag">${esc(ST.last_error)}</span>`:''}`;
 document.getElementById('rf').onclick=async()=>{await fetch('/api/refresh',{method:'POST'});ST.state='updating';drawStatus()};applyLive()}
function draw(){if(!D)return;try{_draw()}catch(e){console.error('draw',e);const m=document.getElementById('main');
 if(m&&!document.getElementById('pos'))m.innerHTML=`<div class="warnbox">Part of the page could not be drawn (${esc(e.message)}). Positions, Daily P&L, Journal and Logs still work; the signal tabs come back after the next scan.</div><section id="positions"><div id="pos"></div></section><section id="daily"><div id="dpl"></div></section><section id="journal"><div id="jrn"></div></section><section id="logs"><div id="lgs"></div></section><section id="chart"><div id="pch"></div></section>`;
 try{drawTrades()}catch(e2){console.error(e2)}try{showTab(document.getElementById(tab)?tab:'positions')}catch(e3){}}}
function _draw(){for(const k in ROWS)delete ROWS[k];const R=D.recommendations,H=R.holdings||[];EK.length=0;
 ['stocks','commodities','futures','options_buy','options_sell','index_options_buy','index_options_sell','commodity_options_buy','commodity_options_sell'].forEach(c=>(R[c]||[]).forEach(r=>{r._ek=c+':'+r.key+':'+r.what;r._ei=null}));
 document.getElementById('nav').innerHTML=TABS.map(([k,l])=>`<button data-t="${k}" class="${k===tab?'on':''}">${l}${k==='holdings'&&H.length?' ('+H.length+')':''}</button>`).join('');
 const nifty=R.all.find(r=>r.key==='NIFTY');
 const best=k=>[...R.stocks].filter(r=>r.action===k).sort((a,b)=>k==='BUY'?b.score-a.score:a.score-b.score)[0];
 const b=best('BUY'),s=best('SELL');const world=(D.market_news&&D.market_news.world)||[];let M='';
 M+=`<section id="overview">`+(D.warnings&&D.warnings.length?`<div class="warnbox">${D.warnings.map(esc).join('<br>')}</div>`:'')+`<div class="tiles">
 <div class="tile"><div class="k">Market mood (Nifty 50)</div><div class="v">${nifty?act(nifty.action)+' '+lq(nifty.u_ex||'NSE',nifty.u_token||'99926000',nifty.price):'–'}</div><div class="d">${nifty?'score '+nifty.score+' · world/market news '+(D.market_news?D.market_news.score:'–'):''}</div></div>
 <div class="tile"><div class="k">Best stock to BUY</div><div class="v">${b?esc(b.key):'None now'}</div><div class="d">${b?'entry '+num(b.entry)+' · stop '+num(b.stop)+' · target '+num(b.target):''}</div></div>
 <div class="tile"><div class="k">Best stock to SELL (short)</div><div class="v">${s?esc(s.key):'None now'}</div><div class="d">${s?'entry '+num(s.entry)+' · stop '+num(s.stop)+' · target '+num(s.target):''}</div></div>
 <div class="tile"><div class="k">My holdings</div><div class="v">${H.length} stocks</div><div class="d">${H.filter(h=>/SELL|BOOK/.test(h.verdict)).length} to sell · ${H.filter(h=>/BUY|AVERAGE/.test(h.verdict)).length} to add · ${H.filter(h=>/HOLD/.test(h.verdict)).length} hold</div></div>
 <div class="tile"><div class="k">News checked</div><div class="v">${D.news.trusted.length} trusted</div><div class="d">${D.news.flagged.length} flagged as unreliable and ignored</div></div></div>
 <div class="cols"><div><h2>Top signals in each category</h2><p class="note">Click a row for all the reasons.</p>`+
 table('ov',[...R.stocks.slice(0,3),...R.commodities.slice(0,2),...R.futures.slice(0,2),...R.options_buy.slice(0,2),...(R.index_options_buy||[]).slice(0,2)],[C.act,C.what,C.ltp,C.entry,C.stop,C.target,C.est,C.conf,C.trade],'No strong signals right now. Waiting is also a position.')+
 `</div><div>${D.ai&&D.ai.market_view?`<h2>Claude's market view</h2><div class="item">${esc(D.ai.market_view)}</div>`:''}<h2>World events now</h2><p class="note">These move the whole market.</p>${world.length?world.map(n=>`<div class="item">${link(n)}<div class="meta">${esc(n.source)} · ${n.age_h}h ago · ${sent(n.sentiment)}</div></div>`).join(''):'<div class="empty">No major world news picked up.</div>'}</div></div></section>`;
 M+=`<section id="analysis"><div id="ana"><div class="empty">Loading sector analysis…</div></div></section>`;
 M+=`<section id="daily"><div id="dpl"></div></section><section id="positions"><div id="pos"></div></section><section id="journal"><div id="jrn"></div></section><section id="logs"><div id="lgs"></div></section><section id="chart"><div id="pch"></div></section>`;
 M+=`<section id="holdings"><h2>My holdings: hold, sell, buy more or average down</h2><p class="note">From your Angel One account. Updated every cycle. Click a row for the full reasons.</p>`+
 table('h',H,[{h:'Verdict',f:r=>act(r.verdict)},{h:'Stock · why',f:r=>`<div class="what">${esc(r.key)}</div><div class="plain">${esc(r.plain)}</div><div class="vline"><b>Show all reasons ▾</b></div>`},{h:'Qty',n:1,f:r=>r.qty},{h:'Avg',n:1,f:r=>num(r.avg)},{h:'Now',n:1,f:r=>lq(r.order.exchange,r.order.token,r.ltp)},{h:'P&L',n:1,f:r=>inr(r.pnl)+'<br>'+pct(r.pnl_pct)},{h:'Stop-loss',n:1,f:r=>num(r.stop)},
 {h:'Revenue (latest FY)',n:1,f:r=>{const f=r.fund;if(!f||!f.years||!f.years.length)return '–';const y=f.years[0];return (y.revenue?'₹'+num(y.revenue/1e7,0)+' Cr':'–')+'<br>'+pct(f.revenue_growth_pct)}},
 {h:'Profit YoY',n:1,f:r=>pct(r.fund&&r.fund.profit_growth_pct)},C.trade,C.tf],'No holdings found in your Angel One account.')+`</section>`;
 M+=`<section id="stocks"><div class="botbar" data-bot="stocks"></div><h2>Stocks: buy or sell (intraday, cash)</h2><p class="note">Qty shown for ₹${num(D.capital_per_trade,0)} per trade (change in config/settings.yaml).</p>`+
 table('s',R.stocks,[C.act,C.what,C.ltp,C.entry,C.stop,C.target,{h:'Qty',n:1,f:r=>r.qty},{h:'Capital',n:1,f:r=>inr(r.capital)},C.est,C.conf,C.trade,C.tf],'No stock signals right now.')+`</section>`;
 M+=`<section id="commodities"><div class="botbar" data-bot="commodities"></div><h2>Commodities: buy or sell (MCX futures)</h2><p class="note">"Money for 1 lot" = the margin Angel blocks to trade one lot (≈, MCX changes it daily; the order ticket shows Angel's exact figure). Contract value = live price × contract size: what one lot is really worth, and what your profit or loss is counted on.</p>`+
 table('c',R.commodities,[C.act,C.what,C.ltp,C.entry,C.stop,C.target,lotCol,{h:'Money for 1 lot',n:1,f:r=>moneyCell(r)},C.est,C.conf,C.trade,C.tf],'No commodity signals right now.')+`</section>`;
 M+=`<section id="futures"><div class="botbar" data-bot="futures"></div><h2>Futures: buy or sell</h2><p class="note">Margin is a rough estimate. Check the exact figure in the app.</p>`+
 table('f',R.futures,[C.act,C.what,C.ltp,C.entry,C.stop,C.target,{h:'Lot',n:1,f:r=>r.lot},{h:'Margin ≈',n:1,f:r=>inr(r.margin_approx)},C.est,C.conf,C.trade],'No futures signals right now.')+`</section>`;
 const IS=R.index_status||[],XB=R.index_options_buy||[],XS=R.index_options_sell||[];
 const expTag=r=>r.expiry_day?'<span class="flag" style="font-weight:800">EXPIRY TODAY</span>':`<span class="sub">${r.days_to_expiry}d · ${esc(r.expiry_kind||'')}</span>`;
 M+=`<section id="indexopt"><div class="botbar" data-bot="indexopt"></div><h2>Index options: NSE and BSE</h2><p class="note">Every index Angel One offers options on. Weekly expiries now exist only for Nifty (Tuesday) and Sensex (Thursday); the others are monthly (last Tuesday on NSE, last Thursday on BSE). On an expiry day the same-day contract is shown along with the next one.</p>
 <div class="tiles">${IS.map(x=>`<div class="tile"><div class="k">${esc(x.name)} · ${x.exchange==='BFO'?'BSE':'NSE'}</div><div class="v">${act(x.action)} ${lq(x.u_ex,x.u_token,x.price)}</div><div class="d">${x.fno?'':'<span class="flag">no options found in the instrument list</span> '}${x.expiry_today?'<b class="flag">Expiry today</b> · ':''}${x.weekly?'weekly ('+x.weekly+')':'monthly'} · next: ${esc((x.expiries||[]).slice(0,2).join(', ')||'–')}</div></div>`).join('')}</div>
 ${(R.skipped_illiquid||[]).length?`<div class="warnbox">Not shown because they hardly trade (price would not move and exits are costly): ${R.skipped_illiquid.slice(0,12).map(x=>esc(x.symbol)+' ('+esc(x.why)+')').join(', ')}</div>`:''}
 <h2>Index option buying</h2><p class="note">You pay the premium; that is the most you can lose. Entry, stop and target are premium prices. Expiry-day contracts get a tighter stop because time decay is fastest on the last day.</p>`+
 table('xb',XB,[{h:'Action',f:r=>act('BUY')},C.what,C.ltp,{h:'Expiry',f:r=>esc(r.expiry)+'<br>'+expTag(r)},C.entry,C.stop,C.target,{h:'Lot',n:1,f:r=>r.lot},{h:'Cost / lot',n:1,f:r=>inr(r.capital)},C.est,C.conf,C.trade],'No index option-buying signals right now: the indices are on WAIT. Waiting is also a position.')+
 `<h2>Index option selling (needs big margin)</h2><p class="note">You receive the premium. Profit is limited, loss can be large. Exit if the premium doubles.</p>`+
 table('xs',XS,[{h:'Action',f:r=>act('SELL')},C.what,C.ltp,{h:'Expiry',f:r=>esc(r.expiry)+'<br>'+expTag(r)},{h:'Premium',n:1,f:r=>num(r.entry)},{h:'Exit if premium hits',n:1,f:r=>num(r.stop)},{h:'Max profit / lot',n:1,f:r=>inr(r.max_profit)},{h:'Margin ≈',n:1,f:r=>inr(r.margin_approx)},C.est,C.conf,C.trade],'No index option-selling signals right now.')+`</section>`;
 const CB=R.commodity_options_buy||[],CS=R.commodity_options_sell||[];
 M+=`<section id="comopt"><div class="botbar" data-bot="comopt"></div><h2>Commodity options: MCX</h2><p class="note">Options on MCX futures (crude oil, natural gas, gold, silver, copper and more) for every commodity with a BUY or SELL signal. They expire a few days before the future. Cost / lot is premium × contract size (e.g. crude oil 100 barrels). MCX trades till 11:30 PM.</p>
 <h2>Commodity option buying</h2><p class="note">You pay the premium; that is the most you can lose.</p>`+
 table('cb',CB,[{h:'Action',f:r=>act('BUY')},C.what,C.ltp,{h:'Expiry',f:r=>esc(r.expiry)+'<br>'+expTag(r)},C.entry,C.stop,C.target,lotCol,{h:'Cost / lot',n:1,f:r=>inr(r.capital)},C.est,C.conf,C.trade],'No commodity option-buying signals right now: commodities are on WAIT, or their options hardly trade.')+
 `<h2>Commodity option selling (needs big margin)</h2><p class="note">You receive the premium. Profit is limited, loss can be large. Exit if the premium doubles.</p>`+
 table('cs',CS,[{h:'Action',f:r=>act('SELL')},C.what,C.ltp,{h:'Expiry',f:r=>esc(r.expiry)+'<br>'+expTag(r)},{h:'Premium',n:1,f:r=>num(r.entry)},{h:'Exit if premium hits',n:1,f:r=>num(r.stop)},lotCol,{h:'Max profit / lot',n:1,f:r=>inr(r.max_profit)},{h:'Margin ≈',n:1,f:r=>inr(r.margin_approx)},C.est,C.conf,C.trade],'No commodity option-selling signals right now.')+`</section>`;
 M+=`<section id="options"><div class="botbar" data-bot="options"></div><h2>Stock option buying (small capital)</h2><p class="note">You pay a premium. The most you can lose is what you pay. Entry, stop and target are option premium prices.</p>`+
 table('ob',R.options_buy,[{h:'Action',f:r=>act('BUY')},C.what,C.ltp,{h:'Expiry',f:r=>esc(r.expiry)},C.entry,C.stop,C.target,{h:'Lot',n:1,f:r=>r.lot},{h:'Cost / lot',n:1,f:r=>inr(r.capital)},C.est,C.conf,C.trade],'No option-buying signals right now.')+
 `<h2>Stock option selling (needs big margin)</h2><p class="note">You receive a premium. Profit is limited, loss can be large. Exit if the premium doubles.</p>`+
 table('os',R.options_sell,[{h:'Action',f:r=>act('SELL')},C.what,C.ltp,{h:'Expiry',f:r=>esc(r.expiry)},{h:'Premium',n:1,f:r=>num(r.entry)},{h:'Exit if premium hits',n:1,f:r=>num(r.stop)},{h:'Max profit / lot',n:1,f:r=>inr(r.max_profit)},{h:'Margin ≈',n:1,f:r=>inr(r.margin_approx)},C.est,C.conf,C.trade],'No option-selling signals right now.')+`</section>`;
 const ni=a=>`<div class="item">${link(a)}<div class="meta">${esc(a.source)} · trust ${Math.round(a.trust*100)}% · ${sent(a.sentiment)} ${a.symbols.length?'· '+a.symbols.map(esc).join(', '):''}</div>${a.flags.length?`<div class="meta flag">${a.flags.map(esc).join(' · ')}</div>`:''}</div>`;
 M+=`<section id="news"><p class="note">News is the main input. Items below the trust bar are not used. ${D.news.errors.length?'Sources that failed this round: '+D.news.errors.map(esc).join(', '):''}</p><div class="news"><div><h2>Trusted news used (${D.news.trusted.length})</h2>${D.news.trusted.slice(0,80).map(ni).join('')||'<div class="empty">None</div>'}</div><div><h2>Flagged as fake / unreliable (${D.news.flagged.length})</h2>${D.news.flagged.slice(0,80).map(ni).join('')||'<div class="empty">None</div>'}</div></div></section>`;
 const q0=document.getElementById('q'),c0=document.getElementById('cat'),a0=document.getElementById('ac');const qv=q0?q0.value:'',cv=c0?c0.value:'',av=a0?a0.value:'';
 M+=`<section id="all"><div class="tools"><input id="q" placeholder="Search symbol" value="${esc(qv)}"><select id="cat"><option value="">All categories</option><option>stock</option><option>index</option><option>commodity</option></select><select id="ac"><option value="">All actions</option><option>BUY</option><option>SELL</option><option>WAIT</option></select></div><div id="alltbl"></div></section>`;
 document.getElementById('main').innerHTML=M;
 document.getElementById('cat').value=cv;document.getElementById('ac').value=av;
 function drawAll(){const q=document.getElementById('q').value.toUpperCase(),c=document.getElementById('cat').value,a=document.getElementById('ac').value;
  const rows=R.all.filter(r=>(!q||r.key.includes(q))&&(!c||r.category===c)&&(!a||r.action===a)).sort((x,y)=>y.score-x.score);
  document.getElementById('alltbl').innerHTML=table('a',rows,[{h:'Name',f:r=>`<b>${esc(r.name)}</b><div class="sub">${r.category}</div>`},{h:'Price',n:1,f:r=>lq(r.u_ex,r.u_token,r.price)},C.act,{h:'Score',n:1,f:r=>r.score},{h:'Chart',n:1,f:r=>r.tech},{h:'News',n:1,f:r=>r.news+` <span class="sub">(${r.news_count})</span>`},{h:'Social',n:1,f:r=>r.social+` <span class="sub">(${r.social_count})</span>`},C.trade,C.tf],'Nothing matches.')}
 ['q','cat','ac'].forEach(id=>document.getElementById(id).addEventListener('input',drawAll));drawAll();
 drawTrades();drawAnalysis();showTab(tab);applyLive();drawBots()}
function showTab(t){if(t==='logs'&&typeof loadLogs==='function')setTimeout(loadLogs,0);if(t==='chart')setTimeout(chartStart,0);tab=t;history.replaceState(null,'','#'+t);document.querySelectorAll('nav button').forEach(x=>x.classList.toggle('on',x.dataset.t===t));document.querySelectorAll('section').forEach(s=>s.classList.toggle('on',s.id===t))}
document.addEventListener('click',e=>{const nb=e.target.closest('nav button');if(nb){showTab(nb.dataset.t);return}
 if(e.target.closest('a,button,input,select,label,.rc'))return;const tr=e.target.closest('tr.row');if(!tr)return;const k=tr.dataset.k;const det=tr.nextElementSibling;det.classList.toggle('open');det.classList.contains('open')?openRows.add(k):openRows.delete(k)});
const TOKEN="__TOKEN__";let ASKH=[];
function askDraw(){const el=document.getElementById('asklog');if(!el)return;el.innerHTML=ASKH.length?ASKH.map(m=>`<div class="bot" style="${m.role==='user'?'':'border-color:var(--accent)'}"><b>${m.role==='user'?'You':'AI'+(m.model?' ('+esc(m.model)+(m.seconds?', '+m.seconds+' s':'')+')':'')}</b><div style="white-space:pre-wrap;margin-top:4px">${esc(m.content)}</div></div>`).join(''):'<div class="empty">Ask anything about the market, your trades, an option premium or the news.</div>'}
async function askSend(){const q=document.getElementById('askq'),b=document.getElementById('askgo');const t=(q.value||'').trim();if(!t)return;
 if(!LIVE){alert('Ask AI needs the live dashboard (scripts/serve.py).');return}
 const hist=ASKH.filter(m=>!m.err).map(m=>({role:m.role,content:m.content}));ASKH.push({role:'user',content:t});ASKH.push({role:'assistant',content:'Thinking… (the local model reads your data first)'});askDraw();q.value='';b.disabled=true;
 try{const j=await api('/api/ask',{question:t,history:hist});ASKH[ASKH.length-1]=j.error?{role:'assistant',content:'⚠ '+j.error,err:1}:{role:'assistant',content:j.answer||'(empty answer)',model:j.model,seconds:j.seconds}}
 catch(e){ASKH[ASKH.length-1]={role:'assistant',content:'⚠ '+e.message,err:1}}b.disabled=false;askDraw()}
document.addEventListener('DOMContentLoaded',askDraw);let TR=null;const ROWS={};let rowSeq=0;
async function api(path,body){const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-Token':TOKEN},body:JSON.stringify(body||{})});const j=await r.json().catch(()=>({error:'bad response'}));if(r.status===403&&/bad token/.test(j.error||'')){location.reload();throw new Error('Dashboard was restarted: reloading the page')}if(!r.ok)throw new Error(j.error||('HTTP '+r.status));return j}
function tradeBtns(r){if(!LIVE||!r.order)return '<span class="sub">–</span>';const id='r'+(++rowSeq);ROWS[id]=r;const live=TR&&TR.account.allow_live;
 const dis=live?'':'disabled title="Real trading is off. Turn on the Real trading switch at the top"';
 return `<div class="tb"><button class="rb" ${dis} onclick="ticket('${id}','real','BUY')">Buy</button><button class="rs" ${dis} onclick="ticket('${id}','real','SELL')">Sell</button><button class="pb" onclick="ticket('${id}','paper','BUY')">Paper Buy</button><button class="ps" onclick="ticket('${id}','paper','SELL')">Paper Sell</button></div>${rowCtl(r,id)}`}
function claudeFor(o,side){return ((TR&&TR.open)||[]).find(t=>t.claude_full&&String(t.token)===String(o.token)&&t.side===side)}
async function claudeClick(el,id,side){const r=ROWS[id];const cur=claudeFor(r.order,side);const C=(TR&&TR.account.claude)||{mode:'paper',capital:100000};
 if(!el.checked){if(!cur)return;if(cur.state==='ARMED'){cancelArm(cur.id);return}
  if(!confirm(`Exit the Claude ${side.toLowerCase()} on ${cur.symbol} now?`)){el.checked=true;return}try{await api('/api/trade/exit',{id:cur.id,reason:'you unticked Claude '+side.toLowerCase()});await pollTrades();draw()}catch(e){alert(e.message)}return}
 if(C.mode==='real'&&!confirm(`REAL money: Claude will ${side.toLowerCase()} ${r.order.symbol} by itself when it finds the right price, set its own stop-loss and target, and exit by itself. Capital: your Claude money ₹${num(C.capital,0)} split over the rows you tick. OK?`)){el.checked=false;return}
 try{await api('/api/order',{side,key:r.key,order:r.order,entry_mode:'claude',claude_full:true,product:r.order.kind==='holding'?'DELIVERY':'INTRADAY',
  signal:{action:r.verdict||r.action,score:r.score,confidence:r.confidence,est:r.est||null}});await pollTrades();draw()}catch(e){el.checked=false;alert(e.message)}}
async function paperReset(){const P=TR.account.paper_account||{};const c=prompt(`Paper money now: ₹${num(P.balance,0)} (started ₹${num(P.start,0)}, profit/loss after charges ₹${num(P.pnl,0)}).\n\nIt carries over every day like a real account. To START AGAIN, enter the new paper money (₹). Cancel keeps it as it is.`,'');
 if(!c)return;try{await api('/api/switches',{paper_reset:+c});pollTrades()}catch(e){alert(e.message)}}
async function claudeMoney(){const C=TR.account.claude;const c=prompt(`Claude money now ₹${num(C.capital,0)} (set ₹${num(C.start,0)}, Claude's profit/loss after charges ₹${num(C.pnl||0,0)}). Its results carry over day to day.\n\nMoney Claude may use for Claude buy / Claude sell (₹), split over the rows you tick. Keep the number to continue, or type a new amount to start again:`,Math.round(C.capital));if(c===null)return;
 const m=TR.account.allow_live&&confirm('Use REAL money for Claude buy / sell?\nOK = REAL orders, Cancel = paper');
 try{await api('/api/switches',{claude:{capital:+c,mode:m?'real':'paper'}});pollTrades()}catch(e){alert(e.message)}}
let LQ={},LQTS=null,LQERR=null,LQSTREAM=null;const LQSEEN={};
function lqv(ex,tok){const q=LQ[ex+":"+tok];return q?q.ltp:null}
function lq(ex,tok,fb,opt){const k=ex+':'+tok,q=LQ[k];const v=q?q.ltp:fb;
 return `<span class="lq ${q&&q.pct!=null?(q.pct>=0?'u':'d'):''}" data-q="${esc(k)}"><span class="ar">${q&&q.pct!=null?(q.pct>=0?'▲':'▼'):''}</span><b>${num(v)}</b><small>${q&&q.pct!=null?(q.pct>=0?'+':'')+q.pct.toFixed(2)+'%':''}</small></span>`}
function applyLive(){document.querySelectorAll('[data-q]').forEach(el=>{const k=el.dataset.q,q=LQ[k];if(!q||q.ltp==null)return;const prev=LQSEEN[k+'|'+(el.dataset.i||(el.dataset.i=Math.random().toString(36).slice(2)))];
  const u=q.pct==null?'':q.pct>=0?'u':'d';el.className='lq '+u;el.querySelector('b').textContent=num(q.ltp);el.querySelector('.ar').textContent=q.pct==null?'':q.pct>=0?'▲':'▼';
  el.querySelector('small').textContent=q.pct==null?'':(q.pct>=0?'+':'')+q.pct.toFixed(2)+'%';
  if(prev!=null&&prev!==q.ltp){void el.offsetWidth;el.classList.add(q.ltp>prev?'fu':'fd')}LQSEEN[k+'|'+el.dataset.i]=q.ltp});
 const st=document.getElementById('lqst');if(st){const age=LQTS?Math.round(Date.now()/1000-LQTS):null;const sm=LQSTREAM?(LQSTREAM.connected?' · <b class="up">streaming</b>':' · stream reconnecting'):'';st.innerHTML=(age==null?`<span class="flag">Live prices: waiting${LQERR?' ('+esc(LQERR)+')':''}</span>`:`<span class="${age>15?'flag':''}">Live prices ${age}s ago${age>15&&LQERR?' · '+esc(LQERR):''}</span>`)+`<span class="sub">${sm}</span>`}}
async function pollLive(){if(!LIVE)return;try{const r=await (await fetch('/api/live',{cache:'no-store'})).json();LQ=r.quotes||{};LQTS=r.ts;LQERR=r.error;LQSTREAM=r.stream;applyLive()}catch(e){}}
const LTPSEEN={};
function ltpCell(t,w){const k=(w||'p')+t.id,prev=LTPSEEN[k],now=t.ltp;let fl='';if(prev!=null&&now!=null&&now!==prev)fl=now>prev?'fu':'fd';LTPSEEN[k]=now;
 const ref=t.prev_ltp,dir=now==null||ref==null?'':now>ref?'u':now<ref?'d':'';
 const bk=t.book||{},lt=bk.last_trade_ts?Math.round(Date.now()/1000-bk.last_trade_ts):null,spr=bk.bid&&bk.ask?(bk.ask-bk.bid)/bk.ask*100:null;
 const ago=lt==null?'':lt<90?lt+'s':Math.round(lt/60)+' min';
 return `<span class="lt ${dir} ${fl}" title="${t.ltp_ts?'price checked '+Math.round(Date.now()/1000-t.ltp_ts)+'s ago':''}">${dir==='u'?'▲':dir==='d'?'▼':''} ${num(now)}</span>${bk.bid||bk.ask?`<div class="sub" style="font-size:10px">bid ${num(bk.bid)} / ask ${num(bk.ask)}${t.last_traded&&t.last_traded!==now?' · last trade '+num(t.last_traded):''}${ago?' · traded '+ago+' ago':''}</div>`:''}${t.mark_src==='model'?`<div class="flag" style="font-size:10px;font-weight:700" title="No one is trading this option and one side of the order book is empty, so the last price is frozen. The app values it from the live ${esc(t.u_ex||'')} price (option formula, volatility taken from your entry price). It moves every few seconds with the index.">FAIR VALUE from index ${t.u_ltp?num(t.u_ltp):''}${t.u_entry?' ('+(t.u_ltp>=t.u_entry?'+':'')+num(t.u_ltp-t.u_entry)+' since entry)':''}. Option not trading.</div>`:spr!=null&&spr>3||lt!=null&&lt>300?`<div class="flag" style="font-size:10px;font-weight:700">ILLIQUID: few trades${spr!=null?', spread '+spr.toFixed(1)+'%':''}. Valued at mid of bid/ask.</div>`:''}`}
function plCell(t){const e=t.entry_price,sg=t.side==='BUY'?1:-1;if(!e||t.ltp==null)return '–';const pts=(t.ltp-e)*sg,z=Math.abs(t.pnl||0)<0.5,c=z?'':t.pnl>0?'up':'down';
 return `<span class="pl ${c}">${z?'':t.pnl>0?'+':'−'}₹${num(Math.abs(t.pnl),0)}<small>${pts>=0?'+':''}${num(pts)} pts · ${pct(t.pnl_pct)}</small></span>`}
function freshness(){const A=TR.account;const age=A.last_price_ts?Math.round(Date.now()/1000-A.last_price_ts):null;
 if(A.pricing_needed===false)return `<span class="fresh">No open trades on an open market: nothing to price right now</span>`;
 return `<span class="fresh ${age==null||age>60?'stale':''}">${age==null?'Live prices not received yet'+(A.last_tick_error?' ('+esc(A.last_tick_error)+')':''):'Prices updated '+age+'s ago'+(age>60?' · price feed stalled'+(A.last_tick_error?': '+esc(A.last_tick_error):''):'')}</span>`}
function drawCPanel(){const el=document.getElementById('cpanel');if(!el||!TR)return;const today=(TR.open[0]||{}).created;
 const rows=[...TR.open.filter(t=>t.claude_full),...TR.history.filter(t=>t.claude_full&&t.state==='CLOSED').slice(0,3)];
 document.body.classList.toggle('cp',rows.length>0);if(!rows.length){el.style.display='none';return}el.style.display='block';const C=TR.account.claude||{};
 const tot=rows.filter(t=>t.state==='OPEN').reduce((a,t)=>a+(t.pnl||0),0);
 el.innerHTML=`<div class="ch" onclick="this.parentNode.classList.toggle('min')"><span>Claude trades · ${esc((C.mode||'paper').toUpperCase())} · ₹${num(C.capital,0)}<br><small style="font-weight:500;opacity:.85">${freshness().replace(/<[^>]+>/g,'')}</small></span><span class="${tot>=0?'':''}">${rows.some(t=>t.state==='OPEN')?(tot>=0?'+':'−')+'₹'+num(Math.abs(tot),0):''} ▾</span></div>`+rows.map(t=>{
  const e=t.entry_price,l=t.state==='CLOSED'?t.exit_price:t.ltp,sg=t.side==='BUY'?1:-1;const pts=e&&l?(l-e)*sg:null;const ai=t.ai||{};
  const head=`<div style="display:flex;justify-content:space-between"><b>${esc(t.side==='BUY'?'Claude buy':'Claude sell')} · ${esc(t.symbol)}</b><span class="mode ${t.mode}">${t.mode.toUpperCase()}</span></div>`;
  if(t.state==='ARMED')return `<div class="ct">${head}<div class="sub" style="margin:4px 0"><b>Watching for the right price</b>${t.ltp?' · LTP '+num(t.ltp):''}</div><div class="sub">${esc(ai.reason||(t.watch&&t.watch.reasons||[])[0]||'first check running…')}</div><button class="btn" style="margin-top:6px" onclick="cancelArm('${t.id}')">Cancel</button></div>`;
  if(t.state==='PENDING')return `<div class="ct">${head}<div class="sub" style="margin-top:4px">Limit ${t.side.toLowerCase()} ${t.qty} @ ${num(t.entry_limit)} sent, waiting for the fill · LTP ${num(t.ltp)}</div></div>`;
  const col=pts>=0?'up':'down';
  return `<div class="ct ${t.state==='CLOSED'||Math.abs(t.pnl||0)<0.5?'':t.pnl>0?'win':'lose'}">${head}<div class="sub">${t.state==='CLOSED'?'Closed '+esc((t.closed||'').slice(11,16))+': '+esc(cut(t.exit_reason||'',80)):`${esc(t.side==='BUY'?'Bought':'Sold')} ${t.qty} @ ${num(e)} at ${esc(t.opened||'')}`}</div>
  <div class="g"><div><span class="k">Entry</span><b>${num(e)}</b></div><div><span class="k">${t.state==='CLOSED'?'Exit':'LTP now'}</span><b>${t.state==='CLOSED'?num(l):ltpCell(t,'c')}</b></div><div><span class="k">Points</span><b class="${col}">${pts==null?'–':(pts>=0?'+':'')+num(pts)}</b></div>
  <div><span class="k">%</span><b class="${col}">${pct(t.pnl_pct)}</b></div><div><span class="k">P&L ₹</span><b class="${col}">${inr(t.pnl)}</b></div><div><span class="k">Net ₹</span><b class="${(t.net_pnl??t.pnl)>=0?'up':'down'}">${inr(t.net_pnl??t.pnl)}</b></div></div>
  ${t.state!=='CLOSED'?`<div class="sub">Claude's plan: SL ${num(t.soft_stop)} · target ${num(t.target)} · max loss ${t.max_loss_pct}%</div>${ai.reason?`<div class="sub" style="margin-top:3px"><b>Claude ${esc(ai.decision||'')}:</b> ${esc(cut(ai.reason,140))}</div>`:''}<button class="btn danger" style="margin-top:6px" onclick="exitTrade('${t.id}')">Exit now</button>`:''}</div>`}).join('')}
function armedFor(o){return ((TR&&TR.open)||[]).filter(t=>t.state==='ARMED'&&String(t.token)===String(o.token))}
async function cancelArm(id){try{await api('/api/trade/exit',{id});await pollTrades();draw()}catch(e){alert(e.message)}}
function autoClick(el,id,side){const r=ROWS[id];const a=armedFor(r.order).find(x=>x.entry_mode==='auto'&&x.side===side);
 if(!el.checked){if(a)cancelArm(a.id);return}el.checked=false;ticket(id,null,side,'auto')}
const RC={};const rkey=r=>r.order.symbol;
function rowCtl(r,id){const k=rkey(r),c=RC[k]||{};const ai=TR&&TR.account.ai&&TR.account.ai.enabled;const fno=!(r.order.kind==='stock'||r.order.kind==='holding');
 const arm=armedFor(r.order),ab=arm.find(x=>x.entry_mode==='auto'&&x.side==='BUY'),as=arm.find(x=>x.entry_mode==='auto'&&x.side==='SELL');
 return `<div class="rc" data-rk="${esc(k)}"><div class="pair q4"><span>${fno?'Lots':'Qty'}</span><input type="text" inputmode="numeric" data-f="qty" placeholder="${fno?'1 lot = '+r.order.lot:'qty'}" value="${esc(c.qty||'')}" title="${fno?'Number of lots':'Number of shares'}"><span>Entry</span><input type="text" inputmode="decimal" data-f="ent" placeholder="price Rs" value="${esc(c.ent||'')}" title="Entry price. Buy / Sell: your limit price. Auto buy / sell: it enters when the price reaches this. Blank = live price (auto: it decides)."></div>
 <div class="auto"><label title="Places the buy by itself at the right moment (your entry price if given, else when signal, price and news line up). Ends at the close."><input type="checkbox" ${ab?'checked':''} onclick="autoClick(this,'${id}','BUY')"> Auto buy</label><label title="Places the sell by itself at the right moment."><input type="checkbox" ${as?'checked':''} onclick="autoClick(this,'${id}','SELL')"> Auto sell</label></div>
 <div class="auto cl"><label title="Claude decides everything: when and at what price to buy, how many (from your Claude money), stop-loss, target and exit. Untick to cancel or exit."><input type="checkbox" ${claudeFor(r.order,'BUY')?'checked':''} onclick="claudeClick(this,'${id}','BUY')"> Claude buy</label><label title="Claude decides everything for a sell: entry, size, stop-loss, target and exit."><input type="checkbox" ${claudeFor(r.order,'SELL')?'checked':''} onclick="claudeClick(this,'${id}','SELL')"> Claude sell</label></div>${ab||as?`<div class="sub" style="grid-column:1/-1;font-size:10px">${esc(((ab||as).watch||{}).status||'')} (${(ab||as).mode})</div>`:''}<label title="When the price reaches your SL, Claude decides: hold (shakeout) or exit. Max loss % still exits for sure."><input type="checkbox" data-f="csl" ${c.csl?'checked':''}> Claude SL</label><label title="Claude reviews the open trade every 15 min and can exit any time (lock profit or cut loss) when 70%+ sure."><input type="checkbox" data-f="cex" ${c.cex?'checked':''}> Claude exit</label>
 <div class="pair"><span>SL</span><input type="text" inputmode="decimal" data-f="slp" placeholder="% loss" value="${esc(c.slp||'')}" ${c.slr?'disabled':''} title="Stop-loss as % from entry, e.g. 2"><input type="text" inputmode="decimal" data-f="slr" placeholder="price Rs" value="${esc(c.slr||'')}" ${c.slp?'disabled':''} title="Stop-loss as a price in rupees, e.g. 1450"></div>
 <div class="pair"><span>Exit</span><input type="text" inputmode="decimal" data-f="exp" placeholder="% profit" value="${esc(c.exp||'')}" ${c.exr?'disabled':''} title="Exit / target as % profit from entry, e.g. 5"><input type="text" inputmode="decimal" data-f="exr" placeholder="price Rs" value="${esc(c.exr||'')}" ${c.exp?'disabled':''} title="Exit / target as a price in rupees, e.g. 2000"></div></div>${c.csl||c.cex?`<div class="sub" style="font-size:10px;margin-top:2px">${c.csl&&c.cex?'Claude decides SL and exit':c.csl?'Claude decides at the SL':'Claude decides the exit'}; your values are check points. Max loss % always exits.${ai?'':' <span class="flag">Claude off: your values apply.</span>'}</div>`:''}`}
const PAIR={slp:'slr',slr:'slp',exp:'exr',exr:'exp'};
document.addEventListener('input',e=>{const el=e.target.closest('.rc [data-f]');if(!el)return;const k=el.closest('.rc').dataset.rk,f=el.dataset.f;RC[k]=RC[k]||{};
 if(el.type!=='checkbox')el.value=el.value.replace(/[^0-9.]/g,'');RC[k][f]=el.type==='checkbox'?el.checked:el.value;
 document.querySelectorAll(`.rc[data-rk="${CSS.escape(k)}"]`).forEach(box=>{const x=box.querySelector(`[data-f="${f}"]`);if(x&&x!==el){if(x.type==='checkbox')x.checked=el.checked;else x.value=el.value}
  if(PAIR[f]){const o=box.querySelector(`[data-f="${PAIR[f]}"]`);if(o)o.disabled=!!el.value}});if(el.type==='checkbox')draw()});
function lvl(pctV,rsV,entry,side,what){const r=parseFloat(rsV);if(!isNaN(r)&&r>0)return r;const n=parseFloat(pctV);if(isNaN(n)||n<=0||!entry)return null;
 const p=n/100,up=(what==='ex')===(side==='BUY');return entry*(up?1+p:1-p)}
function estCap(o,qty,price,product){const v=qty*price;if(o.kind==='option_buy'||product==='DELIVERY')return v;if(o.kind==='stock'||o.kind==='holding')return v/5;return v*(/NIFTY/.test(o.symbol)?0.12:0.2)}
function ticket(id,mode,side,how){const r=ROWS[id];const o=r.order;const A=TR?TR.account:{default_max_loss:{}};if(how&&!mode)mode='paper';
 const fno=!(o.kind==='stock'||o.kind==='holding');const isOpt=/^option/.test(o.kind||'');
 // options: the row's own side (BUY a PE on a SELL signal is the same direction) and premium prices only, never the index/future price
 const sameDir=isOpt?(o.side===side):((r.action===side)||(r.verdict&&((side==='SELL')===/SELL|BOOK/.test(r.verdict))));
 const entry=isOpt?(r.entry||lqv(o.exchange,o.token)||null):(r.entry||r.ltp||r.price);let target=sameDir?(r.target||r.target_hint):null,stop=sameDir?(r.stop||r.stop_hint):null;
 if(!sameDir&&entry){const d=Math.abs((r.target_hint||entry*1.02)-entry)||entry*0.02;target=side==='BUY'?entry+d:entry-d;stop=side==='BUY'?entry-d/2:entry+d/2}
 const rc=RC[o.symbol]||{};const ai=A.ai&&A.ai.enabled;
 const sl2=lvl(rc.slp,rc.slr,entry,side,'sl'),ex2=lvl(rc.exp,rc.exr,entry,side,'ex');if(sl2)stop=sl2;if(ex2)target=ex2;
 const smode=rc.csl?'claude':(sl2?'hard':'smart');
 const ml=(A.default_max_loss||{})[o.kind]||5;const prod=o.kind==='holding'?'DELIVERY':'INTRADAY';
 const qty0=+rc.qty||(o.kind==='holding'&&side==='SELL'?(r.qty||1):(fno?1:Math.max(1,Math.floor((D.capital_per_trade||20000)/(entry||1)))));
 const ent0=+rc.ent||(how?null:entry);
 const t=document.getElementById('ticket');
 t.innerHTML=`<div class="hd ${mode}" id="t_hd">${how?(how==='claude'?'CLAUDE ':'AUTO ')+side+' · '+esc(o.symbol):(mode==='real'?'REAL':'PAPER')+' '+side+' · '+esc(o.symbol)}</div><div class="bd">
 ${how?`<div class="full sub" style="background:var(--soft);padding:6px 8px;border-radius:6px">${how==='claude'?'<b>Claude picks the entry.</b> Claude checks every 5 minutes (signal, price level, Nifty, VIX, news) and enters when it is 65%+ sure, at a limit price within 0.5% of live. If Claude is off or out of credit, the auto rules below are used.':'<b>Auto entry.</b> If you give an entry price it enters when the price reaches it. If blank, it enters when the signal still holds, the price is back at the signal entry level, the win chance is 50%+ and there is no fresh news against it.'} Never enters on bad news, respects your day rules and the kill switch, LIMIT order only, cancelled at the end of the day.</div>
 <div><label>Paper or real</label><select id="t_mode"><option value="paper">Paper</option><option value="real" ${A.allow_live?'':'disabled'}>Real${A.allow_live?'':' (switch is off)'}</option></select></div>`:''}
 <div class="full sub">${esc(r.what||'')} ${r.action?(isOpt?`· ${esc(r.underlying||r.key)} signal: <b>${esc(r.verdict||r.action)}</b> (this ${esc(r.type||'option')} is the trade for it; all prices below are the option premium)`:'· dashboard signal: <b>'+esc(r.verdict||r.action)+'</b>'):''}${isOpt&&!entry?'<div class="flag">No live premium for this option yet. Wait a few seconds for prices, or type your own entry price.</div>':''}</div>
 <div><label>${fno?'Lots (1 lot = '+o.lot+')':'Quantity'}</label><input type="number" id="t_q" min="1" value="${qty0}"></div>
 ${how?'':`<div><label>Order type</label><select id="t_ot" onchange="const m=this.value==='MARKET',p=document.getElementById('t_p');p.disabled=m;p.placeholder=m?'best ${side==='BUY'?'ask':'bid'} now':''"><option value="LIMIT">Limit: at my price</option><option value="MARKET">Market: ${side==='BUY'?'buy at the best ask':'sell at the best bid'} now</option></select></div>`}
 <div><label>${how?(side==='BUY'?'Buy when price reaches (blank = '+(how==='claude'?'Claude':'it')+' decides)':'Sell when price reaches (blank = '+(how==='claude'?'Claude':'it')+' decides)'):'Entry / limit price (live ± 0.3% if blank)'}</label><input type="number" id="t_p" step="${o.tick}" value="${ent0?Number(ent0).toFixed(2):''}"></div>
 <div><label id="t_tl">Target (sell point)</label><input type="number" id="t_t" step="${o.tick}" value="${target?Number(target).toFixed(2):''}"></div>
 <div><label id="t_sl">Stop-loss price</label><input type="number" id="t_s" step="${o.tick}" value="${stop?Number(stop).toFixed(2):''}"></div>
 <div><label>Max loss % (exit for sure here)</label><input type="number" id="t_m" step="0.5" value="${ml}"></div>
 <div><label>Product</label><select id="t_pr">${(fno?['INTRADAY','CARRYFORWARD']:['INTRADAY','DELIVERY']).map(x=>`<option ${x===prod?'selected':''}>${x}</option>`).join('')}</select></div>
 <label class="chk full"><input type="checkbox" id="t_at" checked> Place the target order right after the entry fills</label>
 <div class="full"><label>When the stop-loss is hit</label><select id="t_sm">
  <option value="smart" ${smode==='smart'?'selected':''}>Smart: watch, explain why it fell, exit only at max loss %</option>
  <option value="claude" ${smode==='claude'?'selected':''}>Claude SL: Claude decides hold or exit (max loss % still exits)</option>
  <option value="hard" ${smode==='hard'?'selected':''}>Hard SL: exit as soon as the stop-loss price is hit</option></select></div>
 <label class="chk full"><input type="checkbox" id="t_cx" ${rc.cex?'checked':''}> Claude exit: Claude reviews this trade every 15 min and can close it any time (profit or loss) when 70%+ sure</label>
 <div class="full sub">When Claude SL / Claude exit is ticked, <b>Claude's decision comes first</b>: your stop-loss and target become check points where Claude is asked. If Claude is off or out of credit, your values are used instead. <b>Max loss % always exits</b>, whatever Claude says.</div>
 ${ai?'':'<div class="full sub flag">Claude is switched off or has no credit right now, so your stop-loss and target values will be used.</div>'}
 <label class="chk full"><input type="checkbox" id="t_ss" checked> Watch the trade and exit for sure at max loss %</label>
 <label class="chk full"><input type="checkbox" id="t_bn" checked> Exit early if real (trusted) negative news appears</label>
 <div class="full sum" id="t_sum"></div>
 ${mode==='real'||how?`<label class="chk full" id="t_okl" style="color:var(--sell);${mode==='real'?'':'display:none'}"><input type="checkbox" id="t_ok"> I understand this sends a REAL order with real money${how?', placed automatically without asking me again':''}.</label>`:''}
 </div><div class="ft"><span class="err" id="t_err"></span><button class="btn" onclick="closeT()">Cancel</button><button class="btn ${mode==='real'?'danger':'primary'}" id="t_go">${how?'Start '+(how==='claude'?'Claude ':'auto ')+side.toLowerCase():mode==='real'?'Place REAL order':'Place paper order'}</button></div>`;
 const upd=()=>{const q=+document.getElementById('t_q').value||1,qty=(fno?q*o.lot:q)*(o.mult||1),p=+document.getElementById('t_p').value||entry,tg=+document.getElementById('t_t').value,m=+document.getElementById('t_m').value,pr=document.getElementById('t_pr').value;
  const cap=estCap(o,qty,p,pr),avail=mode==='real'?(A.funds&&A.funds.available):A.paper_balance;const sg=side==='BUY'?1:-1;
  document.getElementById('t_sum').innerHTML=`Order value ${inr(qty*p)} · capital needed ≈ <b>${inr(cap)}</b> · available ${avail!=null?inr(avail):'–'} ${avail!=null&&cap>avail?'<span class="flag">(not enough)</span>':''}<br>
  At target: <span class="up">${tg?inr((tg-p)*qty*sg):'–'}</span> · At max loss ${m}%: <span class="down">${inr(-p*qty*m/100)}</span>`};
 const lab=()=>{const cx=document.getElementById('t_cx').checked,cs=document.getElementById('t_sm').value==='claude';
  document.getElementById('t_tl').innerHTML=cx?'Target <b style="color:var(--accent)">(check point: Claude decides)</b>':'Target (sell point)';
  document.getElementById('t_sl').innerHTML=cs?'Stop-loss <b style="color:var(--accent)">(check point: Claude decides)</b>':'Stop-loss price';
  document.getElementById('t_at').disabled=cx;if(cx)document.getElementById('t_at').checked=false};
 t.querySelectorAll('input,select').forEach(x=>x.addEventListener('input',()=>{upd();lab()}));upd();lab();
 if(how){const ms=document.getElementById('t_mode');ms.onchange=()=>{const rl=ms.value==='real';document.getElementById('t_okl').style.display=rl?'':'none';const g=document.getElementById('t_go');g.className='btn '+(rl?'danger':'primary');document.getElementById('t_hd').className='hd '+ms.value}}
 document.getElementById('t_go').onclick=async()=>{const err=document.getElementById('t_err');err.textContent='';
  if(how)mode=document.getElementById('t_mode').value;
  if(mode==='real'&&!document.getElementById('t_ok').checked){err.textContent='Tick the confirmation box first.';return}
  const q=+document.getElementById('t_q').value||1;
  const body={mode,side,key:r.key,order:o,lots:q,qty:q,order_type:(document.getElementById('t_ot')||{}).value||'LIMIT',price:(document.getElementById('t_ot')||{}).value==='MARKET'?null:(+document.getElementById('t_p').value||null),target:+document.getElementById('t_t').value||null,stop:+document.getElementById('t_s').value||null,
   max_loss_pct:+document.getElementById('t_m').value||null,product:document.getElementById('t_pr').value,auto_target:document.getElementById('t_at').checked,smart_stop:document.getElementById('t_ss').checked,
   exit_on_bad_news:document.getElementById('t_bn').checked,typed_stop:!!sl2||document.getElementById('t_sm').value!=='smart',stop_mode:document.getElementById('t_sm').value,ai_manage:document.getElementById('t_cx').checked,confirm:mode==='real',entry_mode:how||null,signal:{action:r.verdict||r.action,score:r.score,confidence:r.confidence,est:r.est||null}};
  document.getElementById('t_go').disabled=true;
  try{await api('/api/order',body);closeT();await pollTrades();if(how)draw();else showTab('positions')}catch(e){err.textContent=e.message;document.getElementById('t_go').disabled=false}};
 document.getElementById('modal').classList.add('on')}
function closeT(){document.getElementById('modal').classList.remove('on')}
async function exitTrade(id){if(!confirm('Exit this trade now?'))return;try{await api('/api/trade/exit',{id});pollTrades()}catch(e){alert(e.message)}}
async function editTrade(id){const t=TR.open.find(x=>x.id===id);const tg=prompt('Target price',t.target??'');if(tg===null)return;const ml=prompt('Max loss %',t.max_loss_pct);if(ml===null)return;
 try{await api('/api/trade/update',{id,fields:{target:tg,max_loss_pct:ml}});pollTrades()}catch(e){alert(e.message)}}
async function kill(on){if(on&&!confirm('KILL SWITCH: exit EVERY open trade (paper and real), square off every open position in your Angel account (intraday, F&O, MCX, today\'s buys) and block new real orders.\n\nLong-term holdings from earlier days are NOT sold.\n\nContinue?'))return;
 try{const r=await api('/api/kill',{on});pollTrades();if(on&&r.report){const x=r.report;alert(`Kill switch ON.\nApp trades exiting: ${x.trades}\nAngel positions squared off: ${x.broker_positions}${x.errors.length?'\nProblems: '+x.errors.join('; '):''}`)}}catch(e){alert(e.message)}}
function engineSel(a){if(!a||!a.engines)return '';const e=a.engine||'claude';
 return `<select class="btn" title="Which AI makes the Claude buy / SL / exit and Auto Trade decisions: Claude (Anthropic API) or Local (models on this Mac: Ollama LLMs + FinBERT news + Chronos forecast)" onchange="setEngine(this.value)"><option value="claude" ${e==='claude'?'selected':''}>Engine: Claude</option><option value="local" ${e==='local'?'selected':''} ${a.engines.local?'':'disabled'}>Engine: Local (on this Mac)</option></select>`}
async function setEngine(v){try{await api('/api/switches',{ai_engine:v});pollTrades()}catch(e){alert(e.message)}}
function localBar(a){const m=a.models||{},t=a.today||{},v=a.last_votes;
 const tip=Object.entries(m).map(([k,x])=>k+': '+x).join('\n');
 const ok=Object.values(m).filter(x=>/ready|loaded|running/.test(x)).length;
 return `<span title="${esc(tip)}">Local AI: <b>${ok}/${Object.keys(m).length}</b> ready · ${t.calls||0} calls today · free</span>${v?`<span class="sub" title="${esc(JSON.stringify(v.votes||v.notes||''))}"> · last: ${esc(v.symbol||'')} ${esc(v.decision||'')}</span>`:''}`}
function claudeBar(a){if(!a||!a.has_key)return '';const t=a.today||{};const tok=(t.tokens_in||0)+(t.tokens_out||0);
 const mode={normal:'',saver:' <b class="flag">SAVER</b>',stopped:' <b class="down">PAUSED</b>'}[a.mode]||'';
 return `<span title="Today: ${t.calls||0} Claude calls, ${num(t.tokens_in,0)} tokens in, ${num(t.tokens_out,0)} out. Daily budget $${a.daily_budget_usd}. Saver mode above the budget: Claude only watches open trades.">Today <b>$${Number(t.cost_usd||0).toFixed(2)}</b> · ${tok>=1000?num(tok/1000,1)+'k':tok} tokens · ${t.calls||0} calls${mode}</span>
 <span title="Anthropic does not share the balance through the API, so the app counts what it spends since you last entered your balance.">Balance ≈ <b>${a.balance_left_usd==null?'not set':'$'+Number(a.balance_left_usd).toFixed(2)}</b></span>
 <button class="btn" onclick="setBal()">Set balance / budget</button><a class="btn" style="text-decoration:none;color:inherit" href="${esc(a.topup_url)}" target="_blank" rel="noopener">Top up ↗</a>`}
const CHN={brokerage:'Brokerage',stt:'STT / CTT',exchange:'Exchange charges',sebi:'SEBI fee',stamp:'Stamp duty',gst:'GST 18%',dp:'DP charge'};
const chTip=c=>c?Object.keys(CHN).filter(k=>c[k]).map(k=>`${CHN[k]}: ₹${num(c[k],2)}`).join('\n'):'';
function netCell(t){const c=t.charges;if(!c)return '';return `<div class="sub" title="${esc(chTip(c))}">charges & taxes −₹${num(c.total,2)} ⓘ</div><div><b class="${t.net_pnl>=0?'up':'down'}">net ${inr(t.net_pnl)}</b></div>${t.income_tax_est?`<div class="sub">income tax ≈ ₹${num(t.income_tax_est,0)} · take-home ${inr(t.net_pnl-t.income_tax_est)}</div>`:''}`}

function drawBots(){const B=(TR&&TR.bots)||{};document.querySelectorAll('.botbar').forEach(el=>{const c=el.dataset.bot,b=B[c];
 if(!LIVE){el.innerHTML='';return}
 if(b&&b.on){const n=b.net||0;el.innerHTML=`<div class="bot on"><b>Auto Trade ON</b> <span class="mode ${b.mode}">${b.mode.toUpperCase()}</span> · trades ${b.entered||0}/${b.max_trades} · P&L <b class="${n>0?'up':n<0?'down':''}">${inr(n)}</b> · stops at <span class="down">−₹${num(b.max_loss,0)}</span> or <span class="up">+₹${num(b.profit_target,0)}</span><div class="sub">${esc(b.status||'')}</div>${(b.trades||[]).map(t=>`<div class="sub">${esc(t.symbol)} · ${esc(t.state)}${t.net!=null?' · '+inr(t.net):''}${t.why?' · '+esc(t.why):''}</div>`).join('')}<button class="btn" onclick="autoStop('${c}')">Stop Auto Trade</button></div>`}
 else el.innerHTML=`<div class="bot"><button class="btn bt" onclick="autoStart('${c}')" title="Picks the best trade in this tab, enters and exits on its own, one at a time, until your trade count, max loss or profit target is reached">▶ Auto Trade</button>${b&&b.status?`<span class="sub"> Last run: ${esc(b.status)}${b.net!=null?' · P&L '+inr(b.net):''}</span>`:''}</div>`})}
async function autoStart(c){const n=prompt('Auto Trade: how many trades may it make?','3');if(n===null)return;
 const l=prompt('Maximum loss for this Auto Trade run (₹). It stops and exits when the run loses this much:','2000');if(l===null)return;
 const p=prompt('Profit target for this run (₹). It stops and books the profit when it reaches this:','5000');if(p===null)return;
 let mode='paper';if(TR.account.allow_live){mode=confirm('Real trading is ON.\n\nOK = Auto Trade with REAL money\nCancel = paper only')?'real':'paper';
  if(mode==='real'&&!confirm(`REAL money: up to ${n} trades, stop at −₹${l} or +₹${p}. Start?`))return}
 try{await api('/api/autotrade',{cat:c,on:true,max_trades:+n,max_loss:+l,profit_target:+p,mode,confirm:mode==='real'});pollTrades()}catch(e){alert(e.message)}}
async function autoStop(c){const x=confirm('Stop Auto Trade.\n\nOK = stop AND exit its open trade now\nCancel = stop picking new trades, keep the open one');
 try{await api('/api/autotrade',{cat:c,on:false,exit_open:x});pollTrades()}catch(e){alert(e.message)}}
const BEST_CATS=[['stocks','Stocks'],['indexopt','Index options'],['options','Stock options'],['commodities','Commodities'],['comopt','Commodity options'],['futures','Futures']];
function bestCats(){return [...document.querySelectorAll('#bestbar input.bc:checked')].map(x=>x.value)}
function drawScalp(B){const el=document.getElementById('scalpBox');if(!el)return;const S=B.scalp||{},st=S.stats||{},T=st.total||{};
 const tb=(rows,h)=>rows&&rows.length?`<table><tr><th>${h}</th><th class="n">Trades</th><th class="n">Wins</th><th class="n">Win %</th><th class="n">Net</th><th class="n">Avg / trade</th></tr>${rows.map(a=>`<tr><td>${esc(a.band)}</td><td class="n">${a.trades}</td><td class="n">${a.wins}</td><td class="n ${a.win_pct>=60?'up':a.win_pct<50?'down':''}">${a.win_pct}%</td><td class="n ${a.net>0?'up':a.net<0?'down':''}">₹${num(a.net,0)}</td><td class="n">₹${num(a.avg,0)}</td></tr>`).join('')}</table>`:'';
 if(!document.getElementById('scalpOn')){el.innerHTML=`<div class="hd" style="margin-top:10px;border-top:1px solid var(--line);padding-top:8px"><label class="ck" title="PAPER only. Many quick trades on liquid index / commodity options with 50%+ sure: target = 25% of each pick's normal predicted move, stop = 25% of its normal stop (from the fill), exit after the hold time. Every trade is recorded by sure and confidence band."><input type="checkbox" id="scalpOn" onchange="scalpSet({on:this.checked})"> <b>⚡ Scalp (paper)</b></label>
  <span>Lots <input type="number" id="scalpLots" style="width:56px" min="1" max="50" onchange="scalpSet({lots:+this.value})"></span>
  <span>Max open <input type="number" id="scalpMax" style="width:48px" min="1" max="6" onchange="scalpSet({max_open:+this.value})"></span>
  <span>Exit after <input type="number" id="scalpHold" style="width:48px" min="1" max="30" onchange="scalpSet({hold_min:+this.value})"> min</span>
  <span title="Scalp target = this % of each pick's normal predicted move (stop = same % of its normal stop). Never below half the usual points (Nifty 2.5, Bank Nifty 5, Sensex 10, MCX 1.5).">Target <input type="number" id="scalpShare" style="width:52px" min="5" max="100" onchange="scalpSet({share_pct:+this.value})">% of normal</span>
  <span>Min sure <input type="number" id="scalpSure" style="width:52px" min="40" max="95" onchange="scalpSet({min_sure:+this.value})">%</span>
  <span class="sub" id="scalpSt"></span></div><details id="scalpStats"><summary class="sub" style="cursor:pointer">Scalp results by band (click)</summary><div id="scalpTbl"></div></details>`}
 const f=(id,v)=>{const x=document.getElementById(id);if(x&&document.activeElement!==x&&v!=null)x.value=v};
 document.getElementById('scalpOn').checked=!!S.on;f('scalpLots',S.lots||10);f('scalpMax',S.max_open||3);f('scalpHold',S.hold_min||5);f('scalpSure',S.min_sure||50);f('scalpShare',S.share_pct||25);
 document.getElementById('scalpSt').innerHTML=`${S.on?'<b>ON</b> · ':''}${esc(S.status||'')} · ${T.trades||0} scalps, ${T.wins||0} wins, net <b class="${(T.net||0)>=0?'up':'down'}">₹${num(T.net||0,0)}</b> after charges`;
 document.getElementById('scalpTbl').innerHTML=tb(st.by_pattern,'1-minute pattern')+tb(st.by_sure,'Sure band')+tb(st.by_conf,'Confidence band')+tb(st.by_underlying,'Underlying')+
  ((st.recent||[]).length?`<table><tr><th>Closed</th><th>Pick</th><th class="n">Lots</th><th class="n">Sure · conf</th><th>Pattern</th><th class="n">Entry → exit</th><th class="n">Net</th><th>Why</th></tr>${st.recent.map(r=>`<tr><td>${esc(r.time)}</td><td>${esc(r.symbol)}</td><td class="n">${r.lots||''}</td><td class="n">${r.sure}% · ${r.conf}%</td><td><small>${esc((r.patterns||[]).join(', '))}</small></td><td class="n">${r.entry} → ${r.exit}</td><td class="n ${r.net>0?'up':'down'}">₹${num(r.net,0)}</td><td><small>${esc(r.why)}</small></td></tr>`).join('')}</table>`:'')}
async function scalpSet(b){try{await api('/api/scalp',b);pollTrades()}catch(e){alert(e.message)}}
function drawMissed(B){const el=document.getElementById('bestMissed');if(!el)return;const M=B.missed||[];
 if(!M.length){el.innerHTML='';return}
 const rs=v=>v==null?'–':`<span class="${v>0?'up':v<0?'down':''}">${v>0?'+':''}₹${num(v,0)}</span>`;
 el.innerHTML=`<details style="margin-top:8px"><summary class="sub" style="cursor:pointer"><b>Missed picks today (${M.length})</b>: top picks Auto buy did NOT buy, why, and what 1 lot (or share) would have made since. Click to open.</summary>
 <table><thead><tr><th>Time</th><th>Pick</th><th>Sure</th><th>Why not bought</th><th>Price then</th><th>Now</th><th>If bought: now</th><th>Best</th><th>Worst</th><th>Hit</th></tr></thead><tbody>
 ${M.map(m=>`<tr><td>${m.time}</td><td><b>${esc(m.side)}</b> ${esc(m.symbol)}<br><small class="sub">${esc(m.tab||'')} · per 1 ${m.unit}</small></td><td>${m.sure}%</td>
 <td><small>${m.reasons.map(r=>`${r.t} ${esc(r.why)}`).join('<br>')}</small>${m.bought_later?'<br><small class="up">bought later</small>':''}</td>
 <td>${num(m.price,2)}</td><td>${m.now!=null?num(m.now,2):'–'}</td><td>${rs(m.pnl_now)}</td><td>${rs(m.pnl_best)}</td><td>${rs(m.pnl_worst)}</td><td>${esc(m.hit||'–')}</td></tr>`).join('')}
 </tbody></table><div class="sub">Before charges. "Best" and "Worst" are the highest and lowest it went after the skip. "Hit" = which the signal's target or stop was reached first.</div></details>`}
function drawBest(){const el=document.getElementById('bestbar');if(!LIVE||!TR){el.style.display='none';return}el.style.display='block';
 const B=TR.best||{},on=!!B.on;setTimeout(()=>{drawMissed(B);drawScalp(B)},0);
 if(!document.getElementById('bestForm')){const saved=B.cats&&B.cats.length?B.cats:((B.schedule||{}).cats||['stocks','indexopt','comopt']);
  el.innerHTML=`<div class="bestp" id="bestP"><div class="hd" id="bestForm"><b class="t">⚡ Auto buy best picks</b>
  <span class="sub">Tick where it may invest. It ranks by how SURE the model is (win chance + confidence), then by return, and buys the top picks with part of your budget, then sells on its own.</span></div>
  <div class="hd" style="margin-top:6px">${BEST_CATS.map(([v,n])=>`<label class="ck"><input type="checkbox" class="bc" value="${v}" ${saved.includes(v)?'checked':''} onchange="bestCatsChanged()">${n}</label>`).join('')}
  <span>Budget ₹ <input type="number" id="bestBudget" value="${Math.round((B.schedule||{}).budget_now||B.budget||TR.account.paper_balance||0)}" title="With ⏰ on, this follows Auto buy's own results after charges: after a loss the next day starts with less" onchange="bestSchedReapply()"></span>
  <span>Use <input type="number" id="bestPct" value="${B.use_pct||(B.schedule||{}).use_pct||50}" style="width:60px" onchange="bestSchedReapply()">%</span>
  <span>Buy top <select id="bestPicks" onchange="bestSchedReapply()" title="Paper: up to 5 picks at once. Real: up to 2.">${[1,2,3,4,5].map(v=>`<option value="${v}" ${(B.picks||(B.schedule||{}).picks||1)===v?'selected':''}>${v}</option>`).join('')}</select></span>
  <span title="Minimum SURE % (average of win chance and confidence) before an auto trade is placed. Saved separately for Paper and Real.">Min sure <input type="number" id="bestMinSure" min="40" max="95" style="width:56px" value="${((B.min_sure||{})[(B.mode||(B.schedule||{}).mode)==='real'?'real':'paper'])||60}" onchange="bestMinSure()">%</span>
  <span title="Minimum signal CONFIDENCE % before an auto trade is placed (a separate check from Min sure). Saved separately for Paper and Real.">Min confidence <input type="number" id="bestMinConf" min="20" max="90" style="width:56px" value="${((B.min_conf||{})[(B.mode||(B.schedule||{}).mode)==='real'?'real':'paper'])||45}" onchange="bestMinConf()">%</span>
  <label class="ck" title="Ticked: when a pick passes the sure and confidence checks but the order book can't fill 1 lot yet, place a LIMIT order for 1 lot anyway and wait for sellers (cancelled after 15 min or at close). Paper fills only when the book or traded volume could really fill it. Saved separately for Paper and Real."><input type="checkbox" id="bestThin" ${((B.thin_rest||{})[(B.mode||(B.schedule||{}).mode)==='real'?'real':'paper'])?'checked':''} onchange="bestThin(this)"> Order even if book is thin</label>
  <span>Mode <select id="bestMode" title="Paper = practice money. Real = real orders on Angel One (needs the Real trading switch ON and your confirmation)" onchange="drawBest();bestSchedReapply();bestMinSureShow()"><option value="paper">Paper</option><option value="real" ${(B.mode||(B.schedule||{}).mode)==='real'?'selected':''}>Real</option></select></span>
  <span id="bestBtn"></span></div>
  <div class="hd" style="margin-top:6px"><label class="ck" title="Starts Auto buy by itself at the start time on every trading day (Mon-Fri, when the ticked markets are open) and stops it at the stop time. Uses the boxes, budget, % and mode above."><input type="checkbox" id="bestSched" ${(B.schedule||{}).on?'checked':''} onchange="bestSchedule(this)"> ⏰ Run by itself every trading day</label>
  <span>from <input type="time" id="bestStartT" value="${(B.schedule||{}).start||'09:15'}" onchange="bestSchedReapply()"> to <input type="time" id="bestStopT" value="${(B.schedule||{}).stop||'23:00'}" onchange="bestSchedReapply()"></span>
  <span class="sub" id="bestSchedNote"></span></div><div id="bestRun"></div><div id="bestRank"></div><div id="bestMissed"></div><div id="scalpBox"></div></div>`}
 document.getElementById('bestP').classList.toggle('on',on);
 {const sc=B.schedule||{},n=document.getElementById('bestSchedNote');if(n)n.textContent=sc.on?`Scheduled ${sc.start}–${sc.stop} (${(sc.mode||'paper').toUpperCase()})${sc.budget_now!=null?' · budget now ₹'+num(sc.budget_now,0):''}${sc.note?' · '+sc.note:''}`:'';}
 document.getElementById('bestBtn').innerHTML=on?`<button class="btn danger" onclick="bestStop()">■ Stop Auto buy</button>`:`<button class="btn primary" onclick="bestStart()">▶ Start Auto buy (${document.getElementById('bestMode').value==='real'?'REAL':'paper'})</button>`;
 const n=B.net||0;
 document.getElementById('bestRun').innerHTML=on||B.status?`<div class="sub" style="margin-top:6px">${on?`<b>ON</b> <span class="mode ${B.mode}">${(B.mode||'').toUpperCase()}</span> · ₹${num(B.money,0)} in use (${num(B.use_pct,0)}% of ₹${num(B.budget,0)}) on top ${B.picks} · trades ${B.entered||0}/${B.max_trades} · P&L <b class="${n>0?'up':n<0?'down':''}">${inr(n)}</b> · stops at <span class="down">−₹${num(B.max_loss,0)}</span> or <span class="up">+₹${num(B.profit_target,0)}</span> · `:'Last run: '}${esc(B.status||'')}</div>${(B.trades||[]).map(t=>`<div class="sub">${esc(t.symbol)} · ${esc(t.state)}${t.net!=null?' · '+inr(t.net):''}${t.why?' · '+esc(t.why):''}</div>`).join('')}`:'';
 const cats=bestCats(),R=(B.ranking||[]).filter(p=>cats.includes(p.cat)).slice(0,6);
 document.getElementById('bestRank').innerHTML=R.length?`<table><tr><th>#</th><th>Tab</th><th>Pick</th><th class="n">Sure</th><th class="n">Win · confidence</th><th class="n">Return / ${'lot'}</th><th class="n">Money / lot</th><th class="n">Expected / lot</th><th class="n" title="Buyers and sellers in the order book now: depth at the best 5 prices, spread and volume. Thin books rank lower; empty books are skipped.">Liquidity</th><th title="What Auto buy is doing with this pick right now, and why">Status</th></tr>${R.map((p,i)=>`<tr><td>${i+1}${i<(+document.getElementById('bestPicks').value)&&p.open!==false?' ★':''}</td><td>${esc(p.tab)}${p.open===false?' <span class="sub">(market closed)</span>':''}</td><td><span class="act ${p.side}">${p.side}</span> ${esc(p.symbol)}</td><td class="n sure ${p.sure>=65?'up':''}">${p.sure}%</td><td class="n">${p.win}% · ${p.confidence}%</td><td class="n up">${num(p.return_pct,1)}%</td><td class="n">₹${num(p.need,0)} <span class="sub">/${p.unit}</span></td><td class="n up">+₹${num(p.expected,0)}</td><td class="n ${p.liquidity>=70?'up':p.liquidity<40?'down':''}" title="${esc(p.liq_why||'')}">${p.liquidity!=null?p.liquidity+'/100':'–'}</td><td><small class="${({bought:'up',ready:'up',skip:'down',waiting:''})[(p.comment||{}).kind]||'sub'}">${esc((p.comment||{}).text||'')}</small></td></tr>`).join('')}</table><div class="sub">Liquidity first: a pick with no buyers or sellers is skipped, a thin one ranks lower and is never bought for more than half of what the order book holds. Hover the score for details.</div>`:`<div class="sub" style="margin-top:6px">No pick is good enough in the ticked tabs right now (needs BUY/SELL, 50%+ win chance and a positive expected profit).</div>`}
function bestSchedPayload(on){const mode=document.getElementById('bestMode').value;return {on,start:document.getElementById('bestStartT').value,stop:document.getElementById('bestStopT').value,
 cats:bestCats(),budget:+document.getElementById('bestBudget').value||null,use_pct:+document.getElementById('bestPct').value,picks:+document.getElementById('bestPicks').value,mode,confirm:false}}
async function bestSchedule(el){const p=bestSchedPayload(el.checked);
 if(el.checked){if(!p.cats.length){el.checked=false;return alert('Tick at least one tab first.')}
  if(p.mode==='real'){if(!TR.account.allow_live){el.checked=false;return alert('Real mode needs the Real trading switch ON first, or pick Paper.')}
   if(!confirm(`REAL MONEY every trading day ${p.start}-${p.stop}: Auto buy will place real orders on Angel One by itself. Start the schedule?`)){el.checked=false;return}p.confirm=true}}
 try{await api('/api/bestbuy',{schedule:p});pollTrades()}catch(e){el.checked=!el.checked;alert(e.message)}}
function bestMinSureShow(){const m=document.getElementById('bestMode').value,el=document.getElementById('bestMinSure'),ec=document.getElementById('bestMinConf');if(el)el.value=((TR.best||{}).min_sure||{})[m]||60;if(ec)ec.value=((TR.best||{}).min_conf||{})[m]||45;const et=document.getElementById('bestThin');if(et)et.checked=!!(((TR.best||{}).thin_rest||{})[m])}
async function bestThin(el){const m=document.getElementById('bestMode').value;
 if(el.checked&&m==='real'&&!confirm('REAL: Auto buy may place a resting LIMIT order for 1 lot even when sellers cannot fill it yet. It is cancelled after 15 min if not filled. OK?')){el.checked=false;return}
 try{await api('/api/bestbuy',{thin_rest:el.checked,mode:m});pollTrades()}catch(e){el.checked=!el.checked;alert(e.message)}}
async function bestMinConf(){const el=document.getElementById('bestMinConf'),m=document.getElementById('bestMode').value;
 try{await api('/api/bestbuy',{min_conf:+el.value,mode:m});pollTrades()}catch(e){alert(e.message);bestMinSureShow()}}
async function bestMinSure(){const el=document.getElementById('bestMinSure'),m=document.getElementById('bestMode').value;
 try{await api('/api/bestbuy',{min_sure:+el.value,mode:m});pollTrades()}catch(e){alert(e.message);bestMinSureShow()}}
async function bestSchedReapply(){const el=document.getElementById('bestSched');if(el&&el.checked)await bestSchedule(el)}
async function bestCatsChanged(){drawBest();if(!(TR.best||{}).on){try{await api('/api/bestbuy',{on:false,cats:bestCats()});pollTrades()}catch(e){}}
 if(bestCats().length)bestSchedReapply()}
async function bestStart(){const cats=bestCats(),bud=+document.getElementById('bestBudget').value,pct=+document.getElementById('bestPct').value,picks=+document.getElementById('bestPicks').value;
 if(!cats.length)return alert('Tick at least one tab to invest in.');
 const mode=document.getElementById('bestMode').value;
 if(mode==='real'&&!TR.account.allow_live)return alert('Real mode needs the "Real trading" switch at the top turned ON first. Or pick Paper.');
 if(!confirm(`${mode==='real'?'REAL MONEY on Angel One. ':'PAPER (practice). '}Auto buy: ₹${num(bud*pct/100,0)} (${pct}% of ₹${num(bud,0)}) on the top ${picks} pick${picks>1?'s':''} from ${cats.length} tab${cats.length>1?'s':''}. It buys and sells on its own (profit booking, smart stop, day rules). Start?`))return;
 try{await api('/api/bestbuy',{on:true,cats,budget:bud,use_pct:pct,picks,mode,confirm:mode==='real'});pollTrades()}catch(e){alert(e.message)}}
async function bestStop(){const x=confirm('Stop Auto buy.\n\nOK = stop AND exit its open trades now\nCancel = stop buying, keep the open trades (they still exit on their own rules)');
 try{await api('/api/bestbuy',{on:false,exit_open:x});pollTrades()}catch(e){alert(e.message)}}
const LOGK={BUY:'buy',SELL:'sell',FIRE:'buy',ARM:'',EXIT:'sell',CLOSE:'sell',AI:'',BOT:'',FEED:'bad',ERROR:'bad',CHECK:'',NOTE:'',SKIP:''};
let LOGF={day:'',trade:'',symbol:'',kind:''};
function openLog(id,sym){LOGF={day:'',trade:id,symbol:'',kind:'',label:sym};showTab('logs');loadLogs()}
let CH={key:null,ex:null,token:null,timer:null,list:[]};
const PNAME={pullback_in_trend:'Pullback in trend',momentum_run:'Momentum run',breakout_15m:'15-min breakout',reversal_after_run:'Reversal after a run',range_bounce:'Range bounce',all_tf_aligned:'All timeframes aligned'};
async function chartStart(){const el=document.getElementById('pch');if(!el)return;if(!LIVE){el.innerHTML='<div class="empty">The pattern chart needs the live dashboard.</div>';return}
 if(!CH.list.length){try{CH.list=(await (await fetch('/api/chart')).json()).list||[]}catch(e){}}
 if(!CH.token&&CH.list.length){CH.key=CH.list[0].key;CH.ex=CH.list[0].exchange;CH.token=CH.list[0].token}
 if(!document.getElementById('pchSel')){el.innerHTML=`<div class="tools"><select id="pchSel" onchange="const o=CH.list[this.value];CH.key=o.key;CH.ex=o.exchange;CH.token=o.token;chartLoad()">${CH.list.map((o,i)=>`<option value="${i}">${esc(o.key)} (${esc(o.exchange)})</option>`).join('')}</select>
  <span class="sub">1-minute candles, last ~2 hours, live price on the last candle. ▲/▼ = a pattern fired at that minute (pointing up / down). Updates every 5 s.</span></div>
  <canvas id="pchC" style="width:100%;height:420px;display:block"></canvas><div id="pchInfo"></div>`}
 chartLoad();clearInterval(CH.timer);CH.timer=setInterval(()=>{if(tab==='chart')chartLoad();else clearInterval(CH.timer)},5000)}
async function chartLoad(){if(!CH.token)return;let d;try{d=await (await fetch(`/api/chart?ex=${CH.ex}&token=${CH.token}`)).json()}catch(e){return}
 const info=document.getElementById('pchInfo');if(d.error){info.innerHTML=`<div class="flag">${esc(d.error)}</div>`;return}
 chartDraw(d);const tf=d.tf||{},rec=d.record||{};
 info.innerHTML=`<div class="sub" style="margin:6px 0">Live ${d.live!=null?num(d.live,2):'–'} · updated ${esc(d.updated||'')} · 5-min trend <b class="${d.trend>0?'up':d.trend<0?'down':''}">${d.trend>0?'UP':d.trend<0?'DOWN':'FLAT'}</b> · timeframes: ${Object.entries(tf).map(([k,v])=>`${k} <b class="${v>0?'up':v<0?'down':''}">${v>0?'▲':v<0?'▼':'–'}</b>`).join(' ')}</div>
 <div><b>Firing now:</b> ${(d.now||[]).length?d.now.map(p=>`<span class="${p.dir==='up'?'up':'down'}">${p.dir==='up'?'▲':'▼'} ${esc(PNAME[p.name]||p.name)}</span>`).join(' · '):'<span class="sub">no pattern right now</span>'}</div>
 <table style="margin-top:8px"><tr><th>Pattern</th><th>What it means</th><th class="n">Scalps</th><th class="n">Win %</th></tr>${Object.keys(PNAME).map(k=>{const r=rec[k]||{trades:0,wins:0};return `<tr><td>${PNAME[k]}</td><td><small>${({pullback_in_trend:'5-min trend one way, a 2-4 candle dip against it, then a candle back past the last high/low',momentum_run:'3+ candles the same way, each closing further, 3-min chart agrees',breakout_15m:'Close beyond the last 15 minutes\' range, with the 5-min trend',reversal_after_run:'4+ candles one way, then a strong candle the other way (counter-trend, riskier)',range_bounce:'Bounce off the 2-hour low/high while the 5-min trend is flat',all_tf_aligned:'1, 2, 3, 4, 5, 10 and 15-minute charts all pointing the same way'})[k]}</small></td><td class="n">${r.trades}</td><td class="n">${r.trades?Math.round(100*r.wins/r.trades)+'%':'–'}</td></tr>`}).join('')}</table>`}
function chartDraw(d){const cv=document.getElementById('pchC');if(!cv)return;const W=cv.clientWidth,H=cv.clientHeight,dpr=window.devicePixelRatio||1;cv.width=W*dpr;cv.height=H*dpr;
 const g=cv.getContext('2d');g.scale(dpr,dpr);const cs=getComputedStyle(document.body);const col=v=>cs.getPropertyValue(v).trim()||'#888';
 g.clearRect(0,0,W,H);const C=d.candles||[];if(!C.length){g.fillStyle=col('--mute');g.fillText('No candles yet',10,20);return}
 const lo=Math.min(...C.map(c=>c[3])),hi=Math.max(...C.map(c=>c[2])),pad=(hi-lo)*0.08||1,L=lo-pad,Hh=hi+pad,left=8,right=60,top=10,bot=22;
 const y=v=>top+(Hh-v)/(Hh-L)*(H-top-bot),bw=(W-left-right)/C.length,x=i=>left+i*bw+bw/2;
 g.strokeStyle=col('--line');g.fillStyle=col('--mute');g.font='11px system-ui';g.lineWidth=1;
 for(let k=0;k<=4;k++){const v=L+(Hh-L)*k/4,yy=y(v);g.beginPath();g.moveTo(left,yy);g.lineTo(W-right,yy);g.stroke();g.fillText(num(v,2),W-right+4,yy+4)}
 C.forEach((c,i)=>{if(i%15===0)g.fillText(c[0],x(i)-12,H-6)});
 C.forEach((c,i)=>{const up=c[4]>=c[1];g.strokeStyle=g.fillStyle=up?col('--buy'):col('--sell');g.beginPath();g.moveTo(x(i),y(c[2]));g.lineTo(x(i),y(c[3]));g.stroke();
  const t=Math.min(y(c[1]),y(c[4])),h=Math.max(1,Math.abs(y(c[1])-y(c[4])));g.fillRect(x(i)-Math.max(1,bw*0.35),t,Math.max(2,bw*0.7),h)});
 const seen={};(d.marks||[]).forEach(m=>{if(m.i>=C.length)return;const k=m.i+m.dir;seen[k]=(seen[k]||0)+1;const c=C[m.i];g.fillStyle=m.dir==='up'?col('--buy'):col('--sell');
  const yy=m.dir==='up'?y(c[3])+12+(seen[k]-1)*10:y(c[2])-6-(seen[k]-1)*10;g.fillText(m.dir==='up'?'▲':'▼',x(m.i)-4,yy)});
 const lv=d.live;if(lv!=null){g.strokeStyle=col('--wait');g.setLineDash([4,3]);g.beginPath();g.moveTo(left,y(lv));g.lineTo(W-right,y(lv));g.stroke();g.setLineDash([]);g.fillStyle=col('--wait');g.fillText(num(lv,2),W-right+4,y(lv)-4)}}
async function loadLogs(){const el=document.getElementById('lgs');if(!el)return;if(!LIVE){el.innerHTML='<div class="empty">Logs need the live dashboard (scripts/serve.py).</div>';return}
 const q=new URLSearchParams();for(const k of ['day','trade','symbol','kind'])if(LOGF[k])q.set(k,LOGF[k]);
 let j;try{j=await (await fetch('/api/decisions?'+q)).json()}catch(e){el.innerHTML='<div class="empty">Could not load logs.</div>';return}
 const rows=(j.rows||[]).slice().reverse();
 el.innerHTML=`<h2>Decision log</h2><p class="note">Every step, in order and kept on disk (data/trades/decisions/): why a trade was armed and bought (signal, win chance, liquidity, the Angel price and how old it was), every re-check (every 30 s), model votes, why it exited, and price-feed problems. Newest first. Click a line for the numbers.</p>
 <div class="tools"><select onchange="LOGF.day=this.value;loadLogs()"><option value="">Today</option>${(j.days||[]).map(d=>`<option ${d===LOGF.day?'selected':''}>${d}</option>`).join('')}</select>
 <select onchange="LOGF.kind=this.value;loadLogs()">${[['','Everything'],['ARM,FIRE,BUY,SELL,EXIT,CLOSE','Buys and exits'],['AI','Model decisions'],['BOT','Auto Trade / Auto buy'],['FEED,ERROR','Data and feed problems'],['CHECK','Re-checks']].map(([v,n])=>`<option value="${v}" ${v===LOGF.kind?'selected':''}>${n}</option>`).join('')}</select>
 <input placeholder="Symbol (e.g. SENSEX)" value="${esc(LOGF.symbol)}" onchange="LOGF.symbol=this.value;LOGF.trade='';loadLogs()">
 ${LOGF.trade?`<button class="btn" onclick="LOGF.trade='';loadLogs()">Showing one trade${LOGF.label?': '+esc(LOGF.label):''} ✕</button>`:''}<button class="btn" onclick="loadLogs()">Refresh</button></div>
 ${rows.length?`<table><thead><tr><th>Time</th><th>Type</th><th>Trade</th><th>What happened</th></tr></thead><tbody>${rows.map((r,n)=>`<tr class="row" data-k="lg${n}"><td class="sub" style="white-space:nowrap">${esc(r.t)}</td><td><span class="act ${LOGK[r.kind]==='buy'?'BUY':LOGK[r.kind]==='sell'?'SELL':LOGK[r.kind]==='bad'?'SELL':'WAIT'}">${esc(r.kind)}</span></td><td>${r.symbol?`<a href="#logs" onclick="openLog('${r.trade}','${esc(r.symbol)}');return false">${esc(r.symbol)}</a>`:''}${r.mode?`<div class="sub">${esc(r.mode)}${r.bot?' · '+esc(r.bot):''}</div>`:''}</td><td>${esc(r.msg)}</td></tr><tr class="det"><td colspan="4"><pre style="white-space:pre-wrap;margin:0;font-size:11px">${esc(JSON.stringify(r.data||{},null,1))}</pre></td></tr>`).join('')}</tbody></table>`:'<div class="empty">Nothing logged for this filter yet.</div>'}`}
const DOPEN={};
const qTip=q=>q?`From Angel One: ${q.source||''} ${q.price??''} at ${q.quoted_at||''}${q.bid!=null||q.ask!=null?' · bid '+(q.bid??'–')+' / ask '+(q.ask??'–'):''}${q.ltp?' · last trade '+q.ltp+(q.last_trade?' at '+q.last_trade:''):''}${q.order_id?' · order '+q.order_id:''}${q.corrected?' · corrected: '+q.corrected:''}`:'';
function dayTrades(d,m){const x=d[m];const lbl=m==='paper'?'PAPER trades':'REAL trades';
 if(!x||!x.items||!x.items.length)return `<div class="sub" style="margin:6px 0"><b>${lbl}</b>: none</div>`;
 const it=x.items,w=it.filter(i=>i.net>0),l=it.filter(i=>i.net<0),sm=a=>a.reduce((s,i)=>s+i.net,0);
 const best=w.length?w.reduce((a,b)=>b.net>a.net?b:a):null,worst=l.length?l.reduce((a,b)=>b.net<a.net?b:a):null;
 const row=i=>`<tr class="pos ${i.net>0.5?'win':i.net<-0.5?'lose':''}"><td class="sub">${esc(i.time_in)}${i.time_out?' → '+esc(i.time_out):''}</td><td><b>${esc(i.side)} ${esc(i.symbol)}</b><div class="sub">${esc(i.kind||'')}${i.how?' · '+esc(i.how):''} · ${i.state==='CLOSED'?'closed':'<b>still open</b> (live price)'}</div></td><td class="n">${i.qty}</td><td class="n" title="${esc(qTip(i.entry_q))}">${num(i.entry)}${i.entry_src?`<div class="sub" style="font-size:10px">${esc(i.entry_src)}</div>`:''}</td><td class="n" title="${esc(qTip(i.exit_q))}">${num(i.exit)}${i.exit_src?`<div class="sub" style="font-size:10px">${esc(i.exit_src)}</div>`:''}</td><td class="n ${i.gross>0?'up':i.gross<0?'down':''}">${inr(i.gross)}<div class="sub">${i.pnl_pct!=null?pct(i.pnl_pct):''}</div></td><td class="n">−₹${num(i.charges,2)}</td><td class="n ${i.net>0?'up':i.net<0?'down':''}"><b>${inr(i.net)}</b></td><td class="sub" style="max-width:320px">${esc(i.reason||'')}${LIVE&&i.id?` <a href="#logs" onclick="openLog('${i.id}','${esc(i.symbol)}');return false" class="sub" style="color:var(--accent)">full log ▸</a>`:''}</td></tr>`;
 return `<div style="margin:10px 0 4px"><b>${lbl}</b> · ${it.length} trades · <span class="up">${w.length} in profit ${inr(sm(w))}</span> · <span class="down">${l.length} in loss ${inr(sm(l))}</span>${best?` · biggest profit: <b>${esc(best.symbol)}</b> ${inr(best.net)}`:''}${worst?` · biggest loss: <b>${esc(worst.symbol)}</b> ${inr(worst.net)}`:''}</div>
 <table style="margin:0"><thead><tr><th>Time</th><th>Trade</th><th class="n">Qty</th><th class="n">Entry</th><th class="n">Exit / now</th><th class="n">Gross</th><th class="n">Charges</th><th class="n">Net</th><th>Why it closed</th></tr></thead><tbody>${it.slice().sort((a,b)=>b.net-a.net).map(row).join('')}</tbody></table>`}
function drawDaily(){const el=document.getElementById('dpl');if(!el||!TR)return;const A=TR.account,r=A.rules||{},rows=TR.daily||[];
 const prog=m=>{const v=(A.today_target_pnl||{})[m]||0,tg=r.daily_profit_target_inr||0,w=tg?Math.max(0,Math.min(100,v/tg*100)):0;
  return `<div class="tile"><div class="k">Today ${m==='paper'?'PAPER':'REAL'}: towards your ₹${num(tg,0)} day target</div><div class="v ${v>=0?'up':'down'}">${inr(v)}</div><span class="lossbar" style="width:100%"><i style="width:${w}%;background:var(--ok)"></i></span><div class="d">Counted ${esc(A.target_basis_words||'')}. Gross ${inr(m==='paper'?A.today_paper:A.today_real)} · after charges ${inr((A.today_net||{})[m])}</div></div>`};
 const cells=x=>x?`<td class="n">${x.trades}${x.open?`<div class="sub">${x.open} open</div>`:''}</td><td class="n ${x.gross>=0?'up':'down'}">${inr(x.gross)}</td><td class="n" title="${esc(chTip(x.parts))}">−₹${num(x.charges,2)} ⓘ</td><td class="n ${x.net>=0?'up':'down'}"><b>${inr(x.net)}</b></td><td class="n">₹${num(x.income_tax,0)}</td><td class="n ${x.take_home>=0?'up':'down'}"><b>${inr(x.take_home)}</b></td>`:'<td colspan="6" class="sub" style="text-align:center">no trades</td>';
 const sum=m=>rows.reduce((a,d)=>{const x=d[m];if(x){a.trades+=x.trades;a.open+=x.open;a.gross+=x.gross;a.charges+=x.charges;a.net+=x.net;a.income_tax+=x.income_tax;a.take_home+=x.take_home;for(const k in x.parts)a.parts[k]=(a.parts[k]||0)+x.parts[k]}return a},{trades:0,open:0,gross:0,charges:0,net:0,income_tax:0,take_home:0,parts:{}});
 const total=m=>{const a=sum(m);a.income_tax=Math.max(0,a.net)*(A.tax_rate||30)*1.04/100;a.take_home=a.net-a.income_tax;return a};
 const hd='<th class="n">Trades</th><th class="n">Gross profit</th><th class="n">Charges & taxes</th><th class="n">Net profit</th><th class="n">Income tax ≈</th><th class="n">Take-home</th>';
 el.innerHTML=`<h2>Daily profit, charges and tax</h2><p class="note">Every trade placed from this dashboard, one row per day. Charges = brokerage, STT/CTT, exchange fees, SEBI fee, stamp duty and 18% GST (hover ⓘ for the split). Income tax is an estimate at your ${A.tax_rate}% slab + 4% cess (change <code>tax.income_tax_pct</code> in settings); real tax is worked out for the whole year, so keep this amount aside. Open trades use the live price.</p>
 <div class="stats">${prog('paper')}${prog('real')}</div>`+(rows.length?`<table><thead><tr><th rowspan="2">Day</th><th colspan="6" style="text-align:center;border-bottom:1px solid var(--line)">PAPER trading</th><th colspan="6" style="text-align:center;border-bottom:1px solid var(--line)">REAL trading</th></tr><tr>${hd}${hd}</tr></thead><tbody>`+
 rows.map(d=>`<tr class="dday" style="cursor:pointer" onclick="DOPEN[\'${d.date}\']=!DOPEN[\'${d.date}\'];drawDaily()" title="Click to see every trade of this day"><td><b>${DOPEN[d.date]?'▾':'▸'} ${esc(d.date)}</b><div class="sub">click for trades</div></td>${cells(d.paper)}${cells(d.real)}</tr>`+(DOPEN[d.date]?`<tr><td colspan="13" style="padding:6px 10px 14px">${dayTrades(d,'paper')}${dayTrades(d,'real')}</td></tr>`:'')).join('')+`<tr style="border-top:2px solid var(--line)"><td><b>All days</b><div class="sub">tax on the total: losses offset profits</div></td>${cells(total('paper'))}${cells(total('real'))}</tr></tbody></table>`:'<div class="empty">No trades yet. Days appear here after your first paper or real trade.</div>')}
function rulesBar(A){const r=A.rules||{},n=A.trades_today||{},h=A.target_hit||{};
 return `<span class="rules" title="Your day rules. Paper and real are counted separately.">Trades today: paper <b>${n.paper||0}/${r.max_trades_per_day}</b> · real <b>${n.real||0}/${r.max_trades_per_day}</b> · stop at profit <b>${inr(r.daily_profit_target_inr)}</b> <span class="sub">${r.target_basis==='gross'?'before charges':r.target_basis==='after_charges'?'after charges':'after charges + income tax'}</span>${r.exit_on_target?' (and exit all)':''}${r.book_profit_inr?` · book <b>${inr(r.book_profit_inr)}</b>/trade <span class="sub">after charges, hold if ≥${r.book_hold_prob}%</span>`:''}${h.paper||h.real?' <b class="up">TARGET HIT: done for today</b>':''}</span><button class="btn" onclick="editRules()">Day rules</button>`}
async function setBal(){const a=TR.account.ai;const b=prompt('Your Anthropic credit balance in USD (see console.anthropic.com → Plans & Billing). Leave blank to keep.',a.balance_left_usd??'');if(b===null)return;
 const d=prompt('Daily Claude budget in USD (above this, Claude only watches open trades):',a.daily_budget_usd);if(d===null)return;
 try{await api('/api/ai/balance',{balance_usd:b===''?null:+b,daily_budget_usd:d===''?null:+d});pollTrades()}catch(e){alert(e.message)}}
async function editRules(){const r=TR.account.rules;const m=prompt('Max trades per day (paper and real counted separately):',r.max_trades_per_day);if(m===null)return;
 const t=prompt('Stop for the day when today\'s profit reaches (₹):',r.daily_profit_target_inr);if(t===null)return;
 const bs=prompt('Count the target on:\n1 = take-home (after charges AND estimated income tax)\n2 = after charges only\n3 = gross (before charges)',{after_tax:1,after_charges:2,gross:3}[r.target_basis]||1);if(bs===null)return;
 const x=confirm('When the profit target is reached, also EXIT all open trades?\nOK = exit them, Cancel = just stop new trades.');
 const bk=prompt('Profit booking for auto trades: exit a trade once its profit after charges reaches (₹). 0 = off.',r.book_profit_inr);if(bk===null)return;
 const hp=prompt('Hold past that only if the chance of reaching the target is at least (%). 10 points below this = hold with a tight profit floor; lower = exit.',r.book_hold_prob);if(hp===null)return;
 const sc=confirm('Use profit booking on your own manual trades too?\nOK = all trades, Cancel = only auto / Claude / Auto Trade trades.');
 try{await api('/api/switches',{rules:{max_trades_per_day:+m,daily_profit_target_inr:+t,exit_on_target:x,book_profit_inr:+bk,book_hold_prob:+hp,book_scope:sc?'all':'auto',target_basis:({'1':'after_tax','2':'after_charges','3':'gross'})[String(bs).trim()]||'after_tax'}});pollTrades()}catch(e){alert(e.message)}}
async function sw(field,on,el){if(field==='allow_live'&&on&&!confirm('Turn ON real trading?\n\nBuy / Sell buttons will send REAL orders with real money (each one still asks you to confirm). Limits stay on: daily loss cap, max open trades, max order value.'))return el.checked=false;
 try{await api('/api/switches',{[field]:on});await pollTrades();draw()}catch(e){alert(e.message);el.checked=!on}}
const csig=()=>((TR&&TR.open)||[]).filter(t=>t.claude_full||t.state==='ARMED').map(t=>t.id+t.state).join();
function tradesErr(msg){const pos=document.getElementById('pos');if(pos)pos.innerHTML=`<div class="card"><h3>Open trades</h3><p class="sub">Could not load trades: ${esc(msg)}. Retrying every few seconds. If it stays, check that the dashboard is running (./start.sh) and see logs/server.log.</p></div>`;const a=document.getElementById('acct');if(a&&!TR){a.style.display='flex';a.innerHTML=`<span class="down">Trades panel unavailable: ${esc(msg)}</span>`}}
let TRBUSY=false;
async function pollTrades(){if(!LIVE||TRBUSY)return;TRBUSY=true;let stage='loading /api/trades';try{const prev=TR&&TR.account.allow_live,ps=csig();const r=await fetch('/api/trades',{cache:'no-store'});if(!r.ok){const j=await r.json().catch(()=>({}));throw new Error(j.error||('HTTP '+r.status))}const j=await r.json();if(!j||!j.account)throw new Error('server sent no account data');TR=j;stage='drawing';if(D&&(prev!==TR.account.allow_live||ps!==csig()))draw();else drawTrades();drawBots()}catch(e){console.error('pollTrades',stage,e);tradesErr((stage==='drawing'?'page error while drawing: ':'')+(e&&e.message||e))}finally{TRBUSY=false}}
function drawTrades(){try{_drawTrades()}catch(e){console.error('drawTrades',e);tradesErr('page error while drawing: '+(e&&e.message||e))}}
function _drawTrades(){if(!TR)return;for(const [f,n] of [[drawDaily,'daily'],[drawCPanel,'claude panel'],[drawBest,'auto buy panel']]){try{f()}catch(e){console.error(n,e)}}const A=TR.account,S=TR.stats;const el=document.getElementById('acct');el.style.display='flex';
 el.innerHTML=`<span title="Paper money works like a real account: profits and losses after charges stay in it every day${A.paper_account?` (started ₹${num(A.paper_account.start,0)}, P&L ${num(A.paper_account.pnl,0)}). Click to reset`:''}" style="cursor:pointer" onclick="paperReset()">Paper balance <b>${inr(A.paper_balance)}</b></span><span>Real funds <b>${A.funds&&A.funds.available!=null?inr(A.funds.available):'–'}</b></span>
 <span title="After brokerage, STT, exchange fees, SEBI fee, stamp duty and GST. See the Daily P&L tab.">Today net: paper <b class="${(A.today_net||{}).paper>=0?'up':'down'}">${inr((A.today_net||{}).paper)}</b> · real <b class="${(A.today_net||{}).real>=0?'up':'down'}">${inr((A.today_net||{}).real)}</b> (stop at -${inr(A.daily_max_loss)})</span>
 ${A.real_locked?`<label class="sw red" style="opacity:.5" title="Real money is locked in the code while testing. Only paper trades run. Ask Claude to unlock it."><input type="checkbox" disabled><i></i>Real trading <b>LOCKED</b></label>`:`<label class="sw red" title="Real orders with real money"><input type="checkbox" ${A.allow_live?'checked':''} onchange="sw('allow_live',this.checked,this)"><i></i>Real trading <b>${A.allow_live?'ON':'off'}</b></label>`}
 <label class="sw" title="${A.ai&&A.ai.has_key?'Claude analysis, Claude SL and Claude exit':'Add ANTHROPIC_API_KEY to .env first'}"><input type="checkbox" ${A.ai&&A.ai.has_key&&!A.ai.paused?'checked':''} ${A.ai&&A.ai.has_key?'':'disabled'} onchange="sw('ai_on',this.checked,this)"><i></i>AI <b>${A.ai&&A.ai.enabled?'ON':'off'}</b></label>${engineSel(A.ai)}${A.ai&&A.ai.engine==='local'?localBar(A.ai):claudeBar(A.ai)}${rulesBar(A)}<button class="btn" onclick="claudeMoney()" title="Money Claude may use for Claude buy / Claude sell, split over the rows you tick">Claude money ₹${num((A.claude||{}).capital,0)}${(A.claude||{}).pnl?` (${(A.claude.pnl>0?'+':'')}${num(A.claude.pnl,0)})`:''} · ${((A.claude||{}).mode||'paper').toUpperCase()}</button>${A.ai&&A.ai.last_error?(A.ai.engine==='local'&&/^Starting/.test(A.ai.last_error)?` <span class="sub">Local AI: ${esc(A.ai.last_error)}</span>`:` <span class="flag" title="${esc(A.ai.last_error)}">${A.ai.engine==='local'?'Local AI':'Claude'} error: ${esc(cut(A.ai.last_error,A.ai.engine==='local'?150:60))}</span>`):''}
 ${A.market_change!=null?`<span>Nifty ${pct(A.market_change)}</span>`:''}${A.live_news&&A.live_news.last_run?`<span title="World news and news for your open trades are pulled every ${A.live_news.every_seconds}s">Live news: ${Math.round(Date.now()/1000-A.live_news.last_run)}s ago</span>`:''}
 <button class="btn kill ${A.kill_switch?'on':''}" onclick="kill(${!A.kill_switch})">${A.kill_switch?'KILL SWITCH ON (click to turn off)':'Kill switch'}</button>`;
 const pos=document.getElementById('pos');if(pos){const rows=TR.open;
  pos.innerHTML=`<h2>Open trades (${rows.length})</h2><p class="note">${freshness()} · Green = in profit, red = in loss; ▲▼ shows the last price move and flashes on every change. Checked every few seconds. The smart stop exits at your max loss %, and explains every drop.</p>`+(rows.length?`<table><thead><tr><th>Mode</th><th>Trade</th><th class="n">Entry</th><th class="n">Now</th><th class="n">P&L</th><th>Loss vs max</th><th class="n">Target</th><th class="n">Soft stop</th><th>Status · why</th><th></th></tr></thead><tbody>`+
  rows.map(t=>{const lp=Math.max(0,-t.pnl_pct),w=Math.min(100,lp/t.max_loss_pct*100);return `<tr class="pos ${t.state==='OPEN'&&Math.abs(t.pnl||0)>=0.5?(t.pnl>0?'win':'lose'):''}"><td><span class="mode ${t.mode}">${t.mode.toUpperCase()}</span></td><td><b>${esc(t.side)} ${esc(t.symbol)}</b><div class="sub">${t.qty} qty · ${esc(t.product)} · ${esc(t.state)}</div></td>
  <td class="n">${num(t.entry_price||t.entry_limit||t.want_price)}</td><td class="n">${ltpCell(t)}</td><td class="n">${t.state==='OPEN'?plCell(t):'–'}${netCell(t)}</td>
  <td><span class="lossbar"><i style="width:${w}%;background:${w>66?'var(--bad)':w>33?'var(--amber)':'var(--ok)'}"></i></span><div class="sub">-${num(lp,1)}% of max ${t.max_loss_pct}%</div></td>
  <td class="n">${num(t.target)}</td><td class="n">${num(t.soft_stop)}</td>
  <td>${t.est?`<div class="est" style="margin-bottom:4px"><span class="tag">estimate from here</span> <b class="${t.est.expected>=0?'up':'down'}">${sinr(t.est.expected)}</b> <span class="sub">win ${t.est.win_prob}% · +₹${num(t.est.to_target,0)} to target / −₹${num(t.est.to_stop,0)} to stop</span></div>`:''}<b>${esc(t.watch&&t.watch.status)}</b>${(t.watch&&t.watch.reasons||[]).map(x=>`<div class="sub">${esc(x)}</div>`).join('')}${t.ai?`<div class="sub"><b>Claude:</b> ${esc(t.ai.decision)} (${t.ai.confidence}%) ${esc(t.ai.reason)}${t.ai.estimate_view?`<br><b>Claude on the estimate:</b> ${esc(t.ai.estimate_view)}`:''}</div>`:''}<div class="sub" style="margin-top:4px">${(t.log||[]).slice(-2).map(l=>esc(l.t+' '+l.msg)).join('<br>')}</div></td>
  <td><button class="btn" onclick="editTrade('${t.id}')">Edit</button> <button class="btn danger" onclick="${t.state==='ARMED'?`cancelArm('${t.id}')`:`exitTrade('${t.id}')`}">${t.state==='ARMED'?'Cancel auto order':'Exit now'}</button></td></tr>`}).join('')+'</tbody></table>':'<div class="empty">No open trades. Use the Buy / Sell / Paper Buy / Paper Sell buttons next to any signal.</div>')}
 const j=document.getElementById('jrn');if(j){const card=(m,x)=>`<div class="tile"><div class="k">${m==='paper'?'PAPER trading':'REAL trading'}</div><div class="v">${x.win_rate!=null?x.win_rate+'% wins':'No closed trades'}</div>
  <div class="d">${x.trades} trades (${x.wins} won, ${x.losses} lost) · gross <b class="${x.total_pnl>=0?'up':'down'}">${inr(x.total_pnl)}</b> · charges −${inr(x.total_charges)} · net <b class="${x.total_net>=0?'up':'down'}">${inr(x.total_net)}</b> · open ${inr(x.unrealized)}</div>
  <div class="d">Avg win ${inr(x.avg_win)} · avg loss ${inr(x.avg_loss)}</div><div class="d">When you followed the dashboard signal: ${x.signal_win_rate!=null?x.signal_win_rate+'% wins over '+x.signal_trades+' trades':'no data yet'}</div>
  <div class="d">${Object.entries(x.by_category).map(([k,v])=>`${k}: ${v.trades} trades, ${inr(v.pnl)}`).join(' · ')}</div></div>`;
  j.innerHTML=`<h2>How well is it working?</h2><p class="note">Paper and real are kept separate. <a href="/api/journal.csv">Download the journal (CSV)</a></p><div class="stats">${card('paper',S.paper)}${card('real',S.real)}</div><h2>Closed trades</h2>`+
  (TR.history.length?`<table><thead><tr><th>When</th><th>Mode</th><th>Trade</th><th class="n">Entry</th><th class="n">Exit</th><th class="n">P&L</th><th>Why it closed</th><th>Signal</th></tr></thead><tbody>`+TR.history.map(t=>`<tr><td>${esc(t.created)}<div class="sub">${esc(t.closed||'')}</div></td><td><span class="mode ${t.mode}">${t.mode.toUpperCase()}</span></td><td><b>${esc(t.side)} ${esc(t.symbol)}</b><div class="sub">${t.qty} qty · ${esc(t.state)}</div></td><td class="n">${num(t.entry_price)}</td><td class="n">${num(t.exit_price)}</td><td class="n">${inr(t.pnl)}<br>${pct(t.pnl_pct)}${netCell(t)}</td><td class="sub">${esc(t.exit_reason||(t.log&&t.log.length?t.log[t.log.length-1].msg:''))}</td><td class="sub">${esc((t.signal||{}).action||'')} ${(t.signal||{}).confidence!=null?(t.signal.confidence+'%'):''}</td></tr>`).join('')+'</tbody></table>':'<div class="empty">No closed trades yet.</div>')}}
let AN=null,ANS=null,HZ='2y';const HZS=['2y','3y','5y','10y'];const HZN={'2y':'2 years','3y':'3 years','5y':'5 years','10y':'10 years'};
const lb=l=>`<span class="lb ${l}">${l}</span>`;const sc=v=>v==null?'–':(v>=0?'+':'')+Number(v).toFixed(2);
const heat=v=>{if(v==null)return 'var(--waitbg)';const a=Math.min(1,Math.abs(v)*2);return v>=0?`rgba(var(--buyrgb),${.1+a*.75})`:`rgba(var(--sellrgb),${.1+a*.75})`};
async function pollAnalysis(){if(!LIVE)return;try{const j=await (await fetch('/api/analysis',{cache:'no-store'})).json();const ch=!AN||!j.data||j.data.generated_ts!==AN.generated_ts;ANS=j.status;if(j.data)AN=j.data;if(ch)drawAnalysis()}catch(e){}}
const lakh=v=>{const x=100000*(1+v/100);return x>=1e7?'₹'+(x/1e7).toFixed(2)+' Cr':'₹'+(x/1e5).toFixed(2)+'L'};
const expC=e=>e?`<div style="white-space:nowrap"><b class="${e.mid>=0?'up':'down'}">${e.low>0?'+':''}${Math.round(e.low)} to ${e.high>0?'+':''}${Math.round(e.high)}%</b> a yr</div><div class="eff">middle ${e.mid>0?'+':''}${e.mid}%/yr · ₹1L → ${lakh(e.total_low)}–${lakh(e.total_high)} in ${e.years}y</div>`:'–';
const EXPNOTE='Expected return is a rough ESTIMATE, not a promise: it starts from the Nifty 50 long-run average (~11% a year), adds or subtracts up to 8% a year based on the score, blends in recent revenue growth and 3-year price growth, and pulls longer horizons back toward the market average. The range is how much the price has typically swung (5 years of monthly prices), narrowed for longer periods; there is roughly a 2 in 3 chance the yearly average lands inside it, before dividends and tax.';
function stRow(st){return {key:st.symbol,name:st.name,what:`Long-term BUY ${st.symbol} (${HZN[HZ]} view)`,action:'BUY',entry:st.raw.price,price:st.raw.price,ltp:st.raw.price,order:st.order,score:st.scores[HZ],confidence:Math.round(Math.abs(st.scores[HZ])*100)}}
function stocksTable(list,showSector){if(!list||!list.length)return '<div class="empty-s">No stock data yet (prices and results load on the next run).</div>';
 return `<table><thead><tr><th>#</th><th>Stock${showSector?' · sector':''}</th><th>${HZN[HZ]}</th><th title="${esc(EXPNOTE)}">Expected (estimate) ⓘ</th><th class="n">Price</th><th class="n">1 year (past)</th><th class="n">3y a year (past)</th><th class="n">Revenue (last yr)</th><th class="n">Profit (last yr)</th><th class="n">News 6m</th><th>Why</th><th>Trade</th></tr></thead><tbody>`+
 list.map((st,i)=>{const r=st.raw||{};return `<tr><td class="n">${i+1}</td><td><b>${esc(st.symbol)}</b><div class="sub">${esc(st.name)}${showSector?' · '+esc(st.sector_name):''}</div>${r.mcap_cr?`<div class="eff">₹${num(r.mcap_cr,0)} Cr</div>`:''}</td><td>${lb(st.labels[HZ])}<div class="eff">${sc(st.scores[HZ])}</div></td><td>${expC((st.expected||{})[HZ])}</td><td class="n">${num(r.price)}</td><td class="n">${pct(r.mom12)}</td><td class="n">${pct(r.cagr3)}</td><td class="n">${pct(r.rev)}</td><td class="n">${pct(r.prof)}</td><td class="n">${sc(r.news)}<div class="eff">${r.news_n||0} art.</div></td><td class="sub" style="max-width:340px">${(st.reasons[HZ]||[]).slice(0,3).map(esc).join('<br>')}${(r.events||[]).length?`<div class="flag" style="margin-top:3px">${esc(r.events[0].label)}: ${esc(cut(r.events[0].title,70))}</div>`:''}</td><td>${tradeBtns(stRow(st))}</td></tr>`}).join('')+'</tbody></table>'}
function sectorDetail(s){let h='<div class="why">';
 const ss=[...(s.stocks||[])].sort((a,b)=>b.scores[HZ]-a.scores[HZ]);
 h+=`<div class="box" style="grid-column:1/-1"><h4>Best stocks to buy in ${esc(s.name)} · next ${HZN[HZ]} (best first)</h4>${stocksTable(ss,false)}<div class="sub" style="margin-top:6px">Ranked by: sector outlook, 1 and 3-year price growth vs Nifty, revenue and profit growth, news about the company, court cases / orders, and company size (counts more for longer horizons). Buy opens the order ticket as a long-term (DELIVERY) order.</div><div class="sub" style="margin-top:4px">${EXPNOTE}</div></div>`;
 h+=`<div class="box verdict"><h4>Outlook</h4>${HZS.map(z=>`<div style="margin:3px 0"><b>${HZN[z]}:</b> ${lb(s.labels[z])} score ${sc(s.scores[z])}</div>`).join('')}<div class="sub" style="margin-top:6px">Why it can do well: ${esc(s.thesis)}</div><div class="sub">Main risks: ${esc(s.risks)}</div><div class="sub">Stocks used for this sector: ${s.reps.map(esc).join(', ')}</div></div>`;
 if(s.ai)h+=`<div class="box ai"><h4>Claude's view</h4><div>${esc(s.ai.thesis)}</div><div class="sub" style="margin-top:4px">Risks: ${esc(s.ai.risks)}</div><div class="sub">Claude's scores: 2y ${sc(s.ai.s2)} · 3y ${sc(s.ai.s3)} · 5y ${sc(s.ai.s5)} · 10y ${sc(s.ai.s10)}</div></div>`;
 h+=`<div class="box"><h4>Why (${HZN[HZ]} view, biggest effect first)</h4><ul>${(s.reasons[HZ]||[]).map(r=>`<li>${esc(r.text)} <span class="eff">${r.effect>=0?'+':''}${r.effect.toFixed(2)}</span></li>`).join('')}</ul></div>`;
 h+=`<div class="box"><h4>Latest news (last 30 days)</h4>${list(s.news,n=>`<li>${link(n)} <span class="sub">${esc(n.source)} · ${esc(n.date)}</span> ${sent(n.sentiment)}</li>`,'No trusted sector news in the last 30 days yet.')}</div>`;
 h+=`<div class="box" style="grid-column:1/-1"><h4>Month by month: news vs price</h4><table><thead><tr><th>Month</th><th class="n">Articles</th><th class="n">News mood</th><th class="n">Sector return</th><th class="n">Nifty return</th><th>Read</th></tr></thead><tbody>${s.monthly.map(m=>{const rel=m.return!=null&&m.nifty!=null?m.return-m.nifty:null;const agree=m.articles>=3&&rel!=null?((m.mood>0.03&&rel>0)||(m.mood<-0.03&&rel<0)?'news and price agreed':(Math.abs(m.mood)<=0.03?'news neutral':'news and price disagreed')):'';return `<tr><td>${esc(m.month)}</td><td class="n">${m.articles}</td><td class="n">${sent(m.mood*3)} ${sc(m.mood)}</td><td class="n">${pct(m.return)}</td><td class="n">${pct(m.nifty)}</td><td class="sub">${agree}</td></tr>`}).join('')}</tbody></table><div class="sub" style="margin-top:6px">${esc(s.correlation.note)} ${s.correlation.same_month!=null?`(same-month link ${s.correlation.same_month}, next-month link ${s.correlation.next_month??'–'}; 1 = perfect, 0 = none)`:''}</div></div>`;
 return h+'</div>'}
function holdAdvice(h,sec){const s2=sec?sec.scores['2y']:null,s5=sec?sec.scores['5y']:null;const weakStock=/SELL|BOOK|STOP/.test(h.verdict||'');
 if(!sec)return ['HOLD','Sector not known. Follow the stock verdict on the My holdings tab.'];
 if(s2<=-0.15&&weakStock)return ['SELL',`Weak sector (${sec.labels['2y']} for 2 years) and the stock's own signals are negative.`];
 if(s2<=-0.15&&s5<=-0.1)return ['SELL',`Sector looks ${sec.labels['2y'].toLowerCase()} for 2 years and ${sec.labels['5y'].toLowerCase()} for 5 years. Consider selling and moving the money to a stronger sector.`];
 if(s2<=-0.15)return ['REDUCE',`Sector is weak for the next 2 years but better later. Consider selling part.`];
 if(weakStock&&s5>=0.25)return ['SWITCH',`The sector is strong long-term, but this stock is weak. Consider selling it for a stronger stock in ${sec.name}.`];
 if(s2>=0.15)return ['HOLD',`Sector is ${sec.labels['2y'].toLowerCase()} for 2 years. Keep holding.`];
 return ['HOLD','Sector is neutral. Follow the stock verdict.']}
function drawAnalysis(){const el=document.getElementById('ana');if(!el)return;
 if(!LIVE){el.innerHTML='<div class="empty">The Analysis tab works in the live dashboard (localhost:8000).</div>';return}
 if(!AN){el.innerHTML=`<div class="empty">${ANS&&ANS.state==='error'?'Sector analysis failed: '+esc(ANS.last_error):'Building the sector analysis… The first run reads a year of sector news and 5 years of prices, which takes a few minutes. The tab fills in by itself.'}</div>`;return}
 const S=AN.sectors,A=AN.archive||{},ai=AN.ai||{};let h='';
 h+=`<div class="tools" style="align-items:center"><span class="sub">Updated ${esc(AN.generated)} · news archive <b>${num(A.articles,0)}</b> articles${A.oldest?' from '+esc(A.oldest)+' to '+esc(A.newest):''}${A.backfill_left?` · still reading older news (${A.backfill_left} month-searches left, the scores firm up as it fills)`:''}${ANS&&ANS.state==='updating'?' · updating now…':''}</span><button class="btn" onclick="api('/api/analysis/refresh').then(()=>{ANS.state='updating';drawAnalysis()})">Re-analyse now</button></div>`;
 h+=ai.summary?`<div class="item"><b>Claude's market summary:</b> ${esc(ai.summary)}</div>`:`<p class="note">Claude's sector view is ${ai.enabled?'not available yet'+(ai.error?' ('+esc(ai.error)+')':''):'off'}. Scores below use themes, prices, news and company results.</p>`;
 h+=`<div class="hz">${HZS.map(z=>`<button class="${z===HZ?'on':''}" onclick="HZ='${z}';drawAnalysis()">${HZN[z]}</button>`).join('')}</div>`;
 const card=k=>{const s=S[k];return `<div class="scard"><h3><span>${esc(s.name)}</span>${lb(s.labels[HZ])}</h3><div class="sub">score ${sc(s.scores[HZ])}${s.expected?` · expected <b>${Math.round(s.expected[HZ].low)} to ${Math.round(s.expected[HZ].high)}%</b> a yr`:''} · 1y price ${s.raw.mom12_abs!=null?pct(s.raw.mom12_abs):'–'} · news 30d ${sc(s.raw.news30)}</div><ul>${(s.reasons[HZ]||[]).slice(0,3).map(r=>`<li>${esc(r.text)}</li>`).join('')}</ul></div>`};
 h+=`<div class="cols" style="grid-template-columns:1fr 1fr"><div><h2>Best sectors to invest in · next ${HZN[HZ]}</h2><div class="sc">${AN.best[HZ].map(card).join('')}</div></div><div><h2>Worst sectors · avoid for the next ${HZN[HZ]}</h2><div class="sc">${AN.worst[HZ].map(card).join('')}</div></div></div>`;
 h+=`<h2>Best stocks to buy across all sectors · next ${HZN[HZ]}</h2><p class="note">Top 12 for the time frame picked above. Click any sector further down for its full list. "Expected" is an estimate with a range, not a promise (hover ⓘ for how it is worked out).</p>`+stocksTable((AN.top_stocks||{})[HZ],true);
 const H=(D&&D.recommendations.holdings)||[];const hs=AN.holdings_sector||{};
 const hrows=H.map(r=>{const k=hs[r.key];const sec=k&&S[k];const [adv,why]=holdAdvice(r,sec);return Object.assign({},r,{_sec:sec,_adv:adv,_why:why,_k:k,verdict:/SELL|REDUCE|SWITCH/.test(adv)?'SELL':r.verdict})}).sort((a,b)=>((a._sec?a._sec.scores['2y']:0)-(b._sec?b._sec.scores['2y']:0)));
 h+=`<h2>Your holdings by sector</h2><p class="note">Weakest sectors first. Use Sell / Paper Sell right here. Real Sell stays disabled until you turn on real trading.</p>`;
 h+=hrows.length?`<table><thead><tr><th>Advice</th><th>Stock · sector</th><th>2y</th><th>5y</th><th>10y</th><th class="n">Qty</th><th class="n">P&L</th><th>Stock verdict</th><th>Trade</th></tr></thead><tbody>`+hrows.map(r=>`<tr><td>${act(r._adv)}</td><td><b>${esc(r.key)}</b><div class="sub">${r._sec?esc(r._sec.name):r._k==='BROAD'?'Index / gold ETF (no single sector)':'Sector unknown'}</div><div class="plain">${esc(r._why)}</div></td><td>${r._sec?lb(r._sec.labels['2y']):'–'}</td><td>${r._sec?lb(r._sec.labels['5y']):'–'}</td><td>${r._sec?lb(r._sec.labels['10y']):'–'}</td><td class="n">${r.qty}</td><td class="n">${inr(r.pnl)}<br>${pct(r.pnl_pct)}</td><td>${act(D.recommendations.holdings.find(x=>x.key===r.key).verdict)}</td><td>${tradeBtns(r)}</td></tr>`).join('')+'</tbody></table>':'<div class="empty">No holdings loaded yet.</div>';
 const rows=AN.ranking[HZ].map(k=>S[k]);
 h+=`<h2>All sectors</h2><p class="note">Click a sector for the full reasons, its latest news and a month-by-month news vs price table. Sorted by the ${HZN[HZ]} view.</p><table><thead><tr><th>Sector</th>${HZS.map(z=>`<th>${HZN[z]}</th>`).join('')}<th title="${esc(EXPNOTE)}">Expected ${HZN[HZ]} ⓘ</th><th class="n">Price 3m</th><th class="n">Price 1y vs Nifty</th><th class="n">News 30d</th><th class="n">News 12m</th><th>Top stocks (${HZN[HZ]})</th></tr></thead><tbody>`+
  rows.map(s=>{const k='an:'+s.key;return `<tr class="row" data-k="${k}"><td><b>${esc(s.name)}</b><div class="vline"><b>Show reasons ▾</b></div></td>${HZS.map(z=>`<td>${lb(s.labels[z])}<div class="eff">${sc(s.scores[z])}</div></td>`).join('')}<td>${expC((s.expected||{})[HZ])}</td><td class="n">${pct(s.raw.mom3_abs)}</td><td class="n">${pct(s.raw.mom12)}</td><td class="n">${sc(s.raw.news30)}<div class="eff">${s.raw.news30_n||0} art.</div></td><td class="n">${sc(s.raw.news365)}<div class="eff">${s.raw.news365_n||0} art.</div></td><td>${[...(s.stocks||[])].sort((a,b)=>b.scores[HZ]-a.scores[HZ]).slice(0,3).map(st=>`<div style="white-space:nowrap"><b>${esc(st.symbol)}</b> ${lb(st.labels[HZ])}</div>`).join('')}</td></tr><tr class="det ${openRows.has(k)?'open':''}"><td colspan="11">${sectorDetail(s)}</td></tr>`}).join('')+'</tbody></table>';
 const T=AN.trend;if(T){h+=`<h2>Trend: how each sector's 2-year rating moved, month by month</h2><p class="note">Re-built from the cached news and prices for each past month, so you can see when a view changed. Number = rank out of ${Object.keys(S).length} (1 = best). Green = good, red = weak.</p><div style="overflow-x:auto"><table class="heat"><thead><tr><th>Sector</th>${T.months.map(m=>`<th>${esc(m.slice(2))}</th>`).join('')}</tr></thead><tbody>`+
  AN.ranking['2y'].map(k=>`<tr><td class="nm">${esc(S[k].name)}</td>${T.series[k].map(p=>`<td style="background:${heat(p.s2)}" title="${esc(p.month)}: score ${sc(p.s2)} (5y ${sc(p.s5)})">${p.rank}</td>`).join('')}</tr>`).join('')+'</tbody></table></div>';
  h+=`<h2>Why ratings changed</h2><p class="note">Each row: a month where a sector's rating moved noticeably, what moved it, and the news from that month that pushed it.</p>`+(T.changes.length?`<table><thead><tr><th>Month</th><th>Sector</th><th>Change</th><th>Rank</th><th>What moved it</th><th>News that month</th></tr></thead><tbody>`+T.changes.map(c=>`<tr><td>${esc(c.month)}</td><td><b>${esc(c.name)}</b></td><td><span class="${c.direction==='up'?'up':'down'}">${c.direction==='up'?'▲':'▼'}</span> ${lb(c.from_label)} → ${lb(c.to_label)}<div class="eff">${sc(c.from)} → ${sc(c.to)}</div></td><td class="n">${c.rank_from} → ${c.rank_to}</td><td class="sub">${c.drivers.map(esc).join('<br>')||'small changes across inputs'}</td><td>${c.news.length?'<ul style="margin:0;padding-left:14px">'+c.news.map(n=>`<li>${link(n)} <span class="sub">${esc(n.source)} · ${esc(n.date)}</span></li>`).join('')+'</ul>':'<span class="sub">no strong news that month (price-driven)</span>'}</td></tr>`).join('')+'</tbody></table>':'<div class="empty">No big rating changes found yet. This fills in as the news archive grows.</div>');
  if(T.snapshots&&T.snapshots.length)h+=`<h2>Changes since last week / last month (saved daily ratings)</h2><table><thead><tr><th>Sector</th><th>Since</th><th>2y score</th><th>What changed</th></tr></thead><tbody>`+T.snapshots.map(c=>`<tr><td><b>${esc(c.name)}</b></td><td>${esc(c.since)} (${c.days} days)</td><td>${sc(c.from)} → ${sc(c.to)}</td><td class="sub">${c.drivers.map(esc).join('<br>')}</td></tr>`).join('')+'</tbody></table>'}
 h+=`<p class="note" style="margin-top:16px">How the score works: long-term themes count most for 5 and 10 years; price trend, news mood and company results count more for 2 years. ${ai.enabled?'Claude\'s view adds 30% when available.':''} This is research to help you decide, not a guarantee.</p>`;
 el.innerHTML=h}
async function pollEst(){if(!LIVE||!D)return;try{LE=await (await fetch('/api/estimates',{cache:'no-store'})).json();
 document.querySelectorAll('.est[data-ei]').forEach(el=>{const k=EK[+el.dataset.ei];const r=k&&['stocks','commodities','futures','options_buy','options_sell','index_options_buy','index_options_sell','commodity_options_buy','commodity_options_sell'].flatMap(c=>D.recommendations[c]||[]).find(x=>x._ek===k);if(r)el.outerHTML=estCell(r)})}catch(e){}}
async function poll(){try{const s=await (await fetch('/api/status',{cache:'no-store'})).json();const changed=!ST||s.last_update_ts!==ST.last_update_ts;ST=s;
 if(changed&&s.last_update_ts){D=await (await fetch('/api/signals',{cache:'no-store'})).json();draw()}}catch(e){ST={state:'error',last_error:'Dashboard server not reachable. Is serve.py running?'}}drawStatus()}
if(LIVE){poll();setInterval(poll,15000);pollTrades();setInterval(pollTrades,3000);pollLive();setInterval(pollLive,2000);setInterval(pollEst,30000);pollAnalysis();setInterval(pollAnalysis,60000)}else{draw();drawStatus()}
</script></body></html>"""
