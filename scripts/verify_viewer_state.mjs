// Dependency-free state regression for the production viewer script.
// Synthetic DOM/API only; not a browser, CSS, actual server or security certification.
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const html = fs.readFileSync(new URL("../src/diamond_mcp/viewer/index.html", import.meta.url), "utf8");
const code = html.match(/<script>([\s\S]*?)<\/script>/)[1];
class Element {
  constructor(tag="div") { this.tagName=tag; this.children=[]; this.dataset={}; this.attributes={}; this.listeners={}; this._text=""; this.value=""; this.checked=false; this.disabled=false; this.hidden=false; this.style={}; this.files=[]; }
  append(...items) { this.children.push(...items); }
  prepend(item) { this.children.unshift(item); }
  replaceChildren(...items) { this.children=items; this._text=""; if(this.tagName==="select")this.value=items[0]?.value??""; }
  set textContent(v) { this._text=String(v); this.children=[]; }
  get textContent() { return this._text+this.children.map(n=>n.textContent).join(""); }
  get childElementCount() { return this.children.length; }
  get options() { return this.children; }
  get selectedOptions() { return this.children.filter(n=>n.value===this.value); }
  setAttribute(k,v) { this.attributes[k]=String(v); }
  addEventListener(k,fn) { this.listeners[k]=fn; }
  focus() {}
}
const elements = new Map();
for(const match of html.matchAll(/<(\w+)[^>]*\bid="([^"]+)"/g))elements.set(match[2],new Element(match[1]));
const $=id=>elements.get(id);
function walk(node){return [node,...node.children.flatMap(walk)]}
const nav=["architecture","lineage","evidence"].map(v=>{const e=new Element("button");e.dataset.view=v;return e});
const document={
  getElementById:$,createElement:tag=>new Element(tag),createElementNS:(_,tag)=>new Element(tag),
  querySelectorAll:sel=>sel==="nav button"?nav:[...elements.values()].flatMap(walk).filter(e=>Object.hasOwn(e.dataset,"snapshotAction"))
};
$("project").value="local";$("graphmode").value="overview";
for(const id of ["application","analysis"]){const opt=new Element("option");opt.value="";$(id).append(opt)}
let delayed, releaseDelayed, requestLog=[];
const fixture={
  applications:[{id:"a1",name:"Agreement"},{id:"a2",name:"No analysis"}],
  analyses:[{id:"j1",created_at:"2026-12-22T12:00:00",status:"PARTIAL"}],
  architecture:{level:"services",nodes:[{id:"svc",name:"Fixture service",kind:"service",counts:{TABLE:1},evidence:[{file:"schema.sql",line:1}]}],edges:[],total:1,limitations:["Static only"],mermaid:"flowchart LR",next_offset:null},
  suggestions:[{id:"s1",status:"PROPOSED",subject:"X17",meaning:"Renewal deadline",evidence_ids:["f1"]}],
  search:{summary:"Old-scope private synthetic evidence",limitations:[],findings:[{kind:"field",name:"Fixture old result",description:"Old scope",file:"schema.sql",line:1,id:"f1",retrieval:[{channel:"exact"}]}]}
};
const response=(data,status=200)=>({status,ok:status>=200&&status<300,json:async()=>data});
const fetch=async (path,opts)=>{
  const url=new URL(path,"http://fixture.test");const action=url.pathname.split("/").pop();requestLog.push({path,opts});
  if(opts.headers.Authorization==="Bearer denied")return response({error:"Access denied"},403);
  if(action==="analyses"&&url.searchParams.get("application")==="a2")return response([]);
  if(action==="search"&&delayed)return new Promise(resolve=>{releaseDelayed=()=>resolve(response(fixture.search))});
  return response(fixture[action]??[]);
};
const context=vm.createContext({document,fetch,AbortController,DOMException,URLSearchParams,File:class File{},console});
vm.runInContext(code,context);
async function settle(){for(let i=0;i<12;i++)await new Promise(resolve=>setImmediate(resolve))}
async function update(id,value){$(id).value=value;$(id).listeners.input?.();await settle()}
async function connect(token){await update("token",token);$("connect").onclick();await settle()}
async function select(id,value){$(id).value=value;$(id).onchange();await settle()}
assert.equal($("connect").disabled,true);
assert.equal($("search").disabled,true);
await connect("synthetic-authorized");
assert.equal($("application").children.length,3);
await select("application","a1");
assert.equal($("analysis").value,"j1");
assert.equal($("statusbar").dataset.tone,"warning");
assert.match($("scope-label").textContent,/Agreement.*PARTIAL/);
assert.match($("graphlist").textContent,/Fixture service/);
assert.match($("suggestions").textContent,/Renewal deadline/);
$("graphlist").children[0].children[0].onclick();
assert.match($("details").textContent,/schema.sql:1/);
$("query").value="deadline";$("excerpts").checked=true;
$("search").onclick();await settle();assert.match($("findings").textContent,/Old-scope private synthetic/);
$("sql").value="SELECT synthetic_old_scope";
delayed=true;$("search").onclick();await settle();assert.equal(typeof releaseDelayed,"function");
await select("application","a2");
assert.equal($("analysis").value,"");assert.equal($("search").disabled,true);
assert.equal($("query").value,"");assert.equal($("sql").value,"");assert.equal($("excerpts").checked,false);
assert.doesNotMatch($("graphlist").textContent,/Fixture service/);assert.doesNotMatch($("suggestions").textContent,/Renewal deadline/);
releaseDelayed();await settle();assert.doesNotMatch($("findings").textContent,/Old-scope private synthetic/);
await connect("denied");assert.match($("status").textContent,/Access denied/);assert.equal($("application").disabled,true);
assert.equal($("application").children.length,1);assert.equal($("scope-label").textContent,"No snapshot selected");
assert.ok(requestLog.every(({opts})=>opts.cache==="no-store"&&opts.credentials==="omit"&&opts.redirect==="error"));
console.log("PASS: production script synthetic DOM/API states; partial, keyboard-list selection, scope reset, stale response, denied reconnect and request policy");
