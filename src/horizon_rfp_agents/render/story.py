"""The animated walkthrough: ``story.html``, a 2-3 minute click-through "film" that explains the proposal.

The deck is the decision document (every number, source and risk). The walkthrough sits on top of it: a short
journey where the motion carries the argument (shelves empty, waste piles up, the product's journey breaks, the fix
replays it, the money stacks up, gates unlock). It is generated, not hand-made:

* every figure on screen is a ``Fact.display`` from the run's ``facts.json`` (the same registry the deck and the
  QA gates use), so the walkthrough can never disagree with the deck;
* a scene whose facts are missing is dropped, never invented;
* no model calls, no network, no CDN: one self-contained HTML file with the Geist font embedded.

A fixed disclaimer says the animation is illustrative and points to the full proposal for sources.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ..rfp import client_short
from ..state import RFP
from . import theme as T
from .html_renderer import _font_face
from .spec import DeckSpec

# Plain names for the value levers (the business case names are analyst-length).
_LEVER_NAMES = {
    "L1": "Less fresh waste",
    "L2": "Fewer empty shelves",
    "L3H": "Lower holding cost",
    "L4": "Store ordering time",
}


def _short(name: str) -> str:
    return re.split(r"\s[(\-–]", name, maxsplit=1)[0].strip()


def story_data(spec: DeckSpec, run_dir: Path) -> dict[str, Any]:
    """Everything the walkthrough shows, as display strings from the run's fact registry."""
    run_dir = Path(run_dir)
    facts = json.loads((run_dir / "facts.json").read_text())
    rfp = json.loads((run_dir / "rfp.json").read_text())
    bc_path = run_dir / "business_case.json"
    bc = json.loads(bc_path.read_text()) if bc_path.exists() else {}
    f = {k: v["display"] for k, v in facts.items() if not k.startswith(("ev.", "claim"))}

    kpis = []
    for k in rfp.get("kpis", []):
        short = k["id"].split("-", 1)[-1].lower()
        if f"kpi.{short}.today" not in f:
            continue
        kpis.append(
            {
                "name": k["name"],
                "today": f[f"kpi.{short}.today"],
                "target": f.get(f"kpi.{short}.target", ""),
                "range": f.get(f"real.{short}.range", ""),
                "verdict": f.get(f"real.{short}.verdict", ""),
                "better": k.get("better", "higher"),
                "t": k.get("today"),
                "g": k.get("target"),
            }
        )

    names = {lv["id"]: lv["name"] for lv in bc.get("levers", [])}
    levers = []
    for key, disp in f.items():
        m = re.fullmatch(r"lv\.(\w+)\.y3", key)
        if m:
            lid = m.group(1)
            val = facts[key].get("value") or 0
            levers.append(
                {"id": lid, "name": _LEVER_NAMES.get(lid) or _short(names.get(lid, lid)), "v": disp, "n": val}
            )
    levers.sort(key=lambda x: -x["n"])
    early = sorted((e.get("month") or 99) for e in bc.get("early_levers", []))

    profile = rfp.get("profile", {})
    first = spec.slides[0] if spec.slides else None
    return {
        "client": spec.client,
        "short": client_short(RFP.model_validate(rfp)),
        "title": first.title if first else spec.title,
        "takeaway": next(
            (e.data.get("text", "") for e in (first.elements if first else []) if e.role == "takeaway"), ""
        ),
        "sector": profile.get("sector", ""),
        "markets": profile.get("markets", []),
        "region": rfp.get("region", ""),
        "f": f,
        "kpis": kpis,
        "levers": levers,
        "first_month": early[0] if early and early[0] != 99 else None,
    }


def render_story(spec: DeckSpec, run_dir: Path, out: Path) -> Path:
    data = json.dumps(story_data(spec, run_dir), ensure_ascii=False).replace("</", "<\\/")
    css = (
        CSS.replace("__FONTFACE__", _font_face())
        .replace("__NAVY__", T.NAVY)
        .replace("__ACCENT__", T.ACCENT)
        .replace("__GOLD__", T.TITLE_ACCENT)
        .replace("__FONT__", T.HTML_FONT_STACK)
    )
    doc = (
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="generator" content="horizon-rfp-agents walkthrough renderer">'
        f"<title>{_esc(spec.client)} - walkthrough</title><style>{css}</style></head><body>"
        + BODY
        + f"<script>window.STORY={data};</script><script>{JS}</script></body></html>"
    )
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(doc, encoding="utf-8")
    return out


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


BODY = """
<div id="vp"><div id="stage">
  <div id="scene"></div>
  <div id="kicker"></div>
  <div id="caption" aria-live="polite"></div>
  <div id="disclaimer">Illustrative animation. Every figure comes from this run's business-case model and evidence pack;
  the full proposal has the sources.</div>
</div></div>
<div id="bar"><div id="dots"></div><span id="hint">Click or &rarr; next &middot; &larr; back &middot; P autoplay</span>
<button id="b-auto" aria-label="Autoplay">&#9654; Autoplay</button><a id="b-deck" href="deck.html">Full proposal &rarr;</a></div>
"""

CSS = r"""
__FONTFACE__
:root{--navy:#__NAVY__;--accent:#__ACCENT__;--gold:#__GOLD__;--red:#E5484D;--green:#30A46C;--ink:#E9EDF5;--mute:#9AA6BC;
  --ease:cubic-bezier(.16,1,.3,1);--spring:cubic-bezier(.34,1.56,.64,1)}
*{box-sizing:border-box}
html,body{margin:0;height:100%;background:#050a16;color:var(--ink);font-family:__FONT__;-webkit-font-smoothing:antialiased;overflow:hidden}
#vp{position:fixed;inset:0;display:flex;align-items:center;justify-content:center}
#stage{position:relative;width:1600px;height:900px;flex:none;border-radius:18px;overflow:hidden;
  background:radial-gradient(1100px 700px at 85% -10%,rgba(37,87,214,.35),transparent 60%),
  radial-gradient(900px 600px at -10% 110%,rgba(232,182,90,.14),transparent 60%),var(--navy);
  box-shadow:0 40px 120px rgba(0,0,0,.6),0 0 0 1px rgba(255,255,255,.05)}
#stage::before{content:"";position:absolute;inset:0;opacity:.05;pointer-events:none;
  background-image:linear-gradient(#fff 1px,transparent 1px),linear-gradient(90deg,#fff 1px,transparent 1px);background-size:64px 64px;
  -webkit-mask-image:radial-gradient(circle at 60% 40%,#000,transparent 75%);mask-image:radial-gradient(circle at 60% 40%,#000,transparent 75%)}
#scene{position:absolute;inset:0}
#kicker{position:absolute;left:80px;top:56px;font-size:18px;letter-spacing:.18em;text-transform:uppercase;color:var(--gold);font-weight:650;
  opacity:0;transform:translateY(-8px);transition:opacity .6s var(--ease),transform .6s var(--ease)}
#kicker.on{opacity:1;transform:none}
#caption{position:absolute;left:80px;right:80px;bottom:78px;font-size:33px;line-height:1.3;font-weight:520;letter-spacing:-.01em;min-height:86px;color:#fff}
#caption .w{display:inline-block;opacity:0;transform:translateY(10px);filter:blur(4px);transition:opacity .5s var(--ease),transform .6s var(--ease),filter .5s}
#caption.on .w{opacity:1;transform:none;filter:none}
#caption b{color:var(--gold);font-weight:700}
#disclaimer{position:absolute;left:80px;right:80px;bottom:26px;font-size:14px;color:var(--mute);opacity:.75}
#bar{position:fixed;left:0;right:0;bottom:0;display:flex;align-items:center;gap:14px;padding:10px 18px;font:13px system-ui,sans-serif;color:#9aa6bc;
  opacity:.35;transition:opacity .3s}
body:hover #bar{opacity:1}
#dots{display:flex;gap:6px}#dots i{width:22px;height:4px;border-radius:2px;background:rgba(255,255,255,.15);transition:background .3s}
#dots i.on{background:linear-gradient(90deg,var(--accent),var(--gold))}
#bar button,#bar a{margin-left:auto;background:rgba(255,255,255,.06);color:#fff;border:1px solid rgba(255,255,255,.15);border-radius:999px;padding:6px 14px;
  font:inherit;cursor:pointer;text-decoration:none}
#bar a{margin-left:0}
/* building blocks */
.ab{position:absolute}
.fade{opacity:0;transform:translateY(16px);transition:opacity .7s var(--ease),transform .8s var(--ease)}
.fade.in{opacity:1;transform:none}
.pop{opacity:0;transform:scale(.4);transition:opacity .4s ease,transform .6s var(--spring)}
.pop.in{opacity:1;transform:none}
.h1{font-size:76px;line-height:1.04;font-weight:780;letter-spacing:-.035em;color:#fff}
.h2{font-size:30px;color:var(--mute);font-weight:500}
.big{font-size:84px;font-weight:800;letter-spacing:-.04em;line-height:1;color:#fff;font-variant-numeric:tabular-nums}
.lbl{font-size:20px;color:var(--mute);margin-top:8px;font-weight:500}
.stat{position:absolute}
.stat.red .big{color:#FF6B6E}.stat.gold .big{color:var(--gold)}.stat.blue .big{color:#7FA4FF}.stat.green .big{color:#4CC38A}
.card{position:absolute;border-radius:18px;background:rgba(255,255,255,.04);border:1px solid rgba(255,255,255,.08);backdrop-filter:blur(6px)}
.chip{display:inline-block;border-radius:999px;padding:4px 12px;font-size:16px;font-weight:700;letter-spacing:.02em}
.chip.Realistic{background:rgba(48,164,108,.18);color:#4CC38A}.chip.Stretch{background:rgba(232,182,90,.18);color:var(--gold)}
.chip.Unrealistic{background:rgba(229,72,77,.18);color:#FF6B6E}
svg{position:absolute;overflow:visible}
svg text{font-family:inherit}
.prod{transition:transform 1.1s var(--ease),opacity .9s ease}
.walk{transition:transform 2.4s cubic-bezier(.45,0,.55,1)}
.instant *,.instant{transition:none!important;animation:none!important}
@keyframes bob{0%,100%{transform:translateY(0)}50%{transform:translateY(-6px)}}
@keyframes glow{0%,100%{filter:drop-shadow(0 0 0 rgba(127,164,255,0))}50%{filter:drop-shadow(0 0 22px rgba(127,164,255,.75))}}
@keyframes dash{to{stroke-dashoffset:-40}}
@keyframes travel{from{offset-distance:0%}to{offset-distance:100%}}
.flowline{stroke-dasharray:10 10;animation:dash 1.2s linear infinite}
@media (prefers-reduced-motion: reduce){*{transition-duration:.01s!important;animation:none!important}}
"""

JS = r"""
(function(){
'use strict';
var D=window.STORY, F=D.f, stage=document.getElementById('stage'), root=document.getElementById('scene');
var cap=document.getElementById('caption'), kick=document.getElementById('kicker'), dots=document.getElementById('dots');
var NS='http://www.w3.org/2000/svg';
function has(){for(var i=0;i<arguments.length;i++){if(!F[arguments[i]])return false;}return true;}
function el(tag,cls,html,style){var e=document.createElement(tag);if(cls)e.className=cls;if(html!=null)e.innerHTML=html;if(style)e.setAttribute('style',style);root.appendChild(e);return e;}
function sv(tag,attrs,parent){var e=document.createElementNS(NS,tag);for(var k in attrs)e.setAttribute(k,attrs[k]);(parent||root).appendChild(e);return e;}
function svg(x,y,w,h){return sv('svg',{style:'left:'+x+'px;top:'+y+'px',width:w,height:h,viewBox:'0 0 '+w+' '+h});}
function later(fn,ms){var t=setTimeout(fn,inst?0:ms);timers.push(t);}
function show(e,ms){later(function(){e.classList.add('in');},ms||0);}
function stat(x,y,val,label,tone){var s=el('div','stat fade '+(tone||''),'<div class="big">'+val+'</div><div class="lbl">'+label+'</div>','left:'+x+'px;top:'+y+'px');return s;}
function esc(s){return String(s).replace(/[&<>]/g,function(c){return{'&':'&amp;','<':'&lt;','>':'&gt;'}[c];});}
function joinList(a){return a.length<2?a.join(''):a.slice(0,-1).join(', ')+' and '+a[a.length-1];}
var timers=[], inst=false;

/* a shelf of products: returns the product nodes so scenes can empty or refill it */
var PCOL=['#7FA4FF','#E8B65A','#4CC38A','#FF8A65','#B69CFF','#5BC0EB'];
function shelf(x,y,w,rows,cols){
  var g=svg(x,y,w,rows*92+20), items=[];
  for(var r=0;r<rows;r++){
    sv('rect',{x:0,y:r*92+78,width:w,height:10,rx:3,fill:'#2A3A63'},g);
    for(var c=0;c<cols;c++){
      var px=14+c*((w-28)/cols), pw=(w-28)/cols-10;
      var p=sv('rect',{x:px,y:r*92+18,width:pw,height:60,rx:7,fill:PCOL[(r*3+c)%PCOL.length],class:'prod',opacity:.92},g);
      p.style.transformBox='fill-box';p.style.transformOrigin='50% 100%';items.push(p);
    }
  }
  sv('rect',{x:-6,y:0,width:6,height:rows*92+10,fill:'#2A3A63'},g);sv('rect',{x:w,y:0,width:6,height:rows*92+10,fill:'#2A3A63'},g);
  return {g:g,items:items};
}
function person(parent,x,y,col){
  var p=sv('g',{class:'walk'},parent);p.style.transform='translate('+x+'px,'+y+'px)';
  sv('circle',{cx:0,cy:0,r:16,fill:col||'#E9EDF5'},p);sv('rect',{x:-16,y:22,width:32,height:62,rx:14,fill:col||'#E9EDF5'},p);
  return p;
}
function journey(x,y,w,labels){
  var g=svg(x,y,w,200), n=labels.length, step=w/(n-1), nodes=[];
  var line=sv('line',{x1:0,y1:70,x2:w,y2:70,stroke:'rgba(255,255,255,.18)','stroke-width':4,class:'flowline'},g);
  labels.forEach(function(l,i){
    var gx=i*step, node=sv('g',{},g);
    sv('circle',{cx:gx,cy:70,r:42,fill:'#13244A',stroke:'rgba(255,255,255,.25)','stroke-width':2},node);
    var t=sv('text',{x:gx,y:146,'text-anchor':'middle','font-size':24,fill:'#E9EDF5','font-weight':600},node);t.textContent=l;
    var ic=sv('text',{x:gx,y:80,'text-anchor':'middle','font-size':30},node);ic.textContent=['🚚','🏭','🏬','🛒'][i]||'•';
    nodes.push({g:node,x:gx});
  });
  var dot=sv('circle',{cx:0,cy:0,r:11,fill:'#E8B65A'},g);
  dot.style.offsetPath="path('M0,70 L"+w+",70')";dot.style.animation=inst?'none':'travel 4.5s cubic-bezier(.45,0,.55,1) infinite';
  return {g:g,nodes:nodes,line:line,dot:dot};
}
function flag(x,y,text,tone){
  var f=el('div','pop','<span style="font-size:22px;margin-right:8px">'+(tone==='ok'?'✓':'!')+'</span>'+text,
    'position:absolute;left:'+x+'px;top:'+y+'px;padding:10px 16px;border-radius:12px;font-size:21px;font-weight:600;max-width:300px;'+
    (tone==='ok'?'background:rgba(48,164,108,.16);color:#4CC38A;border:1px solid rgba(76,195,138,.4)':'background:rgba(229,72,77,.14);color:#FF8A8C;border:1px solid rgba(255,107,110,.4)'));
  return f;
}

/* ------------------------------------------------------------------ scenes: each returns its beats */
var SCENES=[];
SCENES.push({kick:'',need:[],build:function(){
  var t=el('div','ab fade','<div class="h2" style="margin-bottom:22px">'+esc(D.client)+' &middot; a short walkthrough of our proposal</div>'+
    '<div class="h1">'+esc(D.title)+'</div>','left:80px;top:250px;width:1300px');
  var hint=el('div','ab fade','<span style="color:var(--gold)">&#9654;</span> Click, or press &rarr;, to walk through it','left:80px;top:620px;font-size:24px;color:var(--mute)');
  return [function(){show(t,100);show(hint,900);return '';}];
}});

SCENES.push({kick:'Where '+(D.short||'the client')+' is today',need:['rfp.stores','rfp.revenue'],build:function(){
  var g=svg(80,150,760,430), n=Math.min(+F['rfp.stores'].replace(/\D/g,'')||150,180), cols=15, dotsArr=[];
  for(var i=0;i<n;i++){var c=sv('rect',{x:(i%cols)*50,y:Math.floor(i/cols)*40,width:34,height:26,rx:6,fill:'#2557D6',opacity:0},g);c.style.transition='opacity .4s';dotsArr.push(c);}
  var s1=stat(960,170,F['rfp.revenue'],'revenue a year','gold'),s2=stat(960,330,F['rfp.stores'],'stores'+(F['rfp.dcs']?', '+F['rfp.dcs']+' distribution centres':'')),
      s3=stat(960,490,F['rfp.skus']||'',F['rfp.skus']?'products'+(F['rfp.suppliers']?' from '+F['rfp.suppliers']+' suppliers':''):'');
  var mk=D.markets&&D.markets.length?' across '+joinList(D.markets):'';
  return [function(){dotsArr.forEach(function(d,i){later(function(){d.setAttribute('opacity',.85);},i*9);});show(s1,600);
      return esc(D.client)+' runs <b>'+F['rfp.stores']+' stores</b>'+mk+'.';},
    function(){show(s2);show(s3,300);return 'A '+F['rfp.revenue']+' business'+(F['rfp.skus']?', selling '+F['rfp.skus']+' products':'')+'. Three things are eating its profit.';}];
}});

SCENES.push({kick:'Problem 1 · Empty shelves',need:['kpi.lost.today'],build:function(){
  var sh=shelf(120,170,640,3,6), floor=svg(0,500,1600,200);
  var shopper=person(floor,-60,30,'#E9EDF5'), bubble=el('div','pop','?','position:absolute;left:760px;top:430px;font-size:54px;font-weight:800;color:var(--gold)');
  var ram=el('div','ab pop','<span class="chip Stretch" style="font-size:20px">Peak demand: Ramadan &amp; Eid</span>','left:120px;top:120px');
  var s1=stat(900,200,F['kpi.lost.today'],'of sales lost a year to empty shelves','red');
  var s2=F['kpi.osa.today']?stat(900,380,F['kpi.osa.today'],'of products actually on the shelf when shoppers look'):null;
  return [function(){show(ram);sh.items.forEach(function(p,i){if(i%3!==1)later(function(){p.style.transform='translateY(-260px) scale(.6)';p.style.opacity=0;},500+i*110);});
      return 'When demand spikes, shelves run empty before the next delivery arrives.';},
    function(){later(function(){shopper.style.transform='translate(760px,30px)';},50);show(bubble,2300);
      later(function(){shopper.style.transform='translate(1700px,30px)';},3300);show(s1,2600);if(s2)show(s2,3000);
      return 'Shoppers find a gap and walk away. That costs <b>'+F['kpi.lost.today']+' a year</b> in lost sales.';}];
}});

SCENES.push({kick:'Problem 2 · Waste',need:['kpi.waste.today'],build:function(){
  var g=svg(140,160,700,460);
  sv('rect',{x:420,y:180,width:220,height:250,rx:16,fill:'#1A2B52',stroke:'rgba(255,107,110,.6)','stroke-width':3},g);
  var lab=sv('text',{x:530,y:460,'text-anchor':'middle','font-size':24,fill:'#FF8A8C','font-weight':700},g);lab.textContent='Expired';
  var fill=sv('rect',{x:424,y:426,width:212,height:0,rx:12,fill:'rgba(255,107,110,.45)'},g);fill.style.transition='all 4s var(--ease)';
  var items=[];for(var i=0;i<12;i++){var p=sv('rect',{x:(i%4)*80,y:40+Math.floor(i/4)*80,width:60,height:60,rx:8,fill:PCOL[i%PCOL.length],class:'prod'},g);items.push(p);}
  var s1=stat(960,220,F['kpi.waste.today'],'of food thrown away every year','red');
  return [function(){items.forEach(function(p,i){later(function(){p.style.transform='translate('+(450-(i%4)*80+(i%3)*30)+'px,'+(300-Math.floor(i/4)*80)+'px) rotate('+(i*23%60-30)+'deg) scale(.7)';p.style.opacity=.55;},900+i*260);});
      later(function(){fill.setAttribute('y',260);fill.setAttribute('height',166);},500);show(s1,1800);
      return 'Meanwhile, fresh stock ordered on guesswork passes its date in the back room: <b>'+F['kpi.waste.today']+' a year</b> goes in the bin.';}];
}});

SCENES.push({kick:'Problem 3 · Cash stuck in stock',need:['kpi.inv.today'],build:function(){
  var g=svg(120,140,700,480), boxes=[];
  for(var c=0;c<6;c++)for(var r=0;r<5;r++){var b=sv('rect',{x:c*108,y:420-(r+1)*82,width:96,height:74,rx:8,fill:'#2A3A63',stroke:'#3B5BA8','stroke-width':2,opacity:0,class:'prod'},g);b.style.transform='translateY(-120px)';boxes.push(b);}
  var s1=stat(960,200,F['kpi.inv.today'],'of cash tied up in stock','gold');
  var s2=F['br.inv_days']?stat(960,380,F['br.inv_days'],'of cover sitting in warehouses and stores'):null;
  return [function(){boxes.forEach(function(b,i){later(function(){b.setAttribute('opacity',1);b.style.transform='none';},i*70);});show(s1,1200);if(s2)show(s2,1700);
      return 'And because nobody trusts the numbers, everyone over-orders: <b>'+F['kpi.inv.today']+'</b> sits in stock'+(F['br.inv_days']?', about '+F['br.inv_days']+' of cover':'')+'.';}];
}});

SCENES.push({kick:'Why it happens',need:[],build:function(){
  var j=journey(180,250,1240,['Supplier','Distribution centre','Store','Shelf']);
  var f1=F['kpi.otd.today']?flag(110,110,'Suppliers on time only '+F['kpi.otd.today']):null;
  var f2=F['kpi.fa.today']?flag(520,410,'Forecasts right only '+F['kpi.fa.today']+' of the time'):null;
  var f3=flag(930,110,'Stock records say "in stock" when the shelf is empty');
  var f4=flag(1180,410,'Markdowns too late to save fresh food');
  return [function(){return 'Follow one product from the supplier to the shelf.';},
    function(){[f1,f2,f3,f4].forEach(function(f,i){if(f)show(f,i*500);});
      return 'It breaks at every step: late deliveries, weak forecasts, stock records nobody trusts, and markdowns that come too late.';}];
}});

SCENES.push({kick:'What we will do',need:[],build:function(){
  var j=journey(180,330,1240,['Supplier','Distribution centre','Store','Shelf']);
  var eng=el('div','pop','<div style="font-size:15px;letter-spacing:.16em;color:var(--mute);margin-bottom:6px">ONE PLANNING ENGINE</div>Forecast &rarr; order &rarr; markdown',
    'position:absolute;left:600px;top:120px;width:400px;text-align:center;padding:18px;border-radius:16px;font-size:26px;font-weight:700;'+
    'background:linear-gradient(135deg,rgba(37,87,214,.35),rgba(232,182,90,.18));border:1px solid rgba(127,164,255,.5);animation:glow 2.6s ease-in-out infinite');
  var steps=['1 · Fix the stock record','2 · Forecast each product, each store, each day','3 · Automate orders and markdowns, people can override'];
  var st=steps.map(function(s,i){return el('div','fade',s,'position:absolute;left:'+(180+i*420)+'px;top:560px;width:390px;font-size:22px;font-weight:600;color:#E9EDF5');});
  var oks=[flag(130,250,'On-time orders','ok'),flag(1300,250,'Shelf stays full','ok')];
  return [function(){show(eng,200);st.forEach(function(s,i){show(s,700+i*450);});
      return 'We fix the record first, then forecast every product in every store, then automate ordering with a human in control.';},
    function(){oks.forEach(function(o,i){show(o,i*400);});return 'The same journey, now planned from real demand: fewer gaps, less waste, less stock.';}];
}});

if(D.kpis&&D.kpis.length) SCENES.push({kick:'Honest about the targets',need:[],build:function(){
  var rows=D.kpis.slice(0,8), counts={};
  var rs=rows.map(function(k,i){counts[k.verdict]=(counts[k.verdict]||0)+1;
    return el('div','fade','<span style="width:380px;display:inline-block;color:#E9EDF5">'+esc(k.name)+'</span>'+
      '<span style="width:330px;display:inline-block;color:var(--mute)">asked: '+esc(k.today)+' &rarr; '+esc(k.target)+'</span>'+
      '<span class="v" style="width:320px;display:inline-block;opacity:0;transition:opacity .6s">evidence: <b style="color:#fff">'+esc(k.range)+'</b></span>'+
      '<span class="chip '+esc(k.verdict)+' v" style="opacity:0;transition:opacity .6s">'+esc(k.verdict)+'</span>',
      'position:absolute;left:120px;top:'+(140+i*62)+'px;font-size:24px;white-space:nowrap');});
  var parts=['Realistic','Stretch','Unrealistic'].filter(function(v){return counts[v];}).map(function(v){return counts[v]+' '+v.toLowerCase();});
  return [function(){rs.forEach(function(r,i){show(r,i*120);});return 'The client set eight targets. We checked each one against what similar retailers have actually achieved.';},
    function(){rs.forEach(function(r,i){later(function(){r.querySelectorAll('.v').forEach(function(v){v.style.opacity=1;});},i*260);});
      return 'Result: <b>'+joinList(parts)+'</b>. We commit to what the evidence supports, and let the pilot prove the rest.';}];
}});

if(D.levers&&D.levers.length&&has('bc.runrate_y3')) SCENES.push({kick:'The money',need:[],build:function(){
  var lv=D.levers.slice(0,4), tot=lv.reduce(function(a,l){return a+l.n;},0)||1, H=300, y=640, blocks=[];
  lv.forEach(function(l,i){var h=Math.max(36,H*l.n/tot);y-=h;
    blocks.push(el('div','pop','<b style="font-size:28px">'+esc(l.v)+'</b><span style="font-size:19px;margin-left:12px;opacity:.85">'+esc(l.name)+'</span>',
      'position:absolute;left:150px;top:'+y+'px;width:460px;height:'+(h-6)+'px;border-radius:12px;display:flex;align-items:center;padding:0 20px;'+
      'background:'+['linear-gradient(90deg,#2557D6,#3E6EEA)','linear-gradient(90deg,#1F4AB8,#2F5BEA)','linear-gradient(90deg,#35508F,#4566B0)','#3B4A6B'][i]+';color:#fff'));});
  var sum=stat(150,y-130,F['bc.runrate_y3'],'a year of recurring profit by year 3','blue');
  var cash=F['bc.wc_total']?stat(760,180,F['bc.wc_total'],'one-off cash freed from excess stock','gold'):null;
  var capW=600, cap=null;
  if(has('c.budget_cap','bc.cost_total')){
    var capv=parseFloat(F['c.budget_cap'].replace(/[^0-9.]/g,''))||8, cst=parseFloat(F['bc.cost_total'].replace(/[^0-9.]/g,''))||0;
    cap=el('div','fade','<div style="font-size:20px;color:var(--mute);margin-bottom:10px">Investment over 3 years vs the '+F['c.budget_cap']+' cap</div>'+
      '<div style="position:relative;height:46px;width:'+capW+'px;background:rgba(255,255,255,.06);border-radius:10px">'+
      '<div class="fillx" style="height:100%;width:0;border-radius:10px;background:linear-gradient(90deg,#2557D6,#E8B65A);transition:width 1.6s var(--ease)" data-w="'+(cst/capv*100)+'"></div>'+
      '<div style="position:absolute;right:-2px;top:-10px;bottom:-10px;border-right:4px solid #fff"></div></div>'+
      '<div style="font-size:26px;font-weight:700;margin-top:12px">'+F['bc.cost_total']+(F['bc.headroom']?' <span style="color:var(--mute);font-weight:500">('+F['bc.headroom']+' headroom)</span>':'')+'</div>',
      'position:absolute;left:760px;top:420px');}
  return [function(){blocks.forEach(function(b,i){show(b,i*450);});show(sum,blocks.length*450+200);
      return 'The fixes add up: <b>'+F['bc.runrate_y3']+' a year</b> of recurring profit by year three.';},
    function(){if(cash)show(cash);if(cap){show(cap,400);later(function(){var f=cap.querySelector('.fillx');f.style.width=f.dataset.w+'%';},700);}
      return (F['bc.wc_total']?'Plus <b>'+F['bc.wc_total']+'</b> of cash released from stock. ':'')+(F['bc.cost_total']?'All of it for '+F['bc.cost_total']+', inside the '+(F['c.budget_cap']||'')+' cap.':'');}];
}});

if(has('bc.g0_y1','bc.g1_total')) SCENES.push({kick:'A safe way to say yes',need:[],build:function(){
  var g=svg(140,300,1320,200);
  sv('line',{x1:0,y1:80,x2:1320,y2:80,stroke:'rgba(255,255,255,.15)','stroke-width':6,'stroke-linecap':'round'},g);
  var prog=sv('line',{x1:0,y1:80,x2:0,y2:80,stroke:'url(#gr)','stroke-width':6,'stroke-linecap':'round'},g);
  var defs=sv('defs',{},g),gr=sv('linearGradient',{id:'gr'},defs);sv('stop',{offset:'0','stop-color':'#2557D6'},gr);sv('stop',{offset:'1','stop-color':'#E8B65A'},gr);
  prog.style.transition='all 3s var(--ease)';
  var g0=el('div','pop','<div class="big" style="font-size:64px;color:var(--gold)">'+F['bc.g0_y1']+'</div><div class="lbl">approved now: fixes the record and pilots the engine</div>','position:absolute;left:120px;top:140px;width:420px');
  var pilot=el('div','fade','<div style="font-size:30px;font-weight:700">Pilot readout</div><div class="lbl">'+(D.first_month?'first benefit measured from month '+D.first_month:'benefit measured against control stores')+(F['c.months']?', readout inside '+F['c.months']+' months':'')+'</div>','position:absolute;left:620px;top:420px;width:420px');
  var lock=el('div','pop','<div style="font-size:64px;line-height:1" class="lk">🔒</div>','position:absolute;left:1360px;top:322px');
  var g1=el('div','fade','<div class="big" style="font-size:64px">'+F['bc.g1_total']+'</div><div class="lbl">released only if the pilot proves the benefit</div>','position:absolute;left:1080px;top:140px;width:440px;text-align:right');
  var ram=F['season.ramadan_2027.start']?el('div','fade','<span class="chip Stretch">Ramadan '+F['season.ramadan_2027.start']+'</span> planned around, not through','position:absolute;left:620px;top:560px;font-size:20px;color:var(--mute)'):null;
  return [function(){show(g0,200);return 'So we don\'t ask for everything up front. Approve <b>'+F['bc.g0_y1']+'</b> now.';},
    function(){later(function(){prog.setAttribute('x2',1220);},100);show(pilot,600);if(ram)show(ram,1200);show(lock,400);
      return 'The pilot runs in real stores against control stores, so the benefit is measured, not assumed.';},
    function(){later(function(){lock.querySelector('.lk').textContent='🔓';prog.setAttribute('x2',1320);},200);show(g1,600);
      return 'Only when it proves out do we release the next <b>'+F['bc.g1_total']+'</b>. If it doesn\'t, you stop with a fixed stock record and a working forecast.';}];
}});

SCENES.push({kick:'The decision',need:[],build:function(){
  var t=el('div','ab fade','<div class="h1" style="font-size:68px">'+esc(D.title)+'</div>','left:80px;top:220px;width:1350px');
  var b=el('div','ab fade','<a href="deck.html" style="display:inline-block;padding:16px 28px;border-radius:999px;background:linear-gradient(90deg,#2557D6,#3E6EEA);color:#fff;text-decoration:none;font-size:24px;font-weight:650">Open the full proposal &rarr;</a>'+
    '<span style="margin-left:24px;color:var(--mute);font-size:20px">every number, source, risk and assumption</span>','left:80px;top:520px');
  return [function(){show(t,100);show(b,800);return esc(D.takeaway||'');}];
}});

/* ------------------------------------------------------------------ player */
SCENES=SCENES.filter(function(s){return has.apply(null,s.need);});
var si=0, bi=0, beats=[], auto=null;
SCENES.forEach(function(){var i=document.createElement('i');dots.appendChild(i);});
function words(html){return html.replace(/(<b>.*?<\/b>|[^\s<]+)/g,'<span class="w">$1</span>');}
function setCap(html){cap.classList.remove('on');cap.innerHTML=words(html||'');
  var ws=cap.querySelectorAll('.w');ws.forEach(function(w,i){w.style.transitionDelay=(inst?0:i*28)+'ms';});
  requestAnimationFrame(function(){requestAnimationFrame(function(){cap.classList.add('on');});});}
function clear(){timers.forEach(clearTimeout);timers=[];root.innerHTML='';}
function enter(i,b){clear();si=i;var s=SCENES[i];kick.classList.remove('on');kick.textContent=s.kick;if(s.kick)requestAnimationFrame(function(){kick.classList.add('on');});
  beats=s.build();bi=0;var c='';
  if(b>0){inst=true;stage.classList.add('instant');for(var k=0;k<b;k++)c=beats[k]();inst=false;bi=b;
    requestAnimationFrame(function(){stage.classList.remove('instant');});}
  c=beats[bi]();setCap(c);
  [].forEach.call(dots.children,function(d,k){d.classList.toggle('on',k<=si);});location.hash=si+1;}
function next(){if(bi<beats.length-1){bi++;setCap(beats[bi]());}else if(si<SCENES.length-1){enter(si+1,0);}else{stopAuto();}}
function prev(){if(bi>0){enter(si,bi-1);}else if(si>0){enter(si-1,0);}}
function stopAuto(){if(auto){clearInterval(auto);auto=null;document.getElementById('b-auto').innerHTML='&#9654; Autoplay';}}
function toggleAuto(){if(auto){stopAuto();return;}auto=setInterval(next,6500);document.getElementById('b-auto').innerHTML='&#10073;&#10073; Pause';}
document.addEventListener('keydown',function(e){if(['ArrowRight',' ','PageDown','Enter'].indexOf(e.key)>=0){e.preventDefault();next();}
  else if(['ArrowLeft','PageUp','Backspace'].indexOf(e.key)>=0){e.preventDefault();prev();}
  else if(e.key==='p'||e.key==='P')toggleAuto();else if(e.key==='Home')enter(0,0);});
stage.addEventListener('click',function(e){if(e.target.closest('a'))return;next();});
document.getElementById('b-auto').onclick=function(e){e.stopPropagation();toggleAuto();};
function fit(){var s=Math.min(innerWidth/1600,(innerHeight-40)/900);stage.style.transform='scale('+s+')';}
addEventListener('resize',fit);fit();
var h=parseInt(location.hash.slice(1),10);enter(h>0&&h<=SCENES.length?h-1:0,0);
window.story={next:next,prev:prev,go:function(i){enter(i,0);},state:function(){return {scene:si+1,beat:bi+1,scenes:SCENES.length};}};
})();
"""
