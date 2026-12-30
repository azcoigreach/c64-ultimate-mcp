// Execute the shipped handlers against a small in-memory DOM. No network or user files.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'), vm=require('node:vm');
const html=fs.readFileSync('inspector/index.html','utf8');
const script=html.split('<script>')[1].split('</script>')[0];
function fixture(extra={}){
  const ids=new Map();
  class Element {
    constructor(tag){this.tag=tag;this.children=[];this.attrs={};this.value='';this.scrollLeft=0}
    set id(id){this.nameId=id;ids.set(id,this)}
    get id(){return this.nameId}
    setAttribute(k,v){this.attrs[k]=v}
    append(...items){this.children.push(...items)}
    replaceChildren(...items){this.children=items}
    focus(){document.activeElement=this}
    click(){if(!this.disabled)return this.onclick?.()}
    key(key,ctrlKey=false){this.onkeydown({key,ctrlKey,preventDefault(){}})}
  }
  const document={createElement:t=>new Element(t),getElementById:id=>ids.get(id)};
  for(const [,tag,id] of html.split('<script>')[0].matchAll(/<(\w+)[^>]*?\bid="([^"]+)"/g))
    new Element(tag).id=id;
  const $=document.getElementById;
  $('encoding').value='ASCII';
  const ctx=vm.createContext({document, TextEncoder,TextDecoder,Uint8Array,URL,Blob,AbortController,
    setTimeout,clearTimeout,console,...extra});
  vm.runInContext(script,ctx);
  const jump=value=>{$('addr').value=value;return $('jump').onsubmit({preventDefault(){}})};
  async function load(id,name,bytes,read=()=>bytes.buffer){
    $(id).files=[{name,size:bytes.byteLength,arrayBuffer:read}];
    await $(id).onchange();
  }
  return {$,jump,load,document,run:code=>vm.runInContext(code,ctx)};
}
test('sample, map keyboard focus, page crossing, selected byte and CRC',()=>{
  const {$,document,run}=fixture();
  assert.equal($('mode').textContent,'Sample data');
  assert.equal($('map').children.filter(e=>e.tag==='button').length,256);
  assert.equal($('addr').value,'00FFFE');
  // Independent zlib.crc32 vectors for pages $00FF00 and $010000.
  assert.equal($('pageCrc').textContent,'Page CRC32  114BC870');
  $('next').click();assert.equal($('addr').value,'010000');
  assert.equal($('pageCrc').textContent,'Page CRC32  8261D053');
  $('prev').click();$('prev').click();assert.equal($('addr').value,'FFFFFF');
  assert.equal($('forward').disabled,true);
  $('b255').key('Home',true);assert.equal(document.activeElement,$('b0'));
  $('b0').key('ArrowDown');assert.equal(document.activeElement,$('b16'));
  $('dump').key('Home',true);$('dump').key('End');
  assert.equal($('addr').value,'0000FF');
  assert.equal(run("crc32(new TextEncoder().encode('123456789'))"),'CBF43926');
  assert.equal($('pageCrc').textContent,'Page CRC32  96A4FCDF');
});
test('file comparison, byte encodings, disabled banks and error retention',async()=>{
  const {$,load,jump}=fixture(),bytes=new Uint8Array(131072);
  bytes[65535]=92;bytes[65536]=255;
  await load('file','tiny.reu',bytes);
  assert.equal($('mode').textContent,'Local file');
  assert.equal($('b2').disabled,true);assert.equal($('b1').disabled,false);
  jump('00ffff');
  const values=$('detail').children.map(el=>el.children[1].textContent);
  assert.deepEqual(values.slice(0,6),['$00FFFF','$5C',92,'01011100','\\','£']);
  $('dump').key('ArrowRight');assert.equal($('addr').value,'010000');
  $('dump').key('PageUp');assert.equal($('addr').value,'00FF00');
  await load('ref','same.reu',bytes);
  assert.equal($('diffs').textContent,'Identical');
  await load('ref','other.reu',new Uint8Array(bytes.length));
  assert.equal($('diffs').textContent,'2 bytes');
  $('next').click();assert.match($('position').textContent,/Changed/);
  await load('ref','wrong.reu',new Uint8Array(262144));
  assert.match($('message').textContent,/same size/);
  assert.equal($('baseline').textContent,'other.reu');
  await load('file','bad.reu',bytes,()=>new ArrayBuffer(32768));
  assert.match($('message').textContent,/changed/);
  assert.equal($('filename').textContent,'tiny.reu');
  $('clear').click();assert.equal($('addr').value,'010000');
  jump('020000');assert.match($('message').textContent,/01FFFF/);
});
test('obsolete file reads cannot replace a newer source',async()=>{
  const {$,load}=fixture(),bytes=new Uint8Array(131072);
  let finish;
  const slow=load('file','older.reu',bytes,()=>new Promise(r=>{finish=r}));
  await load('file','latest.reu',bytes);
  finish(bytes.buffer);await slow;
  assert.equal($('filename').textContent,'latest.reu');
});
