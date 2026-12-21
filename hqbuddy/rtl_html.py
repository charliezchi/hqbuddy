"""Standalone source hierarchy browser, independent of the optimized netlist."""

import json

from .rtl import BASES, display, number


def render(report):
    data = {"top": report["top"], "modules": {}}
    for name, source in report["modules"].items():
        module = {k: v for k, v in source.items() if k not in ("clocks", "domains")}
        module["clockPins"] = sorted(
            {
                pin
                for clk in source.get("clocks", [])
                for inst, pin, _ in clk["endpoints"]
                if not inst
            }
        )
        blocks = len(source.get("children", {})) + len(source.get("logic", {}))
        signals = len(source.get("links", []))
        if blocks > 64 or signals > 180:
            module.update(collapsed=True, logic={}, links=[])
        data["modules"][name] = module
    if report.get("resource_report"):
        resources = report["resource_report"]
        data["usage"] = {
            "source": resources.get("file", resources["source"]),
            "freshness": resources["freshness"],
            "rows": resources["rows"],
        }
    # Compute once per distinct raw value using the CLI parser, including wide vectors.
    values = {}
    for module in data["modules"].values():
        for raw in module["params"].values():
            if raw in values:
                continue
            parsed = number(raw)
            if parsed is None:
                continue
            row = {base.upper(): display(raw, base) for base in BASES}
            text = row["ASCII"]
            n, width = parsed
            size = (max(width, n.bit_length()) + 7) // 8
            if (
                n >= 0
                and width % 8 == 0
                and len(text) == size
                and size >= 3
                and any(c.isalpha() for c in text)
            ):
                row["auto"] = "ASCII"
            values[raw] = row
    if values:
        data["formats"] = values
    return PAGE.replace("__REPORT__", json.dumps(data).replace("<", "\\u003c"))


PAGE = r"""<!doctype html>
<html lang="en"><meta charset="utf-8"><title>Block Diagram · hqbuddy</title>
<style>
*{box-sizing:border-box}
body{margin:0;color:#203543;font:13px "Segoe UI","Microsoft Yahei",sans-serif;height:100vh;display:grid;grid-template-rows:34px 1fr 26px;min-width:1081px}
header,footer,nav{display:flex;align-items:center;gap:10px;padding:0 12px}
header{background:#253745;color:white}footer,nav{background:#edf0f3;border-block:1px solid #bac3ca}
main{display:grid;grid-template-columns:minmax(285px,23%) minmax(540px,1fr) minmax(256px,21%);min-height:0}
section{display:grid;grid-template-rows:38px 1fr;overflow:hidden;border-right:1px solid #aab8c2}
nav b{margin-right:auto}button,select,input{font:inherit;color:inherit;border:1px solid #bdc8d0;background:white;cursor:pointer;padding:3px 7px}
button:hover{background:#dfecf8}input[type=search]{cursor:text;width:94px}
article{overflow:auto}table{border-collapse:separate;border-spacing:0;width:100%;text-align:left}
td,th{border-bottom:1px solid #e1e7eb;border-right:1px solid #e1e7eb;padding:6px 10px}
th{background:#f4f6f8;position:sticky;top:0;font-weight:400;color:#536776}
td,code,footer{font:13px Consolas,monospace}
#tree td{white-space:nowrap;padding-block:2px}#tree tr{cursor:pointer}
#tree tr:hover{background:#edf5fa}#tree tr.active{background:#cde4f8}
#tree button{width:22px;padding:3px 0;border:0;background:none;color:#185584;font-weight:bold}
#tree button:disabled{color:#8998a4}
#info{padding:14px;overflow-wrap:anywhere;line-height:1.8}
#info code{display:block;line-height:1.7}#info small{color:#536776;font-size:12px}
#info table{table-layout:fixed;margin-top:14px;border:1px solid #dae1e5}
#info td:nth-child(2){text-align:right;white-space:pre-wrap}
#info td,#info th{padding:5px}
#info th:last-child{width:72px}
#info select{width:100%;padding:2px;font:12px Consolas,monospace}
footer{white-space:nowrap;overflow:auto}
#diagram{background:radial-gradient(#d6dfe6 .8px,transparent 1px) 0 0/16px 16px}
svg{width:100%;display:block;font:14px Consolas,monospace;color:#23415b}
svg g{cursor:pointer}svg text{fill:currentColor}svg rect{fill:#f8fbfe;stroke:#49657c;stroke-width:1.5}
svg line{stroke:#96aaba}svg path{fill:none;stroke:#557894;stroke-width:1.6}
svg .dim{opacity:.18}svg .lit path,svg g:hover path{stroke:#0063bd;stroke-width:3}
svg .logic polygon{fill:#fff6e4;stroke:#96702d}svg .ip rect{fill:#e3f3f0;stroke:#31786f}
svg .missing rect{stroke-dasharray:5 3}svg .chosen polygon,svg .logic:hover polygon,svg .chosen rect,svg g:hover rect{fill:#d2e9ff;stroke:#005da6;stroke-width:2.4}
#scope,details{display:block;padding:8px 10px;overflow-wrap:anywhere}
summary{cursor:pointer}
button:disabled{color:#87949f}nav{gap:5px;padding:0 6px;white-space:nowrap}
#tree td:first-child{max-width:300px}#tree td{overflow:hidden;text-overflow:ellipsis}
#center{display:flex;flex-direction:column;min-height:0;min-width:0}
#canvas{flex:1;background:white}#diagram{width:max-content;min-width:100%;min-height:100%}
#wire{color:#004a91;background:#e3f1ff;border-block:1px solid #92b5d5;padding:6px 10px;font:14px Consolas;overflow:auto;max-height:85px;overflow-wrap:anywhere}
svg .clock .trace{stroke:#9e590b;stroke-dasharray:6 4}
svg .lit .trace,svg g:hover .trace{stroke:#005bb6;stroke-width:3}
svg g .hit,svg g:hover .hit,svg .lit .hit{stroke:transparent;stroke-width:10}
.panels{min-height:0}.panels article{height:100%}#io{padding:8px}#io td{overflow-wrap:anywhere}#io table{table-layout:fixed}#io th:first-child{width:52%}
button.active{border-color:#6087a9;background:#d8ebfa}.atomic{margin:42px auto;padding:15px;border:1px solid #5c7286;background:white;width:340px}
.clk{color:#925211;font-weight:bold}
#locator{display:flex;align-items:center;gap:4px;padding-right:6px;border-bottom:1px solid #dae1e5}
#scope{flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#lookup{width:175px}#hits{font:12px Consolas;min-width:42px;text-align:center}
#res{padding:10px;overflow-wrap:anywhere}#res table{margin:10px 0;table-layout:fixed}
#res td,#res th{padding:5px}#res td:not(:first-child){text-align:right}
#res small{color:#546878}#res strong{color:#934607}
</style>
<header><b>Block Diagram</b> │ <span id="title"></span></header>
<main><section><nav><b>Design Hierarchy</b><input type="search" id="find" placeholder="Filter instances or modules"><button id="next">Expand one level</button><button id="fold">Collapse all</button></nav>
<article><table><thead><tr><th>Instance</th><th>Module</th></tr></thead><tbody id="tree"></tbody></table></article></section>
<section><nav><b>Module Diagram</b><button id="home">Top</button><button id="up">Parent</button>
<label><input type="checkbox" id="showClock" checked>Clock</label><button id="minus">−</button><button id="plus">+</button><button id="fit">Fit width</button></nav>
<div id="center"><div id="locator"><code id="scope"></code>
<input type="search" id="lookup" placeholder="Find module, logic, or signal in this level" aria-label="Search current diagram" title="Enter next match, Shift+Enter previous match, Esc clear">
<span id="hits" aria-live="polite"></span><button id="back" title="Previous match">↑</button><button id="forward" title="Next match">↓</button>
</div><div id="wire" hidden></div><article id="canvas"><div id="diagram"></div></article></div></section>
<section><nav><button id="paramsTab">Parameters / Cell Details</button><button id="ioTab">I/O</button><button id="resTab" hidden>Resources</button></nav>
<div class="panels"><article id="info"></article><article id="io" hidden></article><article id="res" hidden></article></div></section></main><footer id="path"></footer>
<script type="application/json" id="report">__REPORT__</script>
<script>
const $=id=>document.getElementById(id), R=JSON.parse($('report').textContent)
const esc=x=>String(x).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')
const lookup=n=>Object.hasOwn(R.modules,n)?R.modules[n]:null
const key=p=>JSON.stringify(p), expanded=new Set(['[]'])
const formats=new Map(), bases=['RAW','DEC','HEX','BIN','OCT','ASCII']
function format(s,b){return R.formats?.[s]?.[b]??s}

function tag(n){const kind=lookup(n)?.boundary?.kind;return kind?'['+kind+'] ':''}
function hasContent(n){
 const m=lookup(n)
 return m&&!m.boundary&&!m.collapsed&&(Object.keys(m.children).length||Object.keys(m.logic||{}).length)
}
let selected=[], limit=300, visible=[]
const usage=new Map()
for(const row of R.usage?.rows||[]){
 // Flattened names can collide. Never silently pick one of two records.
 usage.set(row.path,usage.has(row.path)?null:row)
}
$('resTab').hidden=!R.usage
function tab(id){
 for(const [key,button] of [['info','paramsTab'],['io','ioTab'],['res','resTab']]){
  $(key).hidden=id!==key
  $(button).classList.toggle('active',id===key)
 }
}
$('paramsTab').onclick=()=>tab('info')
$('ioTab').onclick=()=>tab('io')
$('resTab').onclick=()=>tab('res')
function resourcePanel(path,type){
 const target=[R.top,...path].join('.'), row=usage.get(target)
 let html='<code>'+esc(target)+'</code>'
 if(['stale','unknown'].includes(R.usage.freshness))html+='<p><strong>Report may be stale or of unknown freshness</strong></p>'
 if(!row||row.module.replace(/:\d+$/,'')!==type.replace(/:\d+$/,'')){
  html+='<p>No unique matching synthesis instance found.</p>'
 }else{
  html+='<table><tr><th>Resource</th><th>Incl. children</th><th>Self only</th></tr>'+Object.entries(row.resources).map(([k,n])=>
   '<tr><td>'+esc(k)+'</td><td>'+n+'</td><td>'+(row.self_resources[k]??'—')+'</td></tr>').join('')+'</table><small>— means the report did not provide it. Values including children cannot be summed across levels.</small>'
 }
 $('res').innerHTML=html+'<p><small>'+esc(R.usage.source)+'</small></p>'
 $('res').scrollTop=0
}
function select(path,type){
 selected=path
 $('path').textContent=[R.top,...path].join('.')
 let m=lookup(type), html='<code><b>'+esc(path.at(-1)||R.top)+'</b><br>'+esc(type)+'</code>'
 if(m){
  html+='<small>'+esc(m.file)+' : '+esc(m.line)+'</small>'
  if(m.boundary)html+='<p><b>'+esc(m.boundary.kind)+'</b> · '+esc(m.boundary.reason)+'</p>'
  let rows=Object.entries(m.params)
  html+=rows.length?'<table><tr><th>Name</th><th>Actual value</th><th>Format</th></tr>'+rows.map(([k,v],i)=>{
   const base=formats.get(key([...path,k]))||R.formats?.[v]?.auto||'RAW'
   const options=bases.map(b=>'<option'+(b===base?' selected':'')+'>'+b+'</option>').join('')
   return '<tr><td>'+esc(k)+'</td><td title="'+esc(v)+'">'+esc(format(v,base))+'</td><td><select data-param="'+i+'" aria-label="'+esc(k)+' display format">'+options+'</select></td></tr>'
  }).join('')+'</table>':'<p>This module has no exported parameters.</p>'
 }else html+='<p>No standalone module record; cannot retrieve parameters.</p>'
 $('info').innerHTML=html
 const pins=Object.entries(m?.ports||{}),clk=new Set(m?.clockPins||[])
 const parent=path.slice(0,-1).reduce((n,k)=>lookup(n).children[k],R.top)
 if(path.length)for(const l of lookup(parent)?.links||[]){
  if(l.roles.includes('clock'))for(const [inst,pin] of l.endpoints)if(inst===path.at(-1))clk.add(pin)
 }
 $('ioTab').disabled=false
 $('io').innerHTML='<code>'+esc(type)+'</code>'+(pins.length?'<table><tr><th>Port</th><th>Direction</th><th>Width</th></tr>'+pins.map(([k,[d,w]])=>'<tr><td>'+(clk.has(k)?'<span class="clk">CLK </span>':'')+esc(k)+'</td><td>'+esc(d)+'</td><td>'+w+'</td></tr>').join('')+'</table>':'<p>No exported ports.</p>')
 $('io').scrollTop=0
 $('resTab').disabled=false
 if(R.usage)resourcePanel(path,type)
 tab($('resTab').classList.contains('active')?'res':$('ioTab').classList.contains('active')?'io':'info')
}
function describeLogic(id,group){
 const title=group.line?'RTL · L'+group.line:'RTL · '+id.slice(4)
 const kinds=Object.entries(group.types).map(([k,n])=>[k.replace('HQ_$PRIM_DFF$','DFF').replace(/^HQ_/,'').replace(/_+$/,''),n])
 return [title,kinds.length===1?kinds[0][0]+(kinds[0][1]>1?' × '+kinds[0][1]:''):group.cells.length+' logic cells']
}
function showLogic(id,g){
 tab('info');$('ioTab').disabled=true;$('resTab').disabled=true
 const [title,sub]=describeLogic(id,g)
 $('path').textContent=[R.top,...scope,id].join('.')
 $('info').innerHTML='<code><b>'+esc(title)+'</b><br>'+esc(sub)+'</code><small>'+esc(g.file?g.file+' : '+g.line:'Source location not exported')+'</small>'+
 '<table><tr><th>Cell type</th><th>Count</th></tr>'+Object.entries(g.types).map(([k,v])=>'<tr><td>'+esc(k)+'</td><td>'+v+'</td></tr>').join('')+'</table>'+
 '<details><summary>Netlist cells</summary>'+g.cells.map(esc).join('<br>')+'</details>'
}
let scope=[]
function scopeType(){return scope.reduce((n,k)=>lookup(n).children[k],R.top)}
function navigate(p){
 scope=p
 for(let i=0;i<=p.length;i++)expanded.add(key(p.slice(0,i)))
 $('find').value=''
 select(p,scopeType());draw();diagram()
}
function diagram(){
 const type=scopeType(),m=lookup(type),logic=m.logic||{},links=m.links||[]
 $('scope').title=$('scope').textContent=[R.top,...scope].join('.')
 const search=$('lookup')
 search.value='';$('hits').textContent=''
 $('back').disabled=$('forward').disabled=true
 $('up').disabled=!scope.length
 $('wire').hidden=true
 $('canvas').scrollTo(0,0)
 const ids=[...Object.keys(m.children),...Object.keys(logic)]
 search.disabled=!!m.collapsed||!ids.length
 for(const id of ['fit','minus','plus'])$(id).disabled=m.collapsed||!ids.length
 if(m.collapsed||!ids.length){
  $('diagram').innerHTML='<div class="atomic"><b>'+esc(type)+'</b><p>'+(m.collapsed?'Current level exceeds the drawing limit; use -rtl tree to query child levels.':'This level has no internal modules to draw.')+'</p></div>'
  return
 }
 const nodes=ids.map((id,i)=>{
  const group=Object.hasOwn(logic,id)?logic[id]:null
  const n=m.children[id], child=lookup(n)
  const short=group?Object.entries(group.types).map(([t,count])=>{
   const op=t.includes('DFF')?'DFF':t.replace(/^HQ_(\$PRIM_)?/,'').replace(/\$$|_\d+$/g,'')
   return op+(count>1?' ×'+count:'')
  }).join(' + '):''
  return {id,i,n,group,child,short,rank:0,outs:[],ins:[],pins:[],w:group?Math.min(146,Math.max(64,short.length*9+24)):188,h:group?32:60}
 })
 const byId=new Map(nodes.map(v=>[v.id,v])),bundles=new Map()
 for(const l of links){
  let ends=[...new Set(l.endpoints.map(e=>e[0]))].filter(x=>byId.has(x))
  let drivers=[...new Set(l.endpoints.filter(([i,p,d])=>i?d==='output':d==='input').map(e=>e[0]))]
  const clock=l.roles.includes('clock')
  if(clock&&!$('showClock').checked)continue
  if(drivers.length===1&&drivers[0]===''){
   if(clock)for(let id of ends)byId.get(id).pins.push(l)
   continue
  }
  let directed=drivers.length===1&&byId.has(drivers[0])
  if(!directed&&ends.length!==2)continue
  let a=byId.get(directed?drivers[0]:ends[0])
  for(let id of ends){
   let b=byId.get(id)
   if(!a||a===b)continue
   let k=key([a.i,b.i,clock,directed])
   if(!bundles.has(k))bundles.set(k,{a,b,clock,directed,signals:[],weight:0})
   let edge=bundles.get(k)
   edge.signals.push(l);edge.weight+=l.bits.length
  }
 }
 // Rank wide data paths first. Feedback and clocks remain visible but do not set ranks.
 let edges=[...bundles.values()].sort((a,b)=>b.weight-a.weight)
 function reaches(v,target,seen=new Set()){
  if(v===target)return true
  if(seen.has(v))return false
  seen.add(v)
  return v.outs.some(next=>reaches(next,target,seen))
 }
 for(let e of edges){
  if(e.clock||!e.directed||reaches(e.b,e.a))continue
  e.a.outs.push(e.b);e.b.ins.push(e.a)
 }
 function depth(v){return v.depth??(v.depth=v.ins.length?1+Math.max(...v.ins.map(depth)):0)}
 const max=Math.max(...nodes.map(depth)),cols=[]
 for(let v of nodes){
  v.rank=Math.round(v.depth*Math.min(1,3/(max||1)))
  ;(cols[v.rank]??=[]).push(v)
 }
 const tallest=Math.max(...cols.map(c=>c.length))
 const height=Math.max(300,tallest*108+48),width=cols.length*284+32
 cols.forEach((col,j)=>{
  const avg=v=>v.ins.length?v.ins.reduce((s,n)=>s+(n.y||0),0)/v.ins.length:0
  col.sort((a,b)=>avg(a)-avg(b))
  col.forEach((v,i)=>{v.x=158+j*284;v.y=22+(Math.floor((tallest-col.length)/2)+i)*108+54})
 })
 const lanes=new Map()
 function slot(n){let k=lanes.get(n)||0;lanes.set(n,k+1);return (k%11-5)*5}
 const svg=['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 '+width+' '+height+'"><defs>']
 for(const [id,color] of [['data','#506c84'],['clk','#9e590b'],['sel','#005bb6']]){
  svg.push('<marker id="'+id+'" markerUnits="userSpaceOnUse" markerWidth="9" markerHeight="9" refX="9" refY="4.5" orient="auto"><polygon fill="'+color+'" points="0,0 9,4.5 0,9"/></marker>')
 }
 svg.push('</defs>')
 for(const n of nodes)for(const l of n.pins)edges.push({a:null,b:n,clock:true,directed:true,signals:[l]})
 const offsets=new Map()
 for(const e of edges){
  const right=!e.a||e.a.rank<=e.b.rank
  e.out=right?1:-1;e.in=e.a&&e.a.rank===e.b.rank?1:-e.out
  for(const [n,side,prop] of [[e.a,e.out,'y1'],[e.b,e.in,'y2']]){
   if(!n)continue
   let k=n.i+':'+side
   if(!offsets.has(k))offsets.set(k,[])
   offsets.get(k).push({n,e,prop})
  }
 }
 for(const list of offsets.values())list.forEach(({n,e,prop},i)=>e[prop]=n.y+(n.h-12)*((i+1)/(list.length+1)-.5))
 edges.forEach((e,i)=>{
  let {a,b,y1,y2}=e, x2=b.x+e.in*b.w/2,d
  if(!a)d='M'+(x2-26)+' '+y2+'h26'
  else{
   const x1=a.x+e.out*a.w/2, left=a.x+e.out*(140+slot(a.rank+(e.out>0?1:0)))
   d='M'+x1+' '+y1+'H'+left
   if(Math.abs(a.rank-b.rank)>1){
    const right=b.x+e.in*(140+slot(b.rank+(e.in>0?1:0)))
    const track=a.y+(y2>y1?1:-1)*(54+slot('row'+a.y)*.55)
    d+='V'+track+'H'+right
   }
   d+='V'+y2+'H'+x2
  }
  e.marker=e.directed?(e.clock?'clk':'data'):''
  svg.push('<g data-edge="'+i+'" class="'+(e.clock?'clock':'')+'"><title>'+esc(e.signals.map(l=>l.name).join(', '))+'</title><path class="hit" d="'+d+'"/><path class="trace" d="'+d+'" marker-end="'+(e.marker?'url(#'+e.marker+')':'none')+'"/></g>')
  if(!a)svg.push('<text x="'+(x2-28)+'" y="'+(y2+4)+'" text-anchor="end" style="fill:#96520b;font-size:11px">CLK</text>')
 })
 function txt(y,s,b=false){
  let short=s.length>22?s.slice(0,21)+'…':s
  return '<text x="0" y="'+y+'" text-anchor="middle" font-weight="'+(b?'bold':'normal')+'">'+esc(short)+'</text>'
 }
 for(let v of nodes){
  let {group,id,n,child,w,h}=v,x=w/2
  let cls=group?'logic':child?.boundary?'ip':''
  if(m.unmapped?.includes(id))cls+=' missing'
  let title=group?describeLogic(id,group).join(' · '):id+' · '+tag(n)+n
  svg.push('<g data-box="'+v.i+'" class="'+cls+'" transform="translate('+v.x+' '+v.y+')"><title>'+esc(title)+'</title>')
  if(group){
   let s=v.short.length>14?group.cells.length+' cells':v.short
   svg.push('<polygon points="'+[-x,0,-x+10,-16,x-10,-16,x,0,x-10,16,-x+10,16].join(' ')+'"/>'+txt(5,s,true))
  }else{
   svg.push('<rect x="-94" y="-30" width="188" height="60"/><line x1="-94" x2="94" y1="0" y2="0"/>'+txt(-10,(hasContent(n)?'+ ':'')+id,true)+txt(20,tag(n)+n))
  }
  svg.push('</g>')
 }
 $('diagram').innerHTML=svg.join('')+'</svg>'
 const paper=$('diagram').firstChild
 function zoom(scale){paper.style.width=Math.round(width*scale)+'px';paper.dataset.scale=scale}
 $('fit').onclick=()=>zoom(Math.min(1,($('canvas').clientWidth-18)/width))
 $('plus').onclick=()=>zoom(Math.min(2,+paper.dataset.scale*1.2))
 $('minus').onclick=()=>zoom(Math.max(.3,+paper.dataset.scale/1.2))
 $('fit').onclick()
 function focus(id,edge){
  paper.querySelectorAll('[data-box]').forEach((g,i)=>g.classList.toggle('chosen',edge?[edge.a,edge.b].includes(nodes[i]):nodes[i].id===id))
  paper.querySelectorAll('[data-edge]').forEach((g,i)=>{
   let e=edges[i],on=edge?e===edge:id!=null&&(e.a?.id===id||e.b.id===id)
   g.classList.toggle('lit',on)
   g.classList.toggle('dim',!on&&!!(id||edge))
   if(e.marker)g.querySelector('.trace').setAttribute('marker-end','url(#'+(on?'sel':e.marker)+')')
  })
  $('wire').hidden=!edge
  if(edge){
   $('wire').textContent=(edge.clock?'CLK · ':'')+edge.signals.map(l=>l.name+(l.bits.length>1?' ['+l.bits.length+' bit]':'')).join('  /  ')
   $('wire').scrollTop=0
  }
 }
 paper.querySelectorAll('[data-edge]').forEach((g,i)=>g.onclick=()=>focus(null,edges[i]))
 paper.querySelectorAll('[data-box]').forEach((g,i)=>{
  let {id,n,group}=nodes[i],p=[...scope,id]
  g.onclick=()=>{if(group)showLogic(id,group);else{select(p,n);draw()}focus(id);$('info').scrollTop=0}
  g.ondblclick=()=>{if(!group&&hasContent(n))navigate(p)}
 })
 paper.onclick=e=>{if(e.target===paper)focus(null,null)}
 const targets=[...paper.querySelectorAll('[data-box],[data-edge]')].map(g=>{
  const node=nodes[g.dataset.box]
  const names=node?[node.id,node.n,node.short,...Object.keys(node.group?.types||{})]
                  :edges[g.dataset.edge].signals.map(l=>l.name)
  return {g,names:names.filter(Boolean).map(s=>s.toLowerCase())}
 })
 let matches=[],pos=0
 function locate(step){
  const q=search.value.trim().toLowerCase()
  if(!step){
   matches=q?targets.filter(t=>t.names.some(s=>s.includes(q)))
     .sort((a,b)=>Number(b.names.includes(q))-Number(a.names.includes(q))):[]
   pos=0
  }else if(matches.length)pos=(pos+step+matches.length)%matches.length
  $('back').disabled=$('forward').disabled=matches.length<2
  $('hits').textContent=!q?'':matches.length?(pos+1)+'/'+matches.length:'No match'
  if(!matches.length){focus(null,null);return}
  const g=matches[pos].g
  if(g.hasAttribute('data-box'))focus(nodes[g.dataset.box].id)
  else focus(null,edges[g.dataset.edge])
  const box=g.getBoundingClientRect(),canvas=$('canvas'),frame=canvas.getBoundingClientRect()
  canvas.scrollBy(box.left+box.width/2-frame.left-frame.width/2,
                  box.top+box.height/2-frame.top-frame.height/2)
 }
 search.oninput=()=>locate(0)
 search.onkeydown=e=>{
  if(e.key==='Enter'){e.preventDefault();locate(e.shiftKey?-1:1)}
  if(e.key==='Escape'){e.preventDefault();search.value='';locate(0)}
 }
 $('back').onclick=()=>locate(-1)
 $('forward').onclick=()=>locate(1)
 focus(key(selected.slice(0,-1))===key(scope)?selected.at(-1):null,null)
}
$('home').onclick=()=>navigate([])
$('up').onclick=()=>navigate(scope.slice(0,-1))
$('showClock').onchange=diagram
function draw(){
 let query=$('find').value.trim().toLowerCase(),memo=new Map()
 function matches(type){
  if(memo.has(type))return memo.get(type)
  memo.set(type,false)
  let result=!lookup(type)?.collapsed&&Object.entries(lookup(type)?.children||{}).some(([k,v])=>hit(k,v)||matches(v))
  memo.set(type,result);return result
 }
 const hit=(k,v)=>(k+' '+v).toLowerCase().includes(query)
 visible=[]
 function add(path,type){
  let children=lookup(type)?.collapsed?[]:Object.entries(lookup(type)?.children||{})
  let open=expanded.has(key(path))||Boolean(query&&matches(type))
  visible.push({path,type,open,branch:children.length>0})
  if(open)for(let [k,v] of children){
   if(visible.length>limit)return
   if(!query||hit(k,v)||matches(v))add([...path,k],v)
  }
 }
 add([],R.top)
 $('tree').innerHTML=visible.slice(0,limit).map(({path,type,open,branch},i)=>
  '<tr data-i="'+i+'" class="'+(key(path)===key(selected)?'active':'')+'"><td style="padding-left:'+(6+path.length*18)+'px"><button '+(branch?'':'disabled')+'>'+(branch?(open?'−':'+'):'·')+'</button>'+esc(path.at(-1)||R.top)+'</td><td>'+esc(tag(type)+type)+'</td></tr>').join('')+
  (visible.length>limit?'<tr><td colspan="2"><button style="width:auto" id="more">Show more</button></td></tr>':'')
 if($('more'))$('more').onclick=()=>{limit+=300;draw()}
}
$('tree').onclick=e=>{
 let row=e.target.closest('tr[data-i]')
 if(!row)return
 let {path,type,open}=visible[row.dataset.i]
 if(e.target.tagName==='BUTTON'){
  if(open)expanded.delete(key(path));else expanded.add(key(path))
  $('find').value=''
 }
 let child=hasContent(type)&&e.target.tagName==='BUTTON'&&!open
 scope=child?path:path.slice(0,-1)
 select(path,type);draw();diagram()
}
$('fold').onclick=()=>{expanded.clear();$('find').value='';scope=[];select([],R.top);draw();diagram()}
$('next').onclick=()=>{for(let r of visible)if(r.branch)expanded.add(key(r.path));draw()}
$('find').oninput=()=>{limit=300;draw()}
$('info').onchange=e=>{
 const menu=e.target
 if(!menu.matches('select[data-param]'))return
 const row=menu.closest('tr'),value=row.cells[1]
 formats.set(key([...selected,row.cells[0].textContent]),menu.value)
 value.textContent=format(value.title,menu.value)
}
$('title').textContent=R.top
draw()
for(let depth=1;depth<=3;depth++){
 let room=26-visible.length
 for(let r of visible){
  if(!r.branch||r.open)continue
  let size=Object.keys(lookup(r.type).children).length
  if(size<=room){expanded.add(key(r.path));room-=size}
 }
 draw()
}

select([],R.top);draw();diagram()
</script></html>"""
