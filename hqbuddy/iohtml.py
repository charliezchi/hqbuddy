"""IO Explorer views shared by offline snapshots and live device selection."""

import json


def render(data: dict, report: dict, direction: str | None) -> str:
    payload = json.dumps([data, report, direction, None], ensure_ascii=True).replace("<", r"\u003c")
    return _PAGE.replace("__PAYLOAD__", payload)


_PAGE = r"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>IO Explorer · HqBuddy</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f2f5f8;color:#172e42;font:14px/1.5 "Segoe UI",sans-serif}
header{background:#102c40;color:white;padding:21px 4%;display:flex;align-items:center;gap:24px;flex-wrap:wrap}
header b{font-size:21px;letter-spacing:-.5px}header small{color:#a9c4d4;margin-left:auto}
main{max-width:1520px;margin:auto;padding:20px 4%}nav,.filters,.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
nav{border-bottom:1px solid #cbd6df;margin-bottom:20px}button,input,select{font:inherit;color:inherit;padding:8px 12px;border:1px solid #cedae2;background:white;border-radius:6px}
button,select{cursor:pointer}button:hover{background:#e4f4f2}nav button{border:0;background:none;border-radius:0;font-weight:600;padding:10px 15px}
nav .on{color:#00766d;box-shadow:inset 0 -3px #008779}
label{display:grid;gap:4px;color:#49647a;font-size:12px;font-weight:600}select,input{font-size:14px;color:#163349;font-weight:400;min-width:112px}
.filters{align-items:end;margin-bottom:18px}section{background:white;border:1px solid #dde5eb;border-radius:10px;overflow:auto;padding:18px}
h2{font-size:21px;letter-spacing:-.4px;margin:0 0 8px}
p{color:#526d81;margin:6px 0 14px}table{width:100%;text-align:left;border-collapse:collapse}
td,th{border-bottom:1px solid #e5ecf1;padding:10px;vertical-align:top}th{color:#526c7f;font-size:12px;background:#f5f8fa}
code,.chip,.ball{font:14px Consolas,monospace}.chip{background:#eaf6f5;color:#006a63;border:0;margin:2px;padding:6px 9px}
.chip:hover{background:#c5ede7}.muted{background:#edf1f4;color:#677d90}.matrix{display:grid;gap:5px;width:max-content;margin:12px 0}
.ball{padding:0;width:42px;height:40px;font-size:12px;border-radius:12px}.yes,.matched{background:#c9efe4;color:#006457}.no{background:#ebeff3;color:#657b8c}
.unknown{background:#fff0c5;color:#805403}.mismatch{background:#ffe4df;color:#952f20}.active{outline:2px solid #1976cc}
.ball:disabled{background:#f7f9fa;color:#acb8c1;border-color:#edf1f4;cursor:default}
#bankLabel[hidden]{display:none}
#toast{position:fixed;bottom:18px;right:22px;background:#173b4c;color:white;padding:10px 18px;border-radius:7px}
#toast:empty{display:none}footer{margin-top:16px;color:#647b8d;font-size:12px}
@media(max-width:720px){header small{margin:0}td,th{padding:6px}}
.combo{position:relative}.combo input{width:182px;padding-right:26px}#pin{width:128px}.combo label{margin-bottom:4px}
.combo:after{content:"▾";position:absolute;right:10px;top:29px;pointer-events:none}
.choices{position:absolute;z-index:2;top:calc(100% + 4px);left:0;width:100%;max-height:270px;overflow:auto;background:white;padding:4px;border:1px solid #cedae2;border-radius:8px;box-shadow:0 8px 20px #102c4022}
.choices button{display:block;width:100%;border:0;text-align:left;font:13px Consolas,monospace}
.choices .focus{background:#d4f2ed;color:#00665e}
#pinCard{position:fixed;z-index:5;width:min(310px,calc(100vw - 28px));background:white;border:1px solid #4382ac;border-radius:12px;box-shadow:0 8px 28px #12334d30}
#pinCard:before{content:"";position:absolute;top:var(--ay);left:var(--ax);width:14px;height:14px;background:white;border:solid #4382ac;border-width:1px 0 0 1px;transform:translate(-50%,-50%) rotate(var(--angle))}
.cardBody{position:relative;overflow:auto;max-height:min(390px,58vh);padding:14px;background:white;border-radius:12px;overscroll-behavior:contain}
.cardBody h3{margin:0 0 7px;font-size:17px}
.cardBody p{margin:5px 0;font-size:13px;overflow-wrap:anywhere}
.cardBody .close{float:right;padding:0 7px;font-size:18px}
.cardBody .summary{padding:6px 8px;border-radius:5px;font-weight:600}
.cardBody summary{cursor:pointer;font-size:13px;color:#126866;margin-top:7px}
.cardBody .standards{max-height:118px;overflow:auto;margin:7px 0}
.cardBody .standards button{font:12px Consolas,monospace;padding:4px;margin:2px}
.cardBody .browse{width:100%;color:#00665e;background:#eaf6f5;margin-top:6px}
.packageGrid{overflow:auto;padding:5px;scroll-padding:10px}
.packageGrid .matrix{margin:0}
</style>
<header><b>IO Explorer</b><span id="part"></span><small id="build"></small></header>
<main><nav id="tabs"></nav>
<div class="filters" id="filters">
<label>Direction<select id="dir"></select></label><label id="bankLabel" hidden>Bank<select id="bank"></select></label><label>Bank voltage<select id="volts"></select></label>
<div class="combo"><label for="pin">Pin</label>
<input id="pin" role="combobox" aria-controls="pinList" aria-expanded="false" aria-autocomplete="list" autocomplete="off" placeholder="Any" type="search">
<div class="choices" id="pinList" role="listbox" hidden></div></div>
<div class="combo"><label for="standard">IO standard</label>
<input id="standard" role="combobox" aria-controls="standardList" aria-expanded="false" aria-autocomplete="list" autocomplete="off" placeholder="Find a standard" type="search">
<div class="choices" id="standardList" role="listbox" hidden></div></div>
<div class="combo"><label for="attr">Attribute</label>
<input id="attr" role="combobox" aria-controls="attrList" aria-expanded="false" aria-autocomplete="list" autocomplete="off" placeholder="All attributes" type="search">
<div class="choices" id="attrList" role="listbox" hidden></div></div>
<button id="reset">Reset</button></div>
<div id="view"></div><footer>HqBuddy · Offline snapshot. Pin matches use enumerated standards across the selected voltage or all queried voltages. Pairing, shared resources and routing are unchecked.</footer>
</main><div id="toast" role="status"></div>
<script>
"use strict";
const [snapshot,query,initial,live]=__PAYLOAD__;
const $=id=>document.getElementById(id), keys=Object.keys;
function add(parent,tag,text='',cls=''){
 const n=document.createElement(tag);n.textContent=text;n.className=cls;parent.append(n);return n;
}
function button(parent,text,fn,cls=''){const b=add(parent,'button',text,cls);b.onclick=fn;return b}
let selection={},anchor=null;
const card=add(document.body,'div');
card.id='pinCard';card.hidden=true;card.setAttribute('role','region');card.setAttribute('aria-label','Pin details');
function dismiss(){
 if(anchor)anchor.setAttribute('aria-expanded','false');
 anchor=null;card.hidden=true;card.replaceChildren();
}
function placeCard(){
 if(!anchor)return;
 const r=anchor.getBoundingClientRect(),clip=anchor.closest('.packageGrid').getBoundingClientRect();
 const w=document.documentElement.clientWidth,h=document.documentElement.clientHeight;
 const x=r.left+r.width/2,y=r.top+r.height/2;
 if(x<Math.max(0,clip.left)||x>Math.min(w,clip.right)||y<Math.max(0,clip.top)||y>Math.min(h,clip.bottom)){
  card.hidden=true;return;
 }
 card.hidden=false;
 const pad=14,gap=13,cw=card.offsetWidth,ch=card.offsetHeight;
 const left=r.left-pad-gap,right=w-r.right-pad-gap,below=h-r.bottom-gap-pad,above=r.top-gap-pad;
 const clamp=(v,min,max)=>Math.max(min,Math.min(v,max));
 let top=clamp(y-ch/2,pad,h-ch-pad),start=clamp(x-cw/2,pad,w-cw-pad),ax,ay,angle;
 if(Math.max(right,left)>=cw){
  const east=right>=left;
  start=east?r.right+gap:r.left-gap-cw;
  ax=east?0:cw-2;ay=clamp(y-top,16,ch-16);angle=east?-45:135;
 }else{
  const south=below>=above;
  const body=card.firstElementChild;
  body.style.maxHeight=Math.max(48,Math.min(390,h*0.58,Math.max(below,above)-2))+'px';
  top=south?r.bottom+gap:r.top-gap-card.offsetHeight;
  ax=clamp(x-start,16,cw-16);ay=south?0:card.offsetHeight-2;angle=south?45:225;
 }
 card.style.left=start+'px';card.style.top=top+'px';
 card.style.setProperty('--ax',ax+'px');card.style.setProperty('--ay',ay+'px');card.style.setProperty('--angle',angle+'deg');
}
window.addEventListener('scroll',e=>{if(!card.contains(e.target))placeCard()},true);
window.addEventListener('resize',()=>{if(anchor){card.firstElementChild.style.maxHeight='';placeCard()}});
document.addEventListener('pointerdown',e=>{if(anchor&&!card.contains(e.target)&&!anchor.contains(e.target))dismiss()});
document.addEventListener('keydown',e=>{if(anchor&&e.key==='Escape'){anchor.focus({preventScroll:true});dismiss()}});

function mount(data,report){
 dismiss();
function select(id,items,value){const el=$(id);el.replaceChildren();for(const s of items)el.add(new Option(s||'Any',s));el.value=items.includes(value)?value:items[0];el.onchange=draw}
const pins=keys(data.pins).sort((a,b)=>a.localeCompare(b,'en',{numeric:true}));
const bankOf=p=>data.pins[p].bank??'Unknown';
const banks=[...new Set(pins.map(bankOf))].sort((a,b)=>a.localeCompare(b,'en',{numeric:true}));
select('bank',['',...banks],'');
const volts=[...new Set([...Object.values(data.banks).flat(),...(report.vccio?[report.vccio]:[])])].sort((a,b)=>a-b);
const attributes=[...new Set(Object.values(data.attributes).flatMap(t=>Object.values(t).flatMap(keys)))];
$('part').textContent=data.device;$('build').textContent=data.build;
select('dir',keys(data.attributes),selection.dir||initial||'INOUT');select('volts',['',...volts],report.vccio);
let pin=report.pin||'',selectedAttr=attributes.includes(selection.attr)?selection.attr:report.attribute||'';
let compareAttr=attributes.includes(selection.compareAttr)?selection.compareAttr:selectedAttr||(attributes.includes('VREF')?'VREF':attributes[0]);
function combo(id,commit){
 const input=$(id),list=$(id+'List');
 let names=[],value='',empty='',buttons=[],active=0;
 function close(){
  list.hidden=true;input.value=value;input.setAttribute('aria-expanded','false');
  input.removeAttribute('aria-activedescendant');
 }
 function choose(name){
  value=name;close();input.blur();commit(name);draw();
 }
 function highlight(){
  buttons.forEach((b,i)=>{b.classList.toggle('focus',i===active);b.setAttribute('aria-selected',String(i===active))});
  const item=buttons[active];
  if(item){input.setAttribute('aria-activedescendant',item.id);item.scrollIntoView({block:'nearest'})}
  else input.removeAttribute('aria-activedescendant');
 }
 function open(text=''){
  const term=text.trim().toUpperCase();
  const matches=names.filter(name=>name.includes(term));
  if(!term&&empty)matches.unshift('');
  active=Math.max(0,matches.indexOf(term||value));
  list.replaceChildren();list.hidden=false;input.setAttribute('aria-expanded','true');
  buttons=matches.map((name,i)=>{
   const b=button(list,name||empty,()=>choose(name));
   b.id=id+'Opt'+i;b.tabIndex=-1;b.setAttribute('role','option');b.onmousedown=e=>e.preventDefault();return b;
  });
  if(!buttons.length)add(list,'p','No matches');
  highlight();
 }
 input.onfocus=()=>{dismiss();input.select();open()};
 input.onclick=()=>{if(list.hidden)open();if(input.value===value)input.select()};
 input.oninput=()=>{
  const term=input.value.trim().toUpperCase();
  const typed=input.value;
  if(!term&&empty){value='';commit('');draw()}
  if(term&&id==='attr'){
   const matches=names.filter(name=>name.includes(term));
   const match=names.includes(term)?term:matches.length===1?matches[0]:'';
   if(match&&match!==value){value=match;commit(match);draw();input.value=typed}
  }
  open(typed);
 };
 input.onblur=()=>{
  const term=input.value.trim().toUpperCase();
  if(!list.hidden&&names.includes(term)&&term!==value){value=term;commit(term);draw()}
  close();
 };
 input.onkeydown=e=>{
  if(e.key==='Escape'){e.preventDefault();close();input.select();return}
  if(e.key==='Enter'){e.preventDefault();if(!list.hidden)buttons[active]?.click();return}
  if(['ArrowDown','ArrowUp'].includes(e.key)){
   e.preventDefault();if(list.hidden){open();return}
   if(buttons.length){active=(active+(e.key==='ArrowDown'?1:-1)+buttons.length)%buttons.length;highlight()}
  }
 };
 return (items,current,any='')=>{
  names=items;value=current;empty=any;input.disabled=!items.length;
  input.placeholder=any||'Search';close();
 };
}
let revealPin=false;
const pinFilter=combo('pin',name=>{pin=name;revealPin=tab==='Package'&&!!name});
const stdFilter=combo('standard',name=>std=name);
const attrFilter=combo('attr',name=>{if(tab==='Compare')compareAttr=name;else selectedAttr=name});
let std=selection.std||report.standard||(data.attributes[$('dir').value].HSUL12?'HSUL12':keys(data.attributes[$('dir').value])[0]),tab=report.ports?'Project':report.attribute&&!report.standard?'Compare':
 report.directions&&Object.values(report.directions).some(r=>r.pins)?'Package':'Attributes';
if(!report.ports&&selection.tab&&selection.tab!=='Project')tab=selection.tab;
const tabs=['Attributes','Compare','Package'];if(report.ports)tabs.push('Project');
$('reset').onclick=()=>{pin=selectedAttr=$('bank').value=$('volts').value='';draw()};
function options(pin){
 const v=$('volts').value, loc=data.locations[$('dir').value]||{};
 if(!pin&&!v)return keys(data.attributes[$('dir').value]);
 const vs=v?[v]:volts, found=new Set();
 if(!vs.length||!pins.length)return null;
 for(const p of pin?[pin]:pins)for(const level of vs){
   const list=loc[p]?.[level];if(!list)return null;for(const s of list)found.add(s);
 }
 return [...found];
}
let timer;
function chips(parent,values){
 if(!values?.length){add(parent,'span','Unknown');return}
 for(const val of values)button(parent,val,async()=>{
  try{await navigator.clipboard.writeText(val);$('toast').textContent='Copied '+val}
  catch{window.prompt('Copy value',val)}
  clearTimeout(timer);timer=setTimeout(()=>$('toast').textContent='',1600)
 },'chip'+(['OFF','NA','NONE'].includes(val)?' muted':'')).title='Copy '+val;
}
function table(parent,labels){
 const t=add(parent,'table'),head=add(t,'tr');for(const label of labels)add(head,'th',label);return t;
}
function showPin(ball){
 dismiss();anchor=ball;ball.setAttribute('aria-expanded','true');
 const info=data.pins[pin],allowed=options(pin),volt=$('volts').value;
 const body=add(card,'div','','cardBody');
 const close=button(body,'×',()=>{ball.focus({preventScroll:true});dismiss()},'close');
 close.setAttribute('aria-label','Close pin details');
 add(body,'h3',pin+' · Bank '+bankOf(pin));
 add(body,'p',[info.tile,info.description?.replaceAll('|',' · ')].filter(Boolean).join(' / '));
 const vs=data.banks[bankOf(pin)];
 if(vs?.length)add(body,'p','Bank voltages: '+vs.join(', ')+' V');
 const matched=allowed?.includes(std);
 add(body,'p',std+' · '+$('dir').value+(volt?' · '+volt+' V':'')+' · '+(!allowed?'Unknown':matched?'Match':'Not enumerated'),'summary '+(!allowed?'unknown':matched?'yes':'no'));
 if(allowed?.length){
  const browse=name=>{
   std=name;tab='Attributes';selectedAttr='';draw();
   $('filters').scrollIntoView({block:'nearest'});
  };
  const details=add(body,'details');
  details.open=true;
  add(details,'summary',allowed.length+' available standard'+(allowed.length===1?'':'s'));
  const choices=add(details,'div','','standards');
  for(const name of allowed)button(choices,name,()=>browse(name));
  details.ontoggle=()=>{if(anchor===ball)placeCard()};
  if(matched)button(body,'View '+std+' attributes',()=>browse(std),'browse');
 }else add(body,'p',allowed?'No standards for the current filters.':'Pin filtering unavailable.');
 placeCard();
}
function packageView(root,bank,visible,scrollLeft){
 const box=add(root,'section');add(box,'h2','Package · '+std+(bank?' · Bank '+bank:''));
 const voltage=$('volts').value;
 if(bank&&voltage&&data.banks[bank]?.length&&!data.banks[bank].includes(voltage)){
  add(box,'p','Bank '+bank+' does not list '+voltage+' V. Available voltages: '+data.banks[bank].join(', ')+' V.','unknown');
 }
 const label=add(box,'p'), scroller=add(box,'div','','packageGrid'),grid=add(scroller,'div','','matrix');
 const coords=pins.map(p=>/^([A-Z]+)(\d+)$/.exec(p));
 const mapped=coords.every(Boolean)&&coords.length&&Math.max(...coords.map(c=>+c[2]))<=100;
 const rows=mapped?[...new Set(coords.map(c=>c[1]))].sort((a,b)=>a.length-b.length||a.localeCompare(b)):[];
 grid.style.gridTemplateColumns='repeat('+(mapped?Math.max(...coords.map(c=>+c[2])):12)+',42px)';
 let count=0,unknown=0;
 pins.forEach((p,i)=>{
  const info=data.pins[p],included=!bank||bankOf(p)===bank;
  const b=button(grid,p,()=>{
   if(anchor===b){dismiss();return}
   grid.querySelector('.active')?.classList.remove('active');
   pin=p;pinFilter(bank?pins.filter(n=>bankOf(n)===bank):pins,pin,'Any');
   b.classList.add('active');showPin(b);
  },'ball');
  b.setAttribute('aria-controls','pinCard');b.setAttribute('aria-expanded','false');
  b.disabled=!included;
  if(included){
   const list=options(p),ok=list?.includes(std);
   if(ok)count++;if(!list)unknown++;
   b.classList.add(!list?'unknown':ok?'yes':'no');
   if(pin===p)b.classList.add('active');
  }
  b.setAttribute('aria-label',p+' · Bank '+bankOf(p)+' · '+(info.description||''));
  if(mapped){b.style.gridColumn=coords[i][2];b.style.gridRow=rows.indexOf(coords[i][1])+1}
 });
 label.textContent=visible+' pins · '+count+' matches (green) · '+unknown+' unknown (amber) · '+(visible-count-unknown)+' not enumerated (gray). '+(mapped?'BGA coordinates, empty rows omitted.':'Pin list.');
 scroller.scrollLeft=scrollLeft;
 const active=grid.querySelector('.active');
 if(active&&revealPin){
  active.scrollIntoView({block:'nearest',inline:'nearest'});
  showPin(active);
 }
 revealPin=false;
}
function projectView(root){
 const box=add(root,'section');add(box,'h2','Project assignments');add(box,'p',report.scope);
 for(const w of report.warnings)add(box,'p',w);
 const t=table(box,['Port','Direction','Pin / Bank','Explicit attributes','Result','Details']);
 for(const item of report.ports){
  const tr=add(t,'tr');button(add(tr,'td'),item.port,()=>{
   $('dir').value=item.direction||'INOUT';pin=pins.includes(item.pin)?item.pin:'';$('volts').value=item.vccio||'';
   std=item.current.IO_TYPE||std;tab='Attributes';selectedAttr='';draw()
  });
  add(tr,'td',item.direction||'?');add(tr,'td',(item.pin||'-')+' / '+(item.bank||'?'));
  add(tr,'td',Object.entries(item.current).map(([k,v])=>k+'='+v).join(' '));
  add(tr,'td',item.status,item.status);add(tr,'td',[...item.issues,...item.unknown].join(' · '));
 }
}
function draw(){
 const scrollLeft=document.querySelector('.packageGrid')?.scrollLeft||0;
 const wasOpen=!!anchor;
 dismiss();
 if(wasOpen&&tab==='Package'&&pin)revealPin=true;
 selection={dir:$('dir').value,attr:selectedAttr,compareAttr,tab,std};
 const root=$('view');root.replaceChildren();$('tabs').replaceChildren();
 for(const name of tabs)button($('tabs'),name,()=>{
  if(name==='Compare'&&tab==='Attributes'&&selectedAttr)compareAttr=selectedAttr;
  if(name==='Package'&&pin)revealPin=true;
  tab=name;draw()
 },tab===name?'on':'');
 $('filters').style.display=tab==='Project'?'none':'flex';
 if(tab==='Project')return projectView(root);
 const dir=$('dir').value,tableData=data.attributes[dir],all=keys(tableData);
 $('bankLabel').hidden=tab!=='Package';
 const bank=tab==='Package'?$('bank').value:'';
 const visiblePins=bank?pins.filter(p=>bankOf(p)===bank):pins;
 if(pin&&!visiblePins.includes(pin)){pin='';revealPin=false}
 const opts=tab==='Package'?all:options(pin);
 const names=opts||[];
 pinFilter(visiblePins,pin,'Any');
 $('attr').parentElement.hidden=tab==='Package';
 $('standard').parentElement.hidden=tab==='Compare';
 if(tab==='Compare'){
  attrFilter(attributes,compareAttr);
 }else{
  if(names.length&&!names.includes(std)){
   add(root,'p',std+' is outside the current filter. Showing '+names[0]+'.');std=names[0];
  }
  selection.std=std;
  stdFilter(names,names.length?std:'');
  attrFilter(attributes,selectedAttr,'All attributes');
 }
 if(tab==='Package')return packageView(root,bank,visiblePins.length,scrollLeft);
 if(!opts){add(root,'section','Location or voltage filtering unavailable for this device. Reset to browse unfiltered standards.');return}
 if(!names.length){add(root,'section','No matching standards. Change the filters or reset.');return}
 const box=add(root,'section');
 if(tab==='Compare'){
  add(box,'h2',compareAttr+' · '+names.length+(names.length===1?' standard':' standards'));
  const t=table(box,['IO_TYPE','Available values']);
  for(const name of names){
   const tr=add(t,'tr');button(add(tr,'td'),name,()=>{std=name;tab='Attributes';selectedAttr=compareAttr;draw()});
   chips(add(tr,'td'),tableData[name]?.[compareAttr]);
  }return;
 }
 add(box,'h2',std+' attributes · '+dir);
 add(box,'p',(pin?pin+' / Bank '+(data.pins[pin]?.bank||'?')+' · ':'')+'Click a value to copy.');
 const t=table(box,['Attribute','Available values']),values=tableData[std]||{};
 for(const k of selectedAttr?[selectedAttr]:keys(values)){
  const tr=add(t,'tr');add(tr,'td',k);chips(add(tr,'td'),values[k])
 }
}
draw();
}
if(snapshot)mount(snapshot,query);
</script></html>"""


def live(catalog: dict, part: str | None, direction: str | None) -> str:
    settings = dict(catalog, initial=part)
    payload = json.dumps([None, None, direction, settings], ensure_ascii=True).replace(
        "<", r"\u003c"
    )
    return (
        _PAGE.replace("</style>", _STYLE + "</style>")
        .replace('<span id="part"></span>', _PICKER)
        .replace("Offline snapshot.", "Local session.")
        .replace("</script>", _LIVE + "</script>")
        .replace("__PAYLOAD__", payload)
    )


_STYLE = """
#picker{position:relative;color:#173b4c;flex:0 1 380px}
#change{width:100%;display:flex;justify-content:space-between;gap:16px;font-weight:600}
#menu{position:absolute;z-index:3;top:calc(100% + 6px);width:100%;box-shadow:0 10px 36px #173b4c33;padding:12px}
#find{width:100%}#choices{max-height:48vh;overflow:auto}
#choices button{display:flex;justify-content:space-between;align-items:center;width:100%;border:0;text-align:left;font-family:Consolas,monospace}
#choices button.focus{background:#def3ef}#choices small{color:#00766d;font:12px 'Segoe UI',sans-serif}
#choices h3{font-size:11px;letter-spacing:1px;color:#637a8b;margin:12px 8px 4px}
#note{padding:10px 4%;background:#e1f1f4;white-space:pre-wrap}
#note:empty{display:none}#note.error{background:#ffe4df;color:#952f20}
header button:disabled{opacity:.6;cursor:wait}#cancel{background:white;color:#163349;border:1px solid #98becd}#cancel:hover{background:#d4f2ed}
main[hidden]{display:none}
"""

_PICKER = """
<div id="picker">
<button id="change" aria-expanded="false" aria-controls="menu"><span id="part">Select a device</span><span>▼</span></button>
<section id="menu" hidden>
<input id="find" type="search" aria-label="Search devices" placeholder="Search part, family or package" autocomplete="off">
<div id="choices"></div>
</section>
</div>
<button id="cancel" hidden>Cancel</button>
"""

_LIVE = r"""
const main=document.querySelector('main'),note=document.createElement('div');
note.id='note';note.setAttribute('role','status');main.before(note);main.hidden=true;
$('build').textContent=live.build;
let busy=false,ended=false,index=0,items=[];
const parts=Object.keys(live.parts).sort((a,b)=>live.parts[a].family.localeCompare(live.parts[b].family)||a.localeCompare(b));
function message(text,error=false){note.textContent=text;note.className=error?'error':''}
function highlight(){
 items.forEach((b,i)=>b.classList.toggle('focus',i===index));
 items[index]?.scrollIntoView({block:'nearest'});
}
function filter(){
 const root=$('choices');root.replaceChildren();items=[];index=0;
 const words=$('find').value.toUpperCase().trim().split(/\s+/);
 let last=null;
 for(const part of parts){
  const {family,cached}=live.parts[part];
  const key=(family+part).replace(/[^A-Z0-9]/gi,'').toUpperCase();
  if(!words.every(w=>key.includes(w.replace(/[^A-Z0-9]/g,''))))continue;
  if(family!==last){add(root,'h3',family);last=family}
  const item=button(root,part,()=>loadDevice(part));
  if(cached)add(item,'small','Cached');
  items.push(item);
 }
 if(!items.length)add(root,'p','No matching devices');
 highlight()
}
function toggle(open){
 $('menu').hidden=!open;$('change').setAttribute('aria-expanded',String(open));
 if(open){$('find').value='';filter();$('find').focus()}
}
$('change').onclick=()=>toggle($('menu').hidden);
$('find').oninput=filter;
$('find').onkeydown=e=>{
 if(e.key==='Escape'){toggle(false);$('change').focus();return}
 if(e.key==='Enter'){e.preventDefault();items[index]?.click();return}
 if(items.length&&['ArrowDown','ArrowUp'].includes(e.key)){
  e.preventDefault();index=(index+(e.key==='ArrowDown'?1:-1)+items.length)%items.length;highlight()
 }
};
document.addEventListener('click',e=>{if(!$('picker').contains(e.target))toggle(false)});
async function post(path,id=''){
 const res=await fetch(path,{method:'POST',headers:id?{'X-IO-Request':id}:{}});

 const result=await res.json();
 if(!res.ok&&!result.canceled)throw Error(result.error||'Request failed');
 return result;
}
let job='';
$('cancel').onclick=async()=>{
 const id=job;if(!id)return;
 $('cancel').disabled=true;message('Canceling…');
 try{
  while(job===id){
   const result=await post('cancel/'+id);
   if(result.canceled)return;
   await new Promise(resolve=>setTimeout(resolve,100));
  }
 }catch(err){if(job===id){$('cancel').disabled=false;message(err.message,true)}}
};
async function loadDevice(part){
 if(busy||ended)return;
 toggle(false);busy=true;$('change').disabled=true;
 job=crypto.randomUUID();$('cancel').hidden=false;$('cancel').disabled=false;
 message((live.parts[part].cached?'Opening ':'Querying HqFpga for ')+part+' …');
 try{
  const result=await post('load/'+encodeURIComponent(part),job);
  if(ended)return;
  if(result.canceled){message('Load canceled.');if(main.hidden)toggle(true);return}
  main.hidden=false;
  mount(result.data,result.report);
  live.parts[part].cached=true;
  message(result.report.notice||'',Boolean(result.report.notice));
 }catch(err){message('Could not load '+part+'. '+err.message,true)}
 finally{job='';busy=false;$('cancel').hidden=true;$('change').disabled=ended}
}
function stop(){
 ended=true;clearInterval(timer);toggle(false);
 $('change').disabled=true;$('cancel').hidden=true;
 message('Session ended. Run hqbuddy -io -gui to reconnect.');
}
const timer=setInterval(()=>post('ping').catch(stop),10000);
window.addEventListener('pagehide',()=>{if(!ended)navigator.sendBeacon('close','')});
window.addEventListener('pageshow',e=>{if(e.persisted&&!ended)post('ping').catch(stop)});

if(live.initial)loadDevice(live.initial);
else toggle(true);
"""
