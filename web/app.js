"use strict";
const $ = id => document.getElementById(id);
let data = null, csrf = "", busy = false, settingsDirty = false, settingsRevision = null, settingsKey = "";
let page = 0, editing = null, ruleRevision = null, activeView = "overview", serverOffset = 0;
const views = {overview:["Overview","Calendar connection and rule activity"],rules:["Rules & IoX nodes","Configure event matching and node status"],events:["Events","Inspect the complete calendar snapshot"],settings:["Settings","Calendar selection, polling, and web access"]};
// Stable event color IDs documented by Google, not calendar color IDs.
const eventColors = [
    ["default","Calendar default",null],["1","Lavender","#7986cb"],["2","Sage","#33b679"],
    ["3","Grape","#8e24aa"],["4","Flamingo","#e67c73"],["5","Banana","#f6bf26"],
    ["6","Tangerine","#f4511e"],["7","Peacock","#039be5"],["8","Graphite","#616161"],
    ["9","Blueberry","#3f51b5"],["10","Basil","#0b8043"],["11","Tomato","#d50000"]
];
// Google may omit names for its 24 built-in swatches. These names are
// just display fallbacks; IDs and available custom colors come from Google.
const extraColorNames = {
    "#ad1457":"Beetroot", "#d81b60":"Cherry Blossom", "#ef6c00":"Pumpkin",
    "#f09300":"Mango", "#e4c441":"Citron", "#c0ca33":"Avocado",
    "#7cb342":"Pistachio", "#009688":"Eucalyptus", "#4285f4":"Cobalt",
    "#b39ddb":"Wisteria", "#9e69af":"Amethyst", "#795548":"Cocoa", "#a79b8e":"Birch"
};
function colorOptions(calendarId=""){
    const choices=[...eventColors];
    const known=new Set(eventColors.map(c=>c[2]));
    const selected=new Set(data?.config?.calendar_ids||[]);
    for(const entry of data?.snapshot?.event_labels||[]){
        if(!selected.has(entry.calendar_id)||(calendarId&&entry.calendar_id!==calendarId))continue;
        for(const label of entry.labels||[]){
            if(!/^#[0-9a-f]{6}$/.test(label.color)||known.has(label.color))continue;
            known.add(label.color);
            choices.push(["rgb:"+label.color,label.name||extraColorNames[label.color]||"Custom "+label.color.toUpperCase(),label.color]);
        }
    }
    return choices;
}
function colorInfo(id, calendarId=""){
    const item=colorOptions(calendarId).find(c=>c[0]===id);
    if(item)return item;
    if(/^rgb:#[0-9a-f]{6}$/.test(id)){
        const rgb=id.slice(4);
        return [id,extraColorNames[rgb]||"Custom "+rgb.toUpperCase(),rgb];
    }
    return null;
}
function colorName(id,calendarId=""){return colorInfo(id,calendarId)?.[1]||"Color "+id;}
function colorDescription(event) {
    if(event.label_id){
        if(!event.assigned_color)return "Unknown assigned color";
        const legacy=eventColors.find(c=>c[2]===event.assigned_color);
        return event.label_name||legacy?.[1]||colorName("rgb:"+event.assigned_color,event.calendar_id);
    }
    if(!Object.hasOwn(event,"color_id"))return "Not available";
    return colorName(event.color_id||"default");
}
function ruleColorValue(){return $("rule-color-options").querySelector('input:checked')?.value||"";}
function colorEntry(id, defaultColor=null){
    const item=colorInfo(id,$("rule-calendar").value);
    if(!item)return el("span","Select an event color");
    const color=id==="default"?defaultColor:item[2];
    const label=coloredName({name:item[1],color});
    if(!color){label.prepend(el("span",null,"google-color default-color"));}
    return label;
}
function defaultRuleColor(){
    const selected=$("rule-calendar").value;
    const cid=selected||(data?.config.calendar_ids.length===1?data.config.calendar_ids[0]:null);
    return data?.calendars.find(c=>c.id===cid)?.color||null;
}
function initRuleColorPicker(selected){
    const holder=$("rule-color-options");holder.replaceChildren();
    $("rule-color-picker").open=false;
    const choices=colorOptions($("rule-calendar").value);
    if(selected&&!choices.some(c=>c[0]===selected)){
        const saved=colorInfo(selected);
        if(saved)choices.push(saved);
    }
    for(const [id] of choices){
        const input=el("input");input.type="radio";input.name="rule-color";input.value=id;input.checked=selected===id;
        const choice=el("label",null,"color-choice");
        const label=colorEntry(id,defaultRuleColor());label.classList.add("color-choice-label");
        add(choice,input,label);holder.append(choice);
        input.addEventListener("change",updateRuleField);
        // Pointer selection closes the list; keyboard users can still move
        // through choices with arrow keys using the native radio group.
        choice.addEventListener("click",e=>{
            if(e.detail>0){
                e.preventDefault();
                input.checked=true;updateRuleField();
                $("rule-color-picker").open=false;$("rule-color-summary").focus();
            }
        });
    }
}
function el(tag, value, className) {
    const node = document.createElement(tag);
    if (value !== undefined && value !== null) node.textContent = String(value);
    if (className) node.className = className;
    return node;
}
function add(parent, ...nodes) {parent.append(...nodes);return parent;}
function badge(text, type="off") {return el("span", text, "badge "+type);}
function coloredName(event, tag="span", cls="") {
    const title=el(tag,null,"colored-name "+cls);
    if(typeof event.color==="string"&&/^#[0-9a-f]{6}$/i.test(event.color)) {
        const swatch=el("span",null,"google-color");
        swatch.style.backgroundColor=event.color;
        swatch.title="Google Calendar color: "+event.color;
        swatch.setAttribute("aria-label",swatch.title);
        title.append(swatch);
    }
    title.append(el("span",event.title||event.name||"(Untitled)"));
    return title;
}
function button(text, cls, action) {const b=el("button",text,cls);b.type="button";b.addEventListener("click",action);return b;}
function dt(value) {if(!value)return "—";const d=new Date(value);return Number.isNaN(d.valueOf()) ? "—" : d.toLocaleString(undefined,{dateStyle:"medium",timeStyle:"short"});}
function notice(text, error=false) {$("notice").hidden=!text;$("notice").textContent=text;$("notice").className="notice"+(error?" error":"");}
function countdown(value) {
    if(!value)return "No upcoming event";
    const seconds=Math.max(0,Math.ceil((new Date(value).valueOf()-Date.now()-serverOffset)/1000));
    const d=Math.floor(seconds/86400), h=Math.floor(seconds%86400/3600), m=Math.floor(seconds%3600/60), s=seconds%60;
    return (d?d+"d ":"")+(h||d?h+"h ":"")+m+"m "+s+"s";
}
function clockElements() {document.querySelectorAll("[data-countdown]").forEach(n=>n.textContent=countdown(n.dataset.countdown));}
async function api(path, body) {
    const options=body===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":csrf},body:JSON.stringify(body)};
    const response=await fetch(path, options);
    if(response.status===401){location.replace("/");throw new Error("Sign in again.");}
    const payload=await response.json();
    if(!response.ok)throw new Error(payload.error||"Request failed");
    return payload;
}
async function load() {
    if(busy)return;
    busy=true;
    try {
        const next=await api("/api/status");
        data=next;csrf=next.csrf;serverOffset=new Date(next.server_time).valueOf()-Date.now();
        render();
    } catch(e){notice("Unable to retrieve plugin status: "+e.message,true);}
    finally{busy=false;}
}
async function saveConfig(config) {
    const result=await api("/api/config",config);
    data.config=result.config;
    settingsDirty=false;settingsKey="";
    notice("Saved. Waiting for a fresh calendar refresh.");
    render();
    await load();
}
function show(view) {
    activeView=view;
    document.querySelectorAll(".view").forEach(x=>x.hidden=x.id!==view);
    document.querySelectorAll(".nav").forEach(b=>b.classList.toggle("active",b.dataset.view===view));
    $("page-title").textContent=views[view][0];$("page-subtitle").textContent=views[view][1];
    if(data)render();
}
document.querySelectorAll("[data-view]").forEach(b=>b.addEventListener("click",()=>show(b.dataset.view)));
function eventKey(e){return JSON.stringify([e.calendar_id,e.id]);}
function ruleIndex() {
    const names=new Map(data.config.rules.filter(r=>r.enabled).map(r=>[r.id,r.name]));
    const result=new Map();
    for(const r of data.rules) {
        if(!names.has(r.id))continue;
        for(const e of r.matches){const k=eventKey(e);if(!result.has(k))result.set(k,[]);result.get(k).push(names.get(r.id));}
    }
    return result;
}
function syncDetail(label,value){$("sync-info").append(el("dt",label),el("dd",value));}
function renderOverview() {
    const snap=data.snapshot, selected=data.config.calendar_ids.length;
    const banner=$("health-banner");
    let title,description,type;
    if(data.valid){title="Calendar data is current";description="Enabled rule nodes are being updated from a complete Google snapshot.";type="good";}
    else if(data.error){title="Calendar data is not current";description=data.error+" — enabled rule nodes retain their last known status.";type="warn";}
    else if(!selected&&data.google_connected){title="Google Calendar connected";description="Select calendars in Settings to start fetching events.";type="";}
    else {title="Waiting for a complete calendar snapshot";description=data.refreshing?"Google refresh in progress.":"Select calendars or authorize Google from the plugin Overview page.";type="";}
    banner.className="health-banner "+type;banner.replaceChildren(el("strong",title),el("span",description));
    $("side-status").textContent=data.valid?"Current":data.google_connected?"Connected":"Not current";
    $("side-status").className="badge "+(data.valid?"good":"warn");
    $("metric-cal").textContent=selected+" / "+data.calendars.length;
    $("metric-event").textContent=snap?snap.events.length:"—";
    $("metric-match").textContent=snap?data.matched_count:"—";
    $("metric-active").textContent=data.valid?data.rules.filter(r=>r.enabled&&r.active).length:"—";
    const tile=$("next-tile");tile.replaceChildren();
    const next=data.rules.filter(r=>r.enabled&&r.next_event).sort((a,b)=>a.next_event.start.localeCompare(b.next_event.start))[0];
    if(next&&data.valid){const c=el("div",countdown(next.next_event.start),"countdown");c.dataset.countdown=next.next_event.start;
        add(tile,coloredName(next.next_event,"strong"),c,el("div",dt(next.next_event.start),"muted"),el("div",next.next_event.calendar,"muted"));}
    else add(tile,el("p",data.valid?"No upcoming matching events in this window.":"Countdown unavailable until a current snapshot is available.","muted"));
    $("sync-info").replaceChildren();syncDetail("Last attempt",dt(data.last_attempt));syncDetail("Last success",dt(data.last_success));syncDetail("Google refresh",data.refreshing?"In progress":data.google_connected?"Successful":"Not connected");
    syncDetail("IoX publication",data.node_error|| (Object.keys(data.node_status).length?"Reporting rules":"No rule nodes reported yet"));
    syncDetail("Refresh interval",data.config.poll_seconds+" seconds");syncDetail("Lookahead",data.config.lookahead_days+" days");
    if(data.cache_error)syncDetail("Cache",data.cache_error);
    const counts=new Map((snap?.counts||[]).map(c=>[c.id,c]));
    const body=$("calendar-breakdown");body.replaceChildren();
    for(const cal of data.calendars){const count=counts.get(cal.id);const tr=el("tr");add(tr,add(el("td"),coloredName(cal,"strong"),el("div",cal.hidden?"Hidden calendar":cal.primary?"Primary calendar":"","muted")),el("td",cal.access),
        el("td",count?count.count:data.config.calendar_ids.includes(cal.id)?"Pending":"Not selected"),el("td",count?count.pages:"—"));body.append(tr);}
    if(!data.calendars.length)body.append(add(el("tr"),Object.assign(el("td","No calendars discovered yet.","empty"),{colSpan:4})));
    const history=$("history");history.replaceChildren();
    if(!data.history.length)history.append(el("p","No diagnostic entries yet.","muted"));
    for(const item of data.history)add(history,add(el("div",null,"history-item"),el("span",dt(item.time),"muted"),el("span",item.message)));
}
function renderRules() {
    const root=$("rule-list");root.replaceChildren();
    if(!data.config.rules.length){root.append(add(el("article",null,"panel"),el("h2","No rules yet"),el("p","Add a rule to monitor a calendar event name and create an IoX status node.","muted")));return;}
    const results=new Map(data.rules.map(r=>[r.id,r]));
    const calNames=new Map(data.calendars.map(c=>[c.id,c.name]));
    for(const rule of data.config.rules){
        const r=results.get(rule.id), node=data.node_status[rule.id], valid=data.valid&&rule.enabled&&!!node&&Number(node.GV1)===1;
        const status=!rule.enabled?["Disabled","off"]:data.node_error?["IoX publication error","bad"]:!valid?
            [node&&Number(node.ST)?"Stale · last active":"Data unavailable","warn"]:Number(node.ST)?["Active","good"]:
            r?.next_event?["Upcoming","info"]:["Inactive","off"];
        const card=el("article",null,"panel rule-card state-"+status[1]);const left=el("div");
        const labels=el("div",null,"badges");
        labels.append(badge(...status));
        labels.append(badge(data.node_error?"IoX error":node?"IoX status reported":"Node pending",data.node_error?"bad":node?"off":"warn"));
        const criterion=rule.field==="color"?"Event color is "+colorName(rule.query,rule.calendar_id):rule.field+" "+rule.match+" “"+rule.query+"”";
        add(left,labels,el("h2",rule.name),el("p",criterion,"muted"),el("p",rule.calendar_id?calNames.get(rule.calendar_id)||rule.calendar_id:"All selected calendars","muted"),el("code",rule.id));
        const right=el("div",null,"rule-next");
        if(r&&valid){add(right,el("span",r.count+" matched in fetched window","muted"));
            if(r.next_event){let c=el("strong",countdown(r.next_event.start));c.dataset.countdown=r.next_event.start;add(right,c,coloredName(r.next_event),el("div",dt(r.next_event.start),"muted"),el("div","IoX countdown: "+node.GV4+" min","muted"));}
            else add(right,el("strong","No upcoming event"),el("span","IoX countdown: −1","muted"));
            if(r.active_events.length) add(right,el("div",r.active_events.length+" event(s) in progress","muted"));
        }else if(r&&!rule.enabled&&data.valid){
            add(right,el("span","Preview · "+r.count+" matching events","muted"));
            if(r.next_event){add(right,coloredName(r.next_event,"strong"),el("div",dt(r.next_event.start),"muted"));}
            else add(right,el("strong","No upcoming matching event"));
        }else if(node){add(right,el("strong",rule.enabled?"Last reported value":"Disabled"),el("span","Countdown: "+node.GV4+" min","muted"));}
        else add(right,el("span","Waiting for node registration","muted"));
        const actions=el("div",null,"actions");
        add(actions,button("Edit","secondary",()=>openRule(rule)),button("Delete","danger",async()=>{
            if(!confirm("Delete “"+rule.name+"” and its IoX node? Existing IoX programs that reference this node may break."))return;
            try{await saveConfig({...data.config,rules:data.config.rules.filter(x=>x.id!==rule.id)});}catch(e){notice(e.message,true);}
        }));
        add(card,left,right,actions);root.append(card);
    }
}
const PAGE_SIZE=50;
function opt(value,label){let o=el("option",label);o.value=value;return o;}
function eventCalendarOptions(){
    const select=$("event-calendar"),prev=select.value;
    select.replaceChildren(opt("","All selected calendars"));
    for(const c of data.snapshot?.counts||[]){const cal=data.snapshot.calendars.find(x=>x.id===c.id);select.append(opt(c.id,cal?.name||c.id));}
    select.value=Array.from(select.options).some(o=>o.value===prev)?prev:"";
}
function renderEvents(){
    const snapshot=data.snapshot;
    eventCalendarOptions();
    const all=snapshot?.events||[], index=ruleIndex(), search=$("event-search").value.toLowerCase(), cid=$("event-calendar").value, match=$("event-matched").value;
    const filtered=all.filter(e=>(!cid||e.calendar_id===cid)&&(!search||[e.title,e.location,e.description,e.calendar].some(x=>x.toLowerCase().includes(search)))&&(!match||(match==="yes")===index.has(eventKey(e))));
    $("event-total").textContent=filtered.length+" / "+all.length;
    $("event-window").textContent=snapshot?(data.valid?"":"Cached · ")+dt(snapshot.window_start)+" – "+dt(snapshot.window_end):"No snapshot";
    page=Math.max(0,Math.min(page,Math.ceil(filtered.length/PAGE_SIZE)-1));
    const body=$("event-rows");body.replaceChildren();
    for(const e of filtered.slice(page*PAGE_SIZE,(page+1)*PAGE_SIZE)){
        const ruleNames=index.get(eventKey(e))||[];
        const now=Date.now()+serverOffset, start=Date.parse(e.start), end=Date.parse(e.end);
        const status=!data.valid?["Stale data","warn"]:end<=now&&start<=now?["Ended","off"]:
            start<=now?["In progress","good"]:ruleNames.length?["Upcoming match","info"]:["Upcoming · unmatched","off"];
        const td=el("td");td.append(coloredName(e,"div","event-title"),badge(...status));
        if(e.location)td.append(el("div",e.location,"muted"));
        const details=el("details");add(details,el("summary","Details"),el("div","Color: "+colorDescription(e)+"\nEvent ID: "+e.id+"\n"+(e.description||""),"event-detail"));td.append(details);
        const matches=el("td");for(const name of ruleNames)matches.append(badge(name,"info"));
        if(!matches.children.length)matches.textContent="—";
        body.append(add(el("tr",null,"state-"+status[1]),td,el("td",e.calendar),el("td",dt(e.start)+(e.all_day?" (all day)": "")),el("td",dt(e.end)),matches));
    }
    if(!filtered.length)body.append(add(el("tr"),Object.assign(el("td","No events match this view.","empty"),{colSpan:5})));
    $("page-info").textContent=filtered.length?((page*PAGE_SIZE+1)+"–"+Math.min((page+1)*PAGE_SIZE,filtered.length)+" of "+filtered.length):"0 events";
    $("prev-page").disabled=page===0;$("next-page").disabled=(page+1)*PAGE_SIZE>=filtered.length;
}
function renderSettings(){
    $("auth-info").textContent=data.google_connected?"Google Calendar API connection successful.":data.error||"Waiting for Google authorization.";
    const key=JSON.stringify([data.config.revision,data.calendars]);
    if(settingsDirty||key===settingsKey)return;
    settingsKey=key;settingsRevision=data.config.revision;
    $("poll-seconds").value=data.config.poll_seconds;$("lookahead-days").value=data.config.lookahead_days;
    const holder=$("calendar-select");holder.replaceChildren();
    const selected=new Set(data.config.calendar_ids);
    const calendars=[...data.calendars];for(const id of selected){if(!calendars.some(c=>c.id===id))calendars.push({id,name:id,readable:false,access:"Missing"});}
    for(const c of calendars){
        const input=el("input");input.type="checkbox";input.value=c.id;input.checked=selected.has(c.id);input.disabled=!c.readable&&!input.checked;
        const label=add(el("label"),input,coloredName(c));
        add(holder,add(el("div",null,"calendar-option"),label,badge(c.readable?c.access:"Unavailable",c.readable?"off":"warn")));
    }
    if(!calendars.length)holder.append(el("p","No calendars discovered yet. Authenticate and refresh.","muted"));
}
function render(){
    renderOverview();
    if(activeView==="rules")renderRules();
    if(activeView==="events")renderEvents();
    if(activeView==="settings")renderSettings();
    $("refresh").disabled=data.refreshing;
    $("refresh").textContent=data.refreshing?"Refreshing…":"Refresh now";
}
function openRule(rule){
    if(!data)return;
    editing=rule?.id||"";ruleRevision=data.config.revision;
    $("rule-dialog-title").textContent=rule?"Edit rule":"Add rule";
    $("rule-name").value=rule?.name||"";$("rule-field").value=rule?.field||"title";$("rule-match").value=rule?.match||"contains";$("rule-query").value=rule?.field==="color"?"":rule?.query||"";$("rule-enabled").checked=rule ? rule.enabled === true : true;
    const select=$("rule-calendar");select.replaceChildren(opt("","All selected calendars"));
    for(const id of data.config.calendar_ids){select.append(opt(id,data.calendars.find(c=>c.id===id)?.name||id));}
    if(rule?.calendar_id&&!Array.from(select.options).some(o=>o.value===rule.calendar_id))select.append(opt(rule.calendar_id,"Unavailable: "+rule.calendar_id));
    select.value=rule?.calendar_id||"";
    initRuleColorPicker(rule?.field==="color"?rule.query:"");
    $("rule-error").textContent="";updateRuleField();$("rule-dialog").showModal();
}
function updateRuleField(){
    const isColor=$("rule-field").value==="color";
    $("rule-match-wrap").hidden=isColor;
    $("rule-query-wrap").hidden=isColor;
    $("rule-text-hint").hidden=isColor;
    $("rule-match").disabled=isColor;
    $("rule-query").disabled=isColor;
    $("rule-color-wrap").hidden=!isColor;
    const choices=$("rule-color-options");
    for(const input of choices.querySelectorAll("input")) input.disabled=!isColor;
    const id=ruleColorValue();
    $("rule-color-current").replaceChildren(colorEntry(id,defaultRuleColor()));
    const defaultChoice=choices.querySelector('input[value="default"]')?.parentElement;
    if(defaultChoice){
        const label=colorEntry("default",defaultRuleColor());label.classList.add("color-choice-label");
        defaultChoice.querySelector(".color-choice-label").replaceWith(label);
    }
}
$("rule-field").addEventListener("change",updateRuleField);
$("rule-calendar").addEventListener("change",()=>{
    initRuleColorPicker(ruleColorValue());updateRuleField();
});
$("add-rule").addEventListener("click",()=>openRule());
for(const id of ["close-dialog","cancel-rule"])$(id).addEventListener("click",()=>$("rule-dialog").close());
$("rule-form").addEventListener("submit",async e=>{
    e.preventDefault();const b=e.target.querySelector("button[type=submit]");b.disabled=true;
    const color=$("rule-field").value==="color";
    if(color&&!ruleColorValue()){
        $("rule-error").textContent="Select an event color.";
        $("rule-color-picker").open=true;$("rule-color-options").querySelector("input")?.focus();b.disabled=false;return;
    }
    const rule={id:editing,name:$("rule-name").value,calendar_id:$("rule-calendar").value,field:$("rule-field").value,match:color?"exact":$("rule-match").value,query:color?ruleColorValue():$("rule-query").value,enabled:$("rule-enabled").checked};
    try{let rules=editing?data.config.rules.map(x=>x.id===editing?rule:x):[...data.config.rules,rule];
        await saveConfig({...data.config,revision:ruleRevision,rules});$("rule-dialog").close();}
    catch(err){$("rule-error").textContent=err.message;}finally{b.disabled=false;}
});
$("settings-form").addEventListener("change",()=>settingsDirty=true);
$("settings-form").addEventListener("input",()=>settingsDirty=true);
$("settings-form").addEventListener("submit",async e=>{
    e.preventDefault();if(!data)return;
    const calendar_ids=Array.from($("calendar-select").querySelectorAll("input:checked")).map(x=>x.value);
    try{await saveConfig({...data.config,revision:settingsRevision,calendar_ids,poll_seconds:Number($("poll-seconds").value),lookahead_days:Number($("lookahead-days").value)});}
    catch(err){notice(err.message,true);}
});
$("refresh").addEventListener("click",async()=>{try{await api("/api/refresh",{});notice("Refresh requested.");await load();}catch(e){notice(e.message,true);}});
$("logout").addEventListener("click",async()=>{try{await api("/api/logout",{});location.replace("/");}catch(e){notice(e.message,true);}});
$("password-form").addEventListener("submit",async e=>{e.preventDefault();try{await api("/api/password",{current:$("current-password").value,new:$("new-password").value});location.replace("/");}catch(err){notice(err.message,true);}});
for(const id of ["event-search","event-calendar","event-matched"])$(id).addEventListener(id==="event-search"?"input":"change",()=>{page=0;renderEvents();});
$("prev-page").addEventListener("click",()=>{page--;renderEvents();});$("next-page").addEventListener("click",()=>{page++;renderEvents();});
load();setInterval(load,10000);setInterval(clockElements,1000);
