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
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Trading Signals</title>
<style>
:root{--bg:#f6f7f9;--card:#fff;--ink:#111827;--mute:#6b7280;--line:#e5e7eb;--buy:#15803d;--buybg:#dcfce7;--sell:#b91c1c;--sellbg:#fee2e2;--wait:#4b5563;--waitbg:#f3f4f6;--warn:#92400e;--warnbg:#fef3c7;--accent:#1d4ed8;--holdbg:#dbeafe;--hold:#1e40af}
*{box-sizing:border-box}body{margin:0;font:14px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;background:var(--bg);color:var(--ink)}
header{background:var(--card);border-bottom:1px solid var(--line);padding:12px 24px;display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between}
h1{font-size:18px;margin:0}.sub{color:var(--mute);font-size:12px}
.pill{display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;font-weight:600}.paper{background:var(--warnbg);color:var(--warn)}
.status{display:flex;gap:10px;align-items:center;flex-wrap:wrap;font-size:12px;color:var(--mute)}
.dot{width:9px;height:9px;border-radius:50%;display:inline-block;margin-right:4px;vertical-align:middle}
.live{background:#16a34a;box-shadow:0 0 0 3px #dcfce7}.updating{background:#f59e0b;animation:pulse 1s infinite}.error{background:#dc2626}.static,.starting{background:#9ca3af}
@keyframes pulse{50%{opacity:.35}}
button.btn{border:1px solid var(--line);background:var(--card);border-radius:8px;padding:5px 10px;font:inherit;font-size:12px;cursor:pointer}button.btn:hover{background:#f3f4f6}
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
th{font-size:11px;text-transform:uppercase;letter-spacing:.03em;color:var(--mute);background:#fafafa;font-weight:600}
td.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}th.n{text-align:right}
tr.row{cursor:pointer}tr.row:hover td{background:#f9fafb}
tr.det td{background:#fbfbfc;padding:12px}tr.det{display:none}tr.det.open{display:table-row}
.act{font-weight:700;font-size:11px;padding:3px 8px;border-radius:6px;display:inline-block;min-width:44px;text-align:center;white-space:nowrap}
.BUY{background:var(--buybg);color:var(--buy)}.SELL{background:var(--sellbg);color:var(--sell)}.WAIT,.HOLD{background:var(--waitbg);color:var(--wait)}.HOLDX{background:var(--holdbg);color:var(--hold)}
.what{font-weight:600}.plain{color:var(--mute);font-size:12px;margin-top:2px}
.vline{font-size:12px;margin-top:4px;color:#374151}.vline b{color:var(--accent);font-weight:600;cursor:pointer}
.strip{display:flex;gap:2px}.strip span{width:20px;height:15px;border-radius:3px;display:inline-block}
.striph{display:flex;gap:2px;font-size:9px;color:var(--mute);text-transform:none;letter-spacing:0}.striph span{width:20px;text-align:center}
.conf{display:inline-block;width:42px;height:6px;background:var(--line);border-radius:3px;vertical-align:middle;margin-right:6px}.conf i{display:block;height:100%;border-radius:3px;background:var(--accent)}
.why{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:10px}
.box{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 12px}
.box h4{margin:0 0 6px;font-size:12px;text-transform:uppercase;letter-spacing:.03em;color:var(--mute)}
.box.verdict{grid-column:1/-1;border-color:#bfdbfe;background:#f8fbff}.box.verdict p{margin:0;font-weight:500}
.box.fake{border-color:#fde68a;background:#fffdf5}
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
.acct{display:flex;gap:14px;flex-wrap:wrap;align-items:center;font-size:12px;color:var(--mute);padding:8px 24px;background:#fbfbfc;border-bottom:1px solid var(--line)}
.acct b{color:var(--ink)}.kill{border:1px solid #fca5a5;color:var(--sell);background:#fff}.kill.on{background:var(--sell);color:#fff;border-color:var(--sell)}
.tb{display:grid;grid-template-columns:1fr 1fr;gap:3px;min-width:138px}
.tb button{border:1px solid var(--line);background:#fff;border-radius:6px;font:inherit;font-size:11px;padding:3px 6px;cursor:pointer;white-space:nowrap}
.tb .rb{color:var(--buy);border-color:#86efac}.tb .rs{color:var(--sell);border-color:#fca5a5}.tb .pb,.tb .ps{color:#475569;border-style:dashed}
.tb button:disabled{opacity:.35;cursor:not-allowed}
.modal{position:fixed;inset:0;background:rgba(17,24,39,.45);display:none;align-items:flex-start;justify-content:center;padding-top:6vh;z-index:9}.modal.on{display:flex}
.ticket{background:#fff;border-radius:12px;width:min(560px,94vw);max-height:88vh;overflow:auto;box-shadow:0 20px 50px rgba(0,0,0,.25)}
.ticket .hd{padding:14px 18px;font-weight:700;font-size:15px;border-bottom:1px solid var(--line)}.ticket .hd.real{background:var(--sellbg);color:var(--sell)}.ticket .hd.paper{background:#f1f5f9}
.ticket .bd{padding:14px 18px;display:grid;grid-template-columns:1fr 1fr;gap:10px 14px}
.ticket label{font-size:12px;color:var(--mute);display:block}.ticket input[type=number],.ticket select{width:100%;padding:7px 9px;border:1px solid var(--line);border-radius:8px;font:inherit;margin-top:3px}
.ticket .full{grid-column:1/-1}.ticket .chk{display:flex;gap:8px;align-items:flex-start;font-size:13px;color:var(--ink)}.ticket .chk input{margin-top:3px}
.ticket .sum{background:#f8fafc;border-radius:8px;padding:10px 12px;font-size:13px}.ticket .ft{padding:12px 18px;border-top:1px solid var(--line);display:flex;gap:8px;justify-content:flex-end;align-items:center}
.ticket .err{color:var(--sell);font-size:13px;margin-right:auto}
.btn.primary{background:var(--accent);color:#fff;border-color:var(--accent)}.btn.danger{background:var(--sell);color:#fff;border-color:var(--sell)}
.mode{font-size:10px;font-weight:700;padding:2px 6px;border-radius:4px}.mode.paper{background:#e2e8f0;color:#334155}.mode.real{background:var(--sellbg);color:var(--sell)}
.lossbar{width:90px;height:6px;background:var(--line);border-radius:3px;display:inline-block;vertical-align:middle}.lossbar i{display:block;height:100%;border-radius:3px}
.stats{display:grid;grid-template-columns:1fr 1fr;gap:12px}@media(max-width:800px){.stats{grid-template-columns:1fr}}
.box.ai{border-color:#c7d2fe;background:#f8f9ff}
</style></head><body>
<header><div><h1>Trading Signals</h1><div class="status" id="status"></div></div>
<div><span class="sub">Signals, not guarantees. Paper-trade first. Always respect the max loss.</span></div></header>
<div class="acct" id="acct" style="display:none"></div>
<nav id="nav"></nav>
<div class="modal" id="modal"><div class="ticket" id="ticket"></div></div><main id="main"><div class="empty">Loading… the first analysis can take 2 to 4 minutes after starting.</div></main>
<script id="data" type="application/json">__DATA__</script>
<script>
const EMBED=JSON.parse(document.getElementById('data').textContent);const LIVE=!EMBED;
let D=EMBED,ST=null,tab=location.hash.slice(1)||'overview',openRows=new Set();
const TFS=["5m","10m","20m","30m","1h","2h","3h","4h","1d","1M"];
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const num=(v,d=2)=>v==null||v===''?'–':Number(v).toLocaleString('en-IN',{maximumFractionDigits:d});
const inr=v=>v==null?'–':'₹'+num(v,0);
const pct=v=>v==null?'–':`<span class="${v>=0?'up':'down'}">${v>=0?'+':''}${num(v,1)}%</span>`;
const color=s=>{if(s==null)return '#e5e7eb';const a=Math.min(1,Math.abs(s)*1.4);return s>=0?`rgba(21,128,61,${.15+a*.85})`:`rgba(185,28,28,${.15+a*.85})`};
const strip=tf=>'<div class="strip">'+TFS.map(t=>`<span title="${t}: ${tf&&tf[t]!=null?tf[t]:'n/a'}" style="background:${color(tf?tf[t]:null)}"></span>`).join('')+'</div>';
const striph='<div class="striph">'+TFS.map(t=>`<span>${t}</span>`).join('')+'</div>';
const vcls=v=>/SELL|BOOK PROFIT/.test(v)?'SELL':/BUY|AVERAGE/.test(v)?'BUY':/STOP|PARTIAL/.test(v)?'HOLDX':v==='HOLD'?'HOLDX':v;
const act=a=>`<span class="act ${vcls(a)}">${esc(a)}</span>`;
const conf=c=>`<span style="white-space:nowrap"><span class="conf"><i style="width:${c}%"></i></span>${c}%</span>`;
const sent=s=>s>0.15?'<span class="sent pos">positive</span>':s<-0.15?'<span class="sent neg">negative</span>':'<span class="sent neu">neutral</span>';
const ago=ts=>{if(!ts)return '–';const m=Math.round((Date.now()/1000-ts)/60);return m<1?'just now':m<60?m+' min ago':Math.round(m/60)+' h ago'};
const link=n=>`<a href="${esc(n.url)}" target="_blank" rel="noopener">${esc(n.title)}</a>`;
function list(items,f,empty){return items&&items.length?'<ul>'+items.map(f).join('')+'</ul>':`<div class="empty-s">${empty}</div>`}
function why(r){const w=r.why||{};let h='<div class="why">';
 h+=`<div class="box verdict"><h4>6. Verdict</h4><p>${esc(w.verdict)}</p>${(w.position||[]).map(p=>`<div class="sub" style="margin-top:4px">${esc(p)}</div>`).join('')}${w.fundamentals?`<div class="sub" style="margin-top:4px">Company financials: ${esc(w.fundamentals)}</div>`:''}<div class="sub" style="margin-top:4px">Scores: chart ${r.tech}, news ${r.news}, social ${r.social} → overall ${r.score} (BUY ≥ +0.20, SELL ≤ −0.20)</div></div>`;
 if(r.ai)h+=`<div class="box ai"><h4>Claude's view</h4><p style="margin:0"><b>${esc(r.ai.action)}</b> · ${r.ai.agree?'agrees with the signal':'disagrees with the signal'} · ${r.ai.confidence}% confident</p><div style="margin-top:4px">${esc(r.ai.summary)}</div><div class="sub" style="margin-top:4px">Risk: ${esc(r.ai.risk)}</div></div>`;
 h+=`<div class="box"><h4>1. Chart reasons</h4>${list(w.chart,x=>`<li>${esc(x)}</li>`,'No chart data')}</div>`;
 h+=`<div class="box"><h4>2. News (trusted sources)</h4>${(w.news_summary||[]).map(x=>`<div class="sub">${esc(x)}</div>`).join('')}${list(w.news,n=>`<li>${link(n)} <span class="sub">${esc(n.source)} · ${n.age_h}h ago</span> ${sent(n.sentiment)}</li>`,'')}</div>`;
 h+=`<div class="box fake"><h4>3. Fake or manipulative news found</h4>${(w.fake_summary||[]).map(x=>`<div class="flag" style="font-size:12px;margin-bottom:4px">${esc(x)}</div>`).join('')}${list(w.fake,n=>`<li>${link(n)} <span class="sub">${esc(n.source)}</span><div class="sub flag">${esc((n.flags||[]).join(' · '))}</div><div class="sub">${esc(n.treatment)}</div></li>`,(w.fake_summary||[]).length?'':'Nothing suspicious found for this name.')}</div>`;
 h+=`<div class="box"><h4>4. Discussions (Reddit)</h4>${list(w.social,n=>`<li>${link(n)} <span class="sub">${esc(n.source)} · ${n.engagement} votes+comments</span> ${sent(n.sentiment)}</li>`,'No recent discussions found. Social counts for only 15%.')}</div>`;
 h+=`<div class="box"><h4>5. World events affecting markets</h4>${list(w.world,n=>`<li>${link(n)} <span class="sub">${esc(n.source)}</span> ${sent(n.sentiment)}</li>`,'No major world news picked up.')}</div>`;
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
const TABS=[["overview","Overview"],["positions","Positions"],["journal","Journal"],["holdings","My holdings"],["stocks","Stocks"],["commodities","Commodities"],["futures","Futures"],["options","Options"],["news","News"],["all","All data"]];
function drawStatus(){const el=document.getElementById('status');
 if(!LIVE){el.innerHTML=`<span><span class="dot static"></span>Snapshot · ${esc(D&&D.generated)}</span><span>Start <code>python scripts/serve.py</code> for the live dashboard</span>`;return}
 if(!ST){el.innerHTML='<span><span class="dot starting"></span>Connecting…</span>';return}
 const nx=ST.next_update_ts?Math.max(0,Math.round((ST.next_update_ts-Date.now()/1000)/60)):null;
 const lbl={live:'Live',updating:'Updating now…',error:'Last update failed',starting:'Starting…'}[ST.state]||ST.state;
 el.innerHTML=`<span><span class="dot ${ST.state}"></span>${lbl}</span><span>Updated ${ago(ST.last_update_ts)}</span>${ST.state!=='updating'&&nx!=null?`<span>Next update in ${nx} min</span>`:''}<span>${esc(ST.market&&ST.market.label)}</span>${D?`<span>${esc(D.data_note)}</span>`:''}<button class="btn" id="rf">Refresh now</button>${ST.last_error?`<span class="flag">${esc(ST.last_error)}</span>`:''}`;
 document.getElementById('rf').onclick=async()=>{await fetch('/api/refresh',{method:'POST'});ST.state='updating';drawStatus()}}
function draw(){if(!D)return;for(const k in ROWS)delete ROWS[k];const R=D.recommendations,H=R.holdings||[];
 document.getElementById('nav').innerHTML=TABS.map(([k,l])=>`<button data-t="${k}" class="${k===tab?'on':''}">${l}${k==='holdings'&&H.length?' ('+H.length+')':''}</button>`).join('');
 const nifty=R.all.find(r=>r.key==='NIFTY');
 const best=k=>[...R.stocks].filter(r=>r.action===k).sort((a,b)=>k==='BUY'?b.score-a.score:a.score-b.score)[0];
 const b=best('BUY'),s=best('SELL');const world=(D.market_news&&D.market_news.world)||[];let M='';
 M+=`<section id="overview">`+(D.warnings&&D.warnings.length?`<div class="warnbox">${D.warnings.map(esc).join('<br>')}</div>`:'')+`<div class="tiles">
 <div class="tile"><div class="k">Market mood (Nifty 50)</div><div class="v">${nifty?act(nifty.action)+' '+num(nifty.price):'–'}</div><div class="d">${nifty?'score '+nifty.score+' · world/market news '+(D.market_news?D.market_news.score:'–'):''}</div></div>
 <div class="tile"><div class="k">Best stock to BUY</div><div class="v">${b?esc(b.key):'None now'}</div><div class="d">${b?'entry '+num(b.entry)+' · stop '+num(b.stop)+' · target '+num(b.target):''}</div></div>
 <div class="tile"><div class="k">Best stock to SELL (short)</div><div class="v">${s?esc(s.key):'None now'}</div><div class="d">${s?'entry '+num(s.entry)+' · stop '+num(s.stop)+' · target '+num(s.target):''}</div></div>
 <div class="tile"><div class="k">My holdings</div><div class="v">${H.length} stocks</div><div class="d">${H.filter(h=>/SELL|BOOK/.test(h.verdict)).length} to sell · ${H.filter(h=>/BUY|AVERAGE/.test(h.verdict)).length} to add · ${H.filter(h=>/HOLD/.test(h.verdict)).length} hold</div></div>
 <div class="tile"><div class="k">News checked</div><div class="v">${D.news.trusted.length} trusted</div><div class="d">${D.news.flagged.length} flagged as unreliable and ignored</div></div></div>
 <div class="cols"><div><h2>Top signals in each category</h2><p class="note">Click a row for all the reasons.</p>`+
 table('ov',[...R.stocks.slice(0,3),...R.commodities.slice(0,2),...R.futures.slice(0,2),...R.options_buy.slice(0,2)],[C.act,C.what,C.entry,C.stop,C.target,C.conf,C.trade],'No strong signals right now. Waiting is also a position.')+
 `</div><div>${D.ai&&D.ai.market_view?`<h2>Claude's market view</h2><div class="item">${esc(D.ai.market_view)}</div>`:''}<h2>World events now</h2><p class="note">These move the whole market.</p>${world.length?world.map(n=>`<div class="item">${link(n)}<div class="meta">${esc(n.source)} · ${n.age_h}h ago · ${sent(n.sentiment)}</div></div>`).join(''):'<div class="empty">No major world news picked up.</div>'}</div></div></section>`;
 M+=`<section id="positions"><div id="pos"></div></section><section id="journal"><div id="jrn"></div></section>`;
 M+=`<section id="holdings"><h2>My holdings: hold, sell, buy more or average down</h2><p class="note">From your Angel One account. Updated every cycle. Click a row for the full reasons.</p>`+
 table('h',H,[{h:'Verdict',f:r=>act(r.verdict)},{h:'Stock · why',f:r=>`<div class="what">${esc(r.key)}</div><div class="plain">${esc(r.plain)}</div><div class="vline"><b>Show all reasons ▾</b></div>`},{h:'Qty',n:1,f:r=>r.qty},{h:'Avg',n:1,f:r=>num(r.avg)},{h:'Now',n:1,f:r=>num(r.ltp)},{h:'P&L',n:1,f:r=>inr(r.pnl)+'<br>'+pct(r.pnl_pct)},{h:'Stop-loss',n:1,f:r=>num(r.stop)},
 {h:'Revenue (latest FY)',n:1,f:r=>{const f=r.fund;if(!f||!f.years||!f.years.length)return '–';const y=f.years[0];return (y.revenue?'₹'+num(y.revenue/1e7,0)+' Cr':'–')+'<br>'+pct(f.revenue_growth_pct)}},
 {h:'Profit YoY',n:1,f:r=>pct(r.fund&&r.fund.profit_growth_pct)},C.trade,C.tf],'No holdings found in your Angel One account.')+`</section>`;
 M+=`<section id="stocks"><h2>Stocks: buy or sell (intraday, cash)</h2><p class="note">Qty shown for ₹${num(D.capital_per_trade,0)} per trade (change in config/settings.yaml).</p>`+
 table('s',R.stocks,[C.act,C.what,C.entry,C.stop,C.target,{h:'Qty',n:1,f:r=>r.qty},{h:'Capital',n:1,f:r=>inr(r.capital)},C.conf,C.trade,C.tf],'No stock signals right now.')+`</section>`;
 M+=`<section id="commodities"><h2>Commodities: buy or sell (MCX futures)</h2><p class="note">MCX margin varies. Check it in the Angel One app before trading.</p>`+
 table('c',R.commodities,[C.act,C.what,C.entry,C.stop,C.target,{h:'Lot',n:1,f:r=>r.lot},C.conf,C.trade,C.tf],'No commodity signals right now.')+`</section>`;
 M+=`<section id="futures"><h2>Futures: buy or sell</h2><p class="note">Margin is a rough estimate. Check the exact figure in the app.</p>`+
 table('f',R.futures,[C.act,C.what,C.entry,C.stop,C.target,{h:'Lot',n:1,f:r=>r.lot},{h:'Margin ≈',n:1,f:r=>inr(r.margin_approx)},C.conf,C.trade],'No futures signals right now.')+`</section>`;
 M+=`<section id="options"><h2>Option buying (small capital)</h2><p class="note">You pay a premium. The most you can lose is what you pay. Entry, stop and target are option premium prices.</p>`+
 table('ob',R.options_buy,[{h:'Action',f:r=>act('BUY')},C.what,{h:'Expiry',f:r=>esc(r.expiry)},C.entry,C.stop,C.target,{h:'Lot',n:1,f:r=>r.lot},{h:'Cost / lot',n:1,f:r=>inr(r.capital)},C.conf,C.trade],'No option-buying signals right now.')+
 `<h2>Option selling (needs big margin)</h2><p class="note">You receive a premium. Profit is limited, loss can be large. Exit if the premium doubles.</p>`+
 table('os',R.options_sell,[{h:'Action',f:r=>act('SELL')},C.what,{h:'Expiry',f:r=>esc(r.expiry)},{h:'Premium',n:1,f:r=>num(r.entry)},{h:'Exit if premium hits',n:1,f:r=>num(r.stop)},{h:'Max profit / lot',n:1,f:r=>inr(r.max_profit)},{h:'Margin ≈',n:1,f:r=>inr(r.margin_approx)},C.conf,C.trade],'No option-selling signals right now.')+`</section>`;
 const ni=a=>`<div class="item">${link(a)}<div class="meta">${esc(a.source)} · trust ${Math.round(a.trust*100)}% · ${sent(a.sentiment)} ${a.symbols.length?'· '+a.symbols.map(esc).join(', '):''}</div>${a.flags.length?`<div class="meta flag">${a.flags.map(esc).join(' · ')}</div>`:''}</div>`;
 M+=`<section id="news"><p class="note">News is the main input. Items below the trust bar are not used. ${D.news.errors.length?'Sources that failed this round: '+D.news.errors.map(esc).join(', '):''}</p><div class="news"><div><h2>Trusted news used (${D.news.trusted.length})</h2>${D.news.trusted.slice(0,80).map(ni).join('')||'<div class="empty">None</div>'}</div><div><h2>Flagged as fake / unreliable (${D.news.flagged.length})</h2>${D.news.flagged.slice(0,80).map(ni).join('')||'<div class="empty">None</div>'}</div></div></section>`;
 const q0=document.getElementById('q'),c0=document.getElementById('cat'),a0=document.getElementById('ac');const qv=q0?q0.value:'',cv=c0?c0.value:'',av=a0?a0.value:'';
 M+=`<section id="all"><div class="tools"><input id="q" placeholder="Search symbol" value="${esc(qv)}"><select id="cat"><option value="">All categories</option><option>stock</option><option>index</option><option>commodity</option></select><select id="ac"><option value="">All actions</option><option>BUY</option><option>SELL</option><option>WAIT</option></select></div><div id="alltbl"></div></section>`;
 document.getElementById('main').innerHTML=M;
 document.getElementById('cat').value=cv;document.getElementById('ac').value=av;
 function drawAll(){const q=document.getElementById('q').value.toUpperCase(),c=document.getElementById('cat').value,a=document.getElementById('ac').value;
  const rows=R.all.filter(r=>(!q||r.key.includes(q))&&(!c||r.category===c)&&(!a||r.action===a)).sort((x,y)=>y.score-x.score);
  document.getElementById('alltbl').innerHTML=table('a',rows,[{h:'Name',f:r=>`<b>${esc(r.name)}</b><div class="sub">${r.category}</div>`},{h:'Price',n:1,f:r=>num(r.price)},C.act,{h:'Score',n:1,f:r=>r.score},{h:'Chart',n:1,f:r=>r.tech},{h:'News',n:1,f:r=>r.news+` <span class="sub">(${r.news_count})</span>`},{h:'Social',n:1,f:r=>r.social+` <span class="sub">(${r.social_count})</span>`},C.trade,C.tf],'Nothing matches.')}
 ['q','cat','ac'].forEach(id=>document.getElementById(id).addEventListener('input',drawAll));drawAll();
 drawTrades();showTab(tab)}
function showTab(t){tab=t;history.replaceState(null,'','#'+t);document.querySelectorAll('nav button').forEach(x=>x.classList.toggle('on',x.dataset.t===t));document.querySelectorAll('section').forEach(s=>s.classList.toggle('on',s.id===t))}
document.addEventListener('click',e=>{const nb=e.target.closest('nav button');if(nb){showTab(nb.dataset.t);return}
 if(e.target.closest('a,button,input,select'))return;const tr=e.target.closest('tr.row');if(!tr)return;const k=tr.dataset.k;const det=tr.nextElementSibling;det.classList.toggle('open');det.classList.contains('open')?openRows.add(k):openRows.delete(k)});
const TOKEN="__TOKEN__";let TR=null;const ROWS={};let rowSeq=0;
async function api(path,body){const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-Token':TOKEN},body:JSON.stringify(body||{})});const j=await r.json().catch(()=>({error:'bad response'}));if(!r.ok)throw new Error(j.error||('HTTP '+r.status));return j}
function tradeBtns(r){if(!LIVE||!r.order)return '<span class="sub">–</span>';const id='r'+(++rowSeq);ROWS[id]=r;const live=TR&&TR.account.allow_live;
 const dis=live?'':'disabled title="Real trading is off. Set trading.allow_live: true in config/settings.yaml"';
 return `<div class="tb"><button class="rb" ${dis} onclick="ticket('${id}','real','BUY')">Buy</button><button class="rs" ${dis} onclick="ticket('${id}','real','SELL')">Sell</button><button class="pb" onclick="ticket('${id}','paper','BUY')">Paper Buy</button><button class="ps" onclick="ticket('${id}','paper','SELL')">Paper Sell</button></div>`}
function estCap(o,qty,price,product){const v=qty*price;if(o.kind==='option_buy'||product==='DELIVERY')return v;if(o.kind==='stock'||o.kind==='holding')return v/5;return v*(/NIFTY/.test(o.symbol)?0.12:0.2)}
function ticket(id,mode,side){const r=ROWS[id];const o=r.order;const A=TR?TR.account:{default_max_loss:{}};
 const fno=!(o.kind==='stock'||o.kind==='holding');const sameDir=(r.action===side)||(r.verdict&&((side==='SELL')===/SELL|BOOK/.test(r.verdict)));
 const entry=r.entry||r.ltp||r.price;let target=sameDir?(r.target||r.target_hint):null,stop=sameDir?(r.stop||r.stop_hint):null;
 if(!sameDir&&entry){const d=Math.abs((r.target_hint||entry*1.02)-entry)||entry*0.02;target=side==='BUY'?entry+d:entry-d;stop=side==='BUY'?entry-d/2:entry+d/2}
 const ml=(A.default_max_loss||{})[o.kind]||5;const prod=o.kind==='holding'?'DELIVERY':'INTRADAY';
 const qty0=o.kind==='holding'&&side==='SELL'?(r.qty||1):(fno?1:Math.max(1,Math.floor((D.capital_per_trade||20000)/(entry||1))));
 const t=document.getElementById('ticket');
 t.innerHTML=`<div class="hd ${mode}">${mode==='real'?'REAL':'PAPER'} ${side} · ${esc(o.symbol)}</div><div class="bd">
 <div class="full sub">${esc(r.what||'')} ${r.action?'· dashboard signal: <b>'+esc(r.verdict||r.action)+'</b>':''}</div>
 <div><label>${fno?'Lots (1 lot = '+o.lot+')':'Quantity'}</label><input type="number" id="t_q" min="1" value="${qty0}"></div>
 <div><label>Limit price (live ± 0.3% if blank)</label><input type="number" id="t_p" step="${o.tick}" value="${entry?Number(entry).toFixed(2):''}"></div>
 <div><label>Target (sell point)</label><input type="number" id="t_t" step="${o.tick}" value="${target?Number(target).toFixed(2):''}"></div>
 <div><label>Soft stop (start watching below)</label><input type="number" id="t_s" step="${o.tick}" value="${stop?Number(stop).toFixed(2):''}"></div>
 <div><label>Max loss % (exit for sure here)</label><input type="number" id="t_m" step="0.5" value="${ml}"></div>
 <div><label>Product</label><select id="t_pr">${(fno?['INTRADAY','CARRYFORWARD']:['INTRADAY','DELIVERY']).map(x=>`<option ${x===prod?'selected':''}>${x}</option>`).join('')}</select></div>
 <label class="chk full"><input type="checkbox" id="t_at" checked> Place the target order right after the entry fills</label>
 <label class="chk full"><input type="checkbox" id="t_ss" checked> Smart stop: watch the drop, explain why, exit at max loss %</label>
 <label class="chk full"><input type="checkbox" id="t_bn" checked> Exit early if real (trusted) negative news appears</label>
 <label class="chk full"><input type="checkbox" id="t_ai" ${A.ai&&A.ai.enabled?'':'disabled'}> Let Claude exit if it advises EXIT with 70%+ confidence ${A.ai&&A.ai.enabled?'':'<span class="sub">(Claude analyst is off)</span>'}</label>
 <div class="full sum" id="t_sum"></div>
 ${mode==='real'?'<label class="chk full" style="color:var(--sell)"><input type="checkbox" id="t_ok"> I understand this sends a REAL order with real money.</label>':''}
 </div><div class="ft"><span class="err" id="t_err"></span><button class="btn" onclick="closeT()">Cancel</button><button class="btn ${mode==='real'?'danger':'primary'}" id="t_go">${mode==='real'?'Place REAL order':'Place paper order'}</button></div>`;
 const upd=()=>{const q=+document.getElementById('t_q').value||1,qty=fno?q*o.lot:q,p=+document.getElementById('t_p').value||entry,tg=+document.getElementById('t_t').value,m=+document.getElementById('t_m').value,pr=document.getElementById('t_pr').value;
  const cap=estCap(o,qty,p,pr),avail=mode==='real'?(A.funds&&A.funds.available):A.paper_balance;const sg=side==='BUY'?1:-1;
  document.getElementById('t_sum').innerHTML=`Order value ${inr(qty*p)} · capital needed ≈ <b>${inr(cap)}</b> · available ${avail!=null?inr(avail):'–'} ${avail!=null&&cap>avail?'<span class="flag">(not enough)</span>':''}<br>
  At target: <span class="up">${tg?inr((tg-p)*qty*sg):'–'}</span> · At max loss ${m}%: <span class="down">${inr(-p*qty*m/100)}</span>`};
 t.querySelectorAll('input,select').forEach(x=>x.addEventListener('input',upd));upd();
 document.getElementById('t_go').onclick=async()=>{const err=document.getElementById('t_err');err.textContent='';
  if(mode==='real'&&!document.getElementById('t_ok').checked){err.textContent='Tick the confirmation box first.';return}
  const q=+document.getElementById('t_q').value||1;
  const body={mode,side,key:r.key,order:o,lots:q,qty:q,price:+document.getElementById('t_p').value||null,target:+document.getElementById('t_t').value||null,stop:+document.getElementById('t_s').value||null,
   max_loss_pct:+document.getElementById('t_m').value||null,product:document.getElementById('t_pr').value,auto_target:document.getElementById('t_at').checked,smart_stop:document.getElementById('t_ss').checked,
   exit_on_bad_news:document.getElementById('t_bn').checked,ai_exit:document.getElementById('t_ai').checked,confirm:mode==='real',signal:{action:r.verdict||r.action,score:r.score,confidence:r.confidence}};
  document.getElementById('t_go').disabled=true;
  try{await api('/api/order',body);closeT();await pollTrades();showTab('positions')}catch(e){err.textContent=e.message;document.getElementById('t_go').disabled=false}};
 document.getElementById('modal').classList.add('on')}
function closeT(){document.getElementById('modal').classList.remove('on')}
async function exitTrade(id){if(!confirm('Exit this trade now?'))return;try{await api('/api/trade/exit',{id});pollTrades()}catch(e){alert(e.message)}}
async function editTrade(id){const t=TR.open.find(x=>x.id===id);const tg=prompt('Target price',t.target??'');if(tg===null)return;const ml=prompt('Max loss %',t.max_loss_pct);if(ml===null)return;
 try{await api('/api/trade/update',{id,fields:{target:tg,max_loss_pct:ml}});pollTrades()}catch(e){alert(e.message)}}
async function kill(on){if(on&&!confirm('Turn ON the kill switch? This exits all REAL trades and blocks new real orders.'))return;try{await api('/api/kill',{on});pollTrades()}catch(e){alert(e.message)}}
async function pollTrades(){if(!LIVE)return;try{const prev=TR&&TR.account.allow_live;TR=await (await fetch('/api/trades',{cache:'no-store'})).json();if(D&&prev!==TR.account.allow_live)draw();else drawTrades()}catch(e){}}
function drawTrades(){if(!TR)return;const A=TR.account,S=TR.stats;const el=document.getElementById('acct');el.style.display='flex';
 el.innerHTML=`<span>Paper balance <b>${inr(A.paper_balance)}</b></span><span>Real funds <b>${A.funds&&A.funds.available!=null?inr(A.funds.available):'–'}</b></span>
 <span>Today: paper <b class="${A.today_paper>=0?'up':'down'}">${inr(A.today_paper)}</b> · real <b class="${A.today_real>=0?'up':'down'}">${inr(A.today_real)}</b> (stop at -${inr(A.daily_max_loss)})</span>
 <span>Real trading: <b>${A.allow_live?'enabled':'off'}</b></span><span>Claude: <b>${A.ai&&A.ai.enabled?'on':'off'}</b>${A.ai&&A.ai.enabled?' · ~$'+A.ai.approx_cost_usd+' used':''}</span>
 ${A.market_change!=null?`<span>Nifty ${pct(A.market_change)}</span>`:''}
 <button class="btn kill ${A.kill_switch?'on':''}" onclick="kill(${!A.kill_switch})">${A.kill_switch?'KILL SWITCH ON (click to turn off)':'Kill switch'}</button>`;
 const pos=document.getElementById('pos');if(pos){const rows=TR.open;
  pos.innerHTML=`<h2>Open trades (${rows.length})</h2><p class="note">Checked every 15 seconds. The smart stop exits at your max loss %, and explains every drop.</p>`+(rows.length?`<table><thead><tr><th>Mode</th><th>Trade</th><th class="n">Entry</th><th class="n">Now</th><th class="n">P&L</th><th>Loss vs max</th><th class="n">Target</th><th class="n">Soft stop</th><th>Status · why</th><th></th></tr></thead><tbody>`+
  rows.map(t=>{const lp=Math.max(0,-t.pnl_pct),w=Math.min(100,lp/t.max_loss_pct*100);return `<tr><td><span class="mode ${t.mode}">${t.mode.toUpperCase()}</span></td><td><b>${esc(t.side)} ${esc(t.symbol)}</b><div class="sub">${t.qty} qty · ${esc(t.product)} · ${esc(t.state)}</div></td>
  <td class="n">${num(t.entry_price||t.entry_limit)}</td><td class="n">${num(t.ltp)}</td><td class="n">${inr(t.pnl)}<br>${pct(t.pnl_pct)}</td>
  <td><span class="lossbar"><i style="width:${w}%;background:${w>66?'#dc2626':w>33?'#f59e0b':'#16a34a'}"></i></span><div class="sub">-${num(lp,1)}% of max ${t.max_loss_pct}%</div></td>
  <td class="n">${num(t.target)}</td><td class="n">${num(t.soft_stop)}</td>
  <td><b>${esc(t.watch&&t.watch.status)}</b>${(t.watch&&t.watch.reasons||[]).map(x=>`<div class="sub">${esc(x)}</div>`).join('')}${t.ai?`<div class="sub"><b>Claude:</b> ${esc(t.ai.decision)} (${t.ai.confidence}%) ${esc(t.ai.reason)}</div>`:''}<div class="sub" style="margin-top:4px">${(t.log||[]).slice(-2).map(l=>esc(l.t+' '+l.msg)).join('<br>')}</div></td>
  <td><button class="btn" onclick="editTrade('${t.id}')">Edit</button> <button class="btn danger" onclick="exitTrade('${t.id}')">Exit now</button></td></tr>`}).join('')+'</tbody></table>':'<div class="empty">No open trades. Use the Buy / Sell / Paper Buy / Paper Sell buttons next to any signal.</div>')}
 const j=document.getElementById('jrn');if(j){const card=(m,x)=>`<div class="tile"><div class="k">${m==='paper'?'PAPER trading':'REAL trading'}</div><div class="v">${x.win_rate!=null?x.win_rate+'% wins':'No closed trades'}</div>
  <div class="d">${x.trades} trades (${x.wins} won, ${x.losses} lost) · total <b class="${x.total_pnl>=0?'up':'down'}">${inr(x.total_pnl)}</b> · open ${inr(x.unrealized)}</div>
  <div class="d">Avg win ${inr(x.avg_win)} · avg loss ${inr(x.avg_loss)}</div><div class="d">When you followed the dashboard signal: ${x.signal_win_rate!=null?x.signal_win_rate+'% wins over '+x.signal_trades+' trades':'no data yet'}</div>
  <div class="d">${Object.entries(x.by_category).map(([k,v])=>`${k}: ${v.trades} trades, ${inr(v.pnl)}`).join(' · ')}</div></div>`;
  j.innerHTML=`<h2>How well is it working?</h2><p class="note">Paper and real are kept separate. <a href="/api/journal.csv">Download the journal (CSV)</a></p><div class="stats">${card('paper',S.paper)}${card('real',S.real)}</div><h2>Closed trades</h2>`+
  (TR.history.length?`<table><thead><tr><th>When</th><th>Mode</th><th>Trade</th><th class="n">Entry</th><th class="n">Exit</th><th class="n">P&L</th><th>Why it closed</th><th>Signal</th></tr></thead><tbody>`+TR.history.map(t=>`<tr><td>${esc(t.created)}<div class="sub">${esc(t.closed||'')}</div></td><td><span class="mode ${t.mode}">${t.mode.toUpperCase()}</span></td><td><b>${esc(t.side)} ${esc(t.symbol)}</b><div class="sub">${t.qty} qty · ${esc(t.state)}</div></td><td class="n">${num(t.entry_price)}</td><td class="n">${num(t.exit_price)}</td><td class="n">${inr(t.pnl)}<br>${pct(t.pnl_pct)}</td><td class="sub">${esc(t.exit_reason||(t.log&&t.log.length?t.log[t.log.length-1].msg:''))}</td><td class="sub">${esc((t.signal||{}).action||'')} ${(t.signal||{}).confidence!=null?(t.signal.confidence+'%'):''}</td></tr>`).join('')+'</tbody></table>':'<div class="empty">No closed trades yet.</div>')}}
async function poll(){try{const s=await (await fetch('/api/status',{cache:'no-store'})).json();const changed=!ST||s.last_update_ts!==ST.last_update_ts;ST=s;
 if(changed&&s.last_update_ts){D=await (await fetch('/api/signals',{cache:'no-store'})).json();draw()}}catch(e){ST={state:'error',last_error:'Dashboard server not reachable. Is serve.py running?'}}drawStatus()}
if(LIVE){poll();setInterval(poll,15000);pollTrades();setInterval(pollTrades,5000)}else{draw();drawStatus()}
</script></body></html>"""
