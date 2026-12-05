"""Writes a single self-contained HTML dashboard from the analysis JSON."""
from __future__ import annotations

import json
from pathlib import Path


def render(payload: dict, path: str | Path) -> Path:
    data = json.dumps(payload, ensure_ascii=False, default=str).replace("</", "<\\/")
    html = TEMPLATE.replace("__DATA__", data)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html, encoding="utf-8")
    return path


TEMPLATE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Trading Signals</title>
<style>
:root{--bg:#f6f7f9;--card:#fff;--ink:#111827;--mute:#6b7280;--line:#e5e7eb;--buy:#15803d;--buybg:#dcfce7;--sell:#b91c1c;--sellbg:#fee2e2;--wait:#4b5563;--waitbg:#f3f4f6;--warn:#92400e;--warnbg:#fef3c7;--accent:#1d4ed8}
*{box-sizing:border-box}body{margin:0;font:14px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;background:var(--bg);color:var(--ink)}
header{background:var(--card);border-bottom:1px solid var(--line);padding:14px 24px;display:flex;flex-wrap:wrap;gap:12px;align-items:center;justify-content:space-between}
h1{font-size:18px;margin:0}.sub{color:var(--mute);font-size:12px}
.pill{display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;font-weight:600}
.paper{background:var(--warnbg);color:var(--warn)}
nav{display:flex;gap:4px;padding:0 24px;background:var(--card);border-bottom:1px solid var(--line);overflow-x:auto}
nav button{border:0;background:none;padding:12px 14px;font:inherit;color:var(--mute);cursor:pointer;border-bottom:2px solid transparent;white-space:nowrap}
nav button.on{color:var(--ink);border-bottom-color:var(--accent);font-weight:600}
main{padding:20px 24px;max-width:1280px;margin:0 auto}
section{display:none}section.on{display:block}
h2{font-size:15px;margin:22px 0 10px}h2:first-child{margin-top:0}
.note{color:var(--mute);font-size:12px;margin:-4px 0 10px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:12px}
.tile{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px}
.tile .k{color:var(--mute);font-size:12px}.tile .v{font-size:18px;font-weight:600;margin-top:4px}.tile .d{font-size:12px;color:var(--mute);margin-top:2px}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);border-radius:10px;overflow:hidden}
th,td{padding:9px 10px;text-align:left;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:11px;text-transform:uppercase;letter-spacing:.03em;color:var(--mute);background:#fafafa;font-weight:600}
td.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}th.n{text-align:right}
tr.row{cursor:pointer}tr.row:hover td{background:#f9fafb}
tr.det td{background:#fbfbfc;font-size:13px}tr.det{display:none}tr.det.open{display:table-row}
.act{font-weight:700;font-size:12px;padding:3px 8px;border-radius:6px;display:inline-block;min-width:44px;text-align:center}
.BUY{background:var(--buybg);color:var(--buy)}.SELL{background:var(--sellbg);color:var(--sell)}.WAIT{background:var(--waitbg);color:var(--wait)}
.what{font-weight:600}.plain{color:var(--mute);font-size:12px;margin-top:2px}
.strip{display:flex;gap:2px}.strip span{width:22px;height:16px;border-radius:3px;display:inline-block}
.striph{display:flex;gap:2px;font-size:9px;color:var(--mute);text-transform:none;letter-spacing:0}.striph span{width:22px;text-align:center}
.conf{display:inline-block;width:46px;height:6px;background:var(--line);border-radius:3px;vertical-align:middle;margin-right:6px}.conf i{display:block;height:100%;border-radius:3px;background:var(--accent)}
ul.r{margin:4px 0 8px 18px;padding:0}.flag{color:var(--warn)}
.empty{background:var(--card);border:1px dashed var(--line);border-radius:10px;padding:16px;color:var(--mute)}
.news{display:grid;grid-template-columns:1fr 1fr;gap:16px}@media(max-width:900px){.news{grid-template-columns:1fr}}
.item{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 12px;margin-bottom:8px}
.item a{color:var(--ink);text-decoration:none;font-weight:500}.item a:hover{text-decoration:underline}
.meta{color:var(--mute);font-size:12px;margin-top:3px}
.sent{font-size:11px;font-weight:600;padding:1px 6px;border-radius:4px}
.pos{background:var(--buybg);color:var(--buy)}.neg{background:var(--sellbg);color:var(--sell)}.neu{background:var(--waitbg);color:var(--wait)}
.tools{display:flex;gap:8px;margin-bottom:10px;flex-wrap:wrap}
.tools input,.tools select{padding:7px 10px;border:1px solid var(--line);border-radius:8px;font:inherit;background:var(--card)}
.warnbox{background:var(--warnbg);color:var(--warn);border-radius:8px;padding:10px 12px;font-size:13px;margin-bottom:14px}
</style></head><body>
<header><div><h1>Trading Signals</h1><div class="sub" id="gen"></div></div>
<div><span class="pill paper">PAPER MODE</span> <span class="sub">Signals, not guarantees. Always use the stop-loss.</span></div></header>
<nav id="nav"></nav><main id="main"></main>
<script id="data" type="application/json">__DATA__</script>
<script>
const D=JSON.parse(document.getElementById('data').textContent);
const TFS=["5m","10m","20m","30m","1h","2h","3h","4h","1d","1M"];
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const num=(v,d=2)=>v==null||v===''?'–':Number(v).toLocaleString('en-IN',{maximumFractionDigits:d});
const inr=v=>v==null?'–':'₹'+num(v,0);
const color=s=>{if(s==null)return '#e5e7eb';const a=Math.min(1,Math.abs(s)*1.4);return s>=0?`rgba(21,128,61,${.15+a*.85})`:`rgba(185,28,28,${.15+a*.85})`};
const strip=tf=>'<div class="strip">'+TFS.map(t=>`<span title="${t}: ${tf&&tf[t]!=null?tf[t]:'n/a'}" style="background:${color(tf?tf[t]:null)}"></span>`).join('')+'</div>';
const striph='<div class="striph">'+TFS.map(t=>`<span>${t}</span>`).join('')+'</div>';
const act=a=>`<span class="act ${a}">${a}</span>`;
const conf=c=>`<span style="white-space:nowrap"><span class="conf"><i style="width:${c}%"></i></span>${c}%</span>`;
const sent=s=>s>0.15?'<span class="sent pos">positive</span>':s<-0.15?'<span class="sent neg">negative</span>':'<span class="sent neu">neutral</span>';
function why(r){let h='<b>Why:</b><ul class="r">'+(r.reasons||[]).map(x=>`<li>${esc(x)}</li>`).join('')+'</ul>';
 const fl=(r.flags||[]).filter(f=>!f.startsWith('POSSIBLE'));if(fl.length)h+='<div class="flag">'+fl.map(esc).join(' · ')+'</div>';
 if(r.headlines&&r.headlines.length)h+='<b>News used:</b><ul class="r">'+r.headlines.map(n=>`<li><a href="${esc(n.url)}" target="_blank" rel="noopener">${esc(n.title)}</a> <span class="sub">${esc(n.source)} · ${n.age_h}h ago</span> ${sent(n.sentiment)}</li>`).join('')+'</ul>';
 h+=`<div class="sub">Scores: chart ${r.tech}, news ${r.news}, social ${r.social} → overall ${r.score}</div>`;return h}
function table(rows,cols,empty){if(!rows.length)return `<div class="empty">${empty}</div>`;
 let h='<table><thead><tr>'+cols.map(c=>`<th class="${c.n?'n':''}">${c.h}</th>`).join('')+'</tr></thead><tbody>';
 rows.forEach((r,i)=>{h+=`<tr class="row" onclick="this.nextSibling.classList.toggle('open')">`+cols.map(c=>`<td class="${c.n?'n':''}">${c.f(r)}</td>`).join('')+`</tr><tr class="det"><td colspan="${cols.length}">${why(r)}</td></tr>`});
 return h+'</tbody></table>'}
const C={act:{h:'Action',f:r=>act(r.action)},
 what:{h:'What to do',f:r=>`<div class="what">${esc(r.what)}</div><div class="plain">${esc(r.plain)}</div>`},
 entry:{h:'Entry',n:1,f:r=>num(r.entry)},stop:{h:'Stop-loss',n:1,f:r=>num(r.stop)},target:{h:'Target',n:1,f:r=>num(r.target)},
 conf:{h:'Confidence',f:r=>conf(r.confidence)},tf:{h:striph,f:r=>strip(r.timeframes)}};
const tabs=[["overview","Overview"],["stocks","Stocks"],["commodities","Commodities"],["futures","Futures"],["options","Options"],["news","News"],["all","All data"]];
document.getElementById('gen').textContent='Updated '+D.generated+' · data from '+D.data_note;
document.getElementById('nav').innerHTML=tabs.map(([k,l],i)=>`<button data-t="${k}" class="${i?'':'on'}">${l}</button>`).join('');
const R=D.recommendations;let M='';
const firstN=(a,n)=>a.slice(0,n);const nifty=R.all.find(r=>r.key==='NIFTY');
const best=k=>[...R.stocks].filter(r=>r.action===k).sort((a,b)=>k==='BUY'?b.score-a.score:a.score-b.score)[0];
const b=best('BUY'),s=best('SELL');
M+=`<section id="overview" class="on">`+(D.warnings&&D.warnings.length?`<div class="warnbox">${D.warnings.map(esc).join('<br>')}</div>`:'')+`<div class="tiles">
<div class="tile"><div class="k">Market mood (Nifty 50)</div><div class="v">${nifty?act(nifty.action)+' '+num(nifty.price):'–'}</div><div class="d">${nifty?'overall score '+nifty.score:''}</div></div>
<div class="tile"><div class="k">Best stock to BUY</div><div class="v">${b?esc(b.key):'None today'}</div><div class="d">${b?'entry '+num(b.entry)+' · stop '+num(b.stop)+' · target '+num(b.target):''}</div></div>
<div class="tile"><div class="k">Best stock to SELL (short)</div><div class="v">${s?esc(s.key):'None today'}</div><div class="d">${s?'entry '+num(s.entry)+' · stop '+num(s.stop)+' · target '+num(s.target):''}</div></div>
<div class="tile"><div class="k">News checked</div><div class="v">${D.news.trusted.length} trusted</div><div class="d">${D.news.flagged.length} flagged or ignored as unreliable</div></div></div>
<h2>Top signals in each category</h2><p class="note">Click any row to see why.</p>`+
table([...firstN(R.stocks,3),...firstN(R.commodities,2),...firstN(R.futures,2),...firstN(R.options_buy,2)],[C.act,C.what,C.entry,C.stop,C.target,C.conf],'No strong signals right now. Waiting is also a position.')+`</section>`;
M+=`<section id="stocks"><h2>Stocks: buy or sell (intraday, cash)</h2><p class="note">Qty shown for ₹${num(D.capital_per_trade,0)} per trade (change in config/settings.yaml).</p>`+
table(R.stocks,[C.act,C.what,C.entry,C.stop,C.target,{h:'Qty',n:1,f:r=>r.qty},{h:'Capital',n:1,f:r=>inr(r.capital)},C.conf,C.tf],'No stock signals.')+`</section>`;
M+=`<section id="commodities"><h2>Commodities: buy or sell (MCX futures)</h2><p class="note">Margin for MCX varies a lot. Check it in the Angel One app before trading.</p>`+
table(R.commodities,[C.act,C.what,C.entry,C.stop,C.target,{h:'Lot',n:1,f:r=>r.lot},C.conf,C.tf],'No commodity signals.')+`</section>`;
M+=`<section id="futures"><h2>Futures: buy or sell</h2><p class="note">Margin is a rough estimate. Check the exact figure in the app.</p>`+
table(R.futures,[C.act,C.what,C.entry,C.stop,C.target,{h:'Lot',n:1,f:r=>r.lot},{h:'Margin ≈',n:1,f:r=>inr(r.margin_approx)},C.conf],'No futures signals.')+`</section>`;
M+=`<section id="options"><h2>Option buying (small capital)</h2><p class="note">You pay a premium. The most you can lose is what you pay. Entry/stop/target are option premium prices.</p>`+
table(R.options_buy,[{h:'Action',f:r=>act('BUY')},C.what,{h:'Expiry',f:r=>esc(r.expiry)},C.entry,C.stop,C.target,{h:'Lot',n:1,f:r=>r.lot},{h:'Cost / lot',n:1,f:r=>inr(r.capital)},C.conf],'No option-buying signals.')+
`<h2>Option selling (needs big margin)</h2><p class="note">You receive a premium. Profit is limited, loss can be large. Exit if the premium doubles (stop-loss).</p>`+
table(R.options_sell,[{h:'Action',f:r=>act('SELL')},C.what,{h:'Expiry',f:r=>esc(r.expiry)},{h:'Premium',n:1,f:r=>num(r.entry)},{h:'Stop (exit at)',n:1,f:r=>num(r.stop)},{h:'Max profit / lot',n:1,f:r=>inr(r.max_profit)},{h:'Margin ≈',n:1,f:r=>inr(r.margin_approx)},C.conf],'No option-selling signals.')+`</section>`;
const ni=a=>`<div class="item"><a href="${esc(a.url)}" target="_blank" rel="noopener">${esc(a.title)}</a><div class="meta">${esc(a.source)} · trust ${Math.round(a.trust*100)}% · ${sent(a.sentiment)} ${a.symbols.length?'· '+a.symbols.map(esc).join(', '):''}</div>${a.flags.length?`<div class="meta flag">${a.flags.map(esc).join(' · ')}</div>`:''}</div>`;
M+=`<section id="news"><p class="note">News is the main input. Articles below the trust bar are not used for signals. ${D.news.errors.length?'Some sources failed: '+D.news.errors.map(esc).join(', '):''}</p><div class="news"><div><h2>Trusted news used (${D.news.trusted.length})</h2>${D.news.trusted.slice(0,60).map(ni).join('')||'<div class="empty">None</div>'}</div><div><h2>Flagged / ignored (${D.news.flagged.length})</h2>${D.news.flagged.slice(0,60).map(ni).join('')||'<div class="empty">None</div>'}</div></div></section>`;
M+=`<section id="all"><div class="tools"><input id="q" placeholder="Search symbol"><select id="cat"><option value="">All categories</option><option>stock</option><option>index</option><option>commodity</option></select><select id="ac"><option value="">All actions</option><option>BUY</option><option>SELL</option><option>WAIT</option></select></div><div id="alltbl"></div></section>`;
document.getElementById('main').innerHTML=M;
function drawAll(){const q=document.getElementById('q').value.toUpperCase(),c=document.getElementById('cat').value,a=document.getElementById('ac').value;
 const rows=R.all.filter(r=>(!q||r.key.includes(q))&&(!c||r.category===c)&&(!a||r.action===a)).sort((x,y)=>y.score-x.score);
 document.getElementById('alltbl').innerHTML=table(rows,[{h:'Name',f:r=>`<b>${esc(r.name)}</b><div class="sub">${r.category}</div>`},{h:'Price',n:1,f:r=>num(r.price)},C.act,{h:'Score',n:1,f:r=>r.score},{h:'Chart',n:1,f:r=>r.tech},{h:'News',n:1,f:r=>r.news+` <span class="sub">(${r.news_count})</span>`},{h:'Social',n:1,f:r=>r.social+` <span class="sub">(${r.social_count})</span>`},C.tf],'Nothing matches.')}
['q','cat','ac'].forEach(id=>document.getElementById(id).addEventListener('input',drawAll));drawAll();
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>{document.querySelectorAll('nav button').forEach(x=>x.classList.toggle('on',x===b));document.querySelectorAll('section').forEach(s=>s.classList.toggle('on',s.id===b.dataset.t))});
</script></body></html>"""
