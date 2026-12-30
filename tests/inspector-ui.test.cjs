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
    removeAttribute(k){delete this.attrs[k]}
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
function capture(changes={}){
  return {ok:true,json:async()=>({source:'reader',connected:true,capacity_bytes:131072,
    address:'000000',length:256,data:'00'.repeat(256),crc32:'0D968558',
    captured_at:new Date().toISOString(),...changes})};
}
test('live page validated against source, address, capacity, timestamp, CRC and length',async()=>{
  let reply=capture();
  const {$,run}=fixture({fetch:async()=>reply});
  await run('connectReader()');
  assert.equal($('mode').textContent,'Hardware');
  assert.equal($('b2').disabled,true);
  assert.match($('pageCrc').textContent,/0D968558/);
  for(const fault of [{data:'00'},{source:'image'},{address:'000100'},{capacity_bytes:12},
      {captured_at:new Date(0).toISOString()},{crc32:'BADBAD00'},{connected:false}]){
    reply=capture(fault);
    await $('refresh').click();
    assert.equal($('pageCrc').textContent,'');
    assert.equal($('dump').className,'empty');
    assert.match($('capture').textContent,/Disconnected/);
  }
  reply=capture();await $('refresh').click();
  run('expirePage()');
  assert.match($('capture').textContent,/expired/);
  assert.equal($('pageCrc').textContent,'');
  $('disconnect').click();
  assert.equal($('mode').textContent,'Sample data');
});
test('cancel and source switch discard delayed captures',async()=>{
  let finish,signal;
  const {$,run}=fixture({fetch:(url,opts)=>new Promise(r=>{signal=opts.signal;finish=r})});
  const read=run('connectReader()');
  $('cancelRead').click();assert.equal(signal.aborted,true);
  finish(capture());await read;
  assert.equal($('pageCrc').textContent,'');
  assert.match($('capture').textContent,/Cancelled/);
  const refresh=$('refresh').click();
  $('sample').click();assert.equal(signal.aborted,true);
  finish(capture());await refresh;
  assert.equal($('mode').textContent,'Sample data');
  assert.equal($('addr').value,'00FFFE');
});

test('named regions, cross-bank searches, export and accessible comparison states',async()=>{
  const {$,load,jump,run}=fixture();
  assert.match($('regionStatus').textContent,/Sector header · allocated · Changed/);
  const bytes=new Uint8Array(131072);
  bytes.set(new TextEncoder().encode('ABABA'),65534);
  await load('file','episode.reu',bytes);
  assert.match($('regionStatus').textContent,/Allocation unknown · Unverified/);
  const map={capacity_bytes:bytes.length,regions:[{address:'FFFE',length:5,name:'Lines',state:'reserved'}]};
  $('mapFile').files=[{size:100,text:async()=>JSON.stringify(map)}];
  await $('mapFile').onchange();
  $('regionJump').value='0';$('visitRegion').click();
  assert.equal($('addr').value,'00FFFE');
  assert.match($('regionStatus').textContent,/Lines · reserved/);
  for(const [mode,query] of [['hex','41 42 41'],['text','ABA']]){
    $('findType').value=mode;$('pattern').value=query;$('scope').value='0';
    $('searchPane').onsubmit({preventDefault(){}});
    assert.match($('hits').textContent,/1 \/ 2/);
    $('nextHit').click();assert.equal($('addr').value,'010000');
    $('lastHit').click();assert.equal($('addr').value,'00FFFE');
  }
  assert.deepEqual([...run("exportBytes('fffe','5').bytes")],[65,66,65,66,65]);
  assert.throws(()=>run("exportBytes('1ffff','2')"));
  assert.throws(()=>run("readRegions({capacity_bytes:131072,regions:[{address:'0',length:1,name:'A',state:'free'},{address:'0',length:1,name:'B',state:'reserved'}]},131072)"),/overlap/);
  await load('ref','expected.reu',bytes);
  jump('010001');assert.match($('regionStatus').textContent,/Lines · reserved · Verified/);
  assert.equal(run("searchBytes(new Uint8Array(160),[0,0],0,160).hits.length"),128);
});
test('bookmark persistence, removal and source isolation',async()=>{
  const store=new Map(),extra={localStorage:{getItem:k=>store.get(k),setItem:(k,v)=>store.set(k,v)}};
  const first=fixture(extra);
  first.jump('FFFFFF');first.$('markName').value='Top';
  first.$('bookmarksPane').onsubmit({preventDefault(){}});
  const {$,load}=fixture(extra);
  $('visit').click();assert.equal($('addr').value,'FFFFFF');
  await load('file','small.reu',new Uint8Array(131072));
  assert.equal($('visit').disabled,true);
  $('sample').click();$('forget').click();
  assert.equal(fixture(extra).$('visit').disabled,true);
});
test('sprite preview uses MSB first, skips padding and hides incomplete frames',()=>{
  const {$,run,jump}=fixture();
  const drawn=[];
  $('pixels').getContext=()=>({fillRect:(...coords)=>drawn.push(coords)});
  $('format').value='sprite';
  jump('030000');$('showPreview').click();
  assert.equal($('pixels').width,24);
  assert.equal($('pixels').height,21);
  assert.ok(drawn.length>1);
  assert.deepEqual([...run('pixelsFor([129,64])')],[1,0,0,0,0,0,0,1,0,1,0,0,0,0,0,0]);
  $('nextFrame').click();assert.equal($('addr').value,'030040');
  $('format').value='char';$('format').onchange();
  assert.equal($('pixels').width,8);
  jump('FFFFFF');assert.equal($('pixels').hidden,true);
});
test('unsampled and expired ranges cannot be searched or exported',async()=>{
  const {$,run}=fixture({fetch:async()=>capture()});
  await run('connectReader()');
  assert.throws(()=>run("exportBytes('ff','2')"));
  $('pattern').value='00';$('findType').value='hex';
  $('searchPane').onsubmit({preventDefault(){}});
  assert.match($('hits').textContent,/128 of 256/);
  run('expirePage()');
  assert.equal($('hits').textContent,'');
  assert.throws(()=>run("exportBytes('00','1')"));
  $('searchPane').onsubmit({preventDefault(){}});
  assert.match($('message').textContent,/Capture/);
});
test('live preview controls cannot request another page or use expired bytes',async()=>{
  let reads=0;
  const {$,run,jump}=fixture({fetch:async url=>{
    reads++;
    return capture({address:url.split('/').pop()});
  }});
  await run('connectReader()');
  await run('go(0x100)');
  $('pixels').getContext=()=>({fillRect(){}});
  $('format').value='sprite';$('showPreview').click();
  assert.equal($('prevFrame').disabled,true);
  $('prevFrame').click();
  assert.equal($('nextFrame').disabled,false);
  $('nextFrame').click();assert.equal($('addr').value,'000140');
  jump('0001C0');assert.equal($('nextFrame').disabled,true);
  $('nextFrame').click();
  $('format').value='char';$('format').onchange();
  jump('0001F1');assert.equal($('nextFrame').disabled,true);
  jump('0001F0');assert.equal($('nextFrame').disabled,false);
  run('staleAt=Date.now()-1');
  $('nextFrame').click();
  assert.equal($('addr').value,'0001F0');
  assert.equal($('pixels').hidden,true);
  assert.equal($('prevFrame').disabled,true);
  assert.equal($('nextFrame').disabled,true);
  assert.equal(reads,2);
  $('disconnect').click();
});
test('replay steps to the first bad byte without issuing device commands',async()=>{
  const {$,run}=fixture();
  const event={sequence:1,source:'assembly',jiffy:0,c64:'C100',direction:'Compare',
    address:'00FFFE',length:3,verification:'passed'};
  const log={format:'DMT1',source:'assembly',saturated:false,dropped:2,events:[
    event,{...event,sequence:2,verification:'failed',mismatch:'010000'}]};
  $('traceFile').files=[{size:512,text:async()=>JSON.stringify(log)}];
  await $('traceFile').onchange();
  $('nextFailure').click();
  assert.equal($('addr').value,'010000');
  assert.match($('traceInfo').textContent,/2 dropped/);
  $('prevEvent').click();assert.equal($('addr').value,'00FFFE');
  log.events[1].mismatch='020000';
  assert.throws(()=>run('setTrace('+JSON.stringify(log)+')'),/Malformed/);
});
test('bounded watch streams changes and gaps separately from captured bytes',async()=>{
  const id='a'.repeat(32),calls=[];
  let n=0;
  const {$,run}=fixture({fetch:async url=>{
    calls.push(url);
    if(url.includes('/api/page/'))return capture();
    if(url.includes('/start/'))return {ok:true,json:async()=>({id})};
    if(!url.includes('/next/'))throw Error('Unexpected watch request');
    const seq=++n, value=seq-1;
    return {ok:true,json:async()=>({id,source:'reader',sequence:seq,address:'000000',
      length:1,capacity_bytes:131072,data:'0'+value,crc32:value?'A505DF1B':'D202EF8D',
      timestamp:new Date().toISOString(),state:seq===2?'stopped':'active',
      changes:value?[{address:'000000',before:'00',after:'01'}]:[],baseline:!value,
      gap:!!value,missed:value})};
  }});
  await run('connectReader()');
  $('showWatch').click();
  $('watchLength').value='1';$('watchRate').value='500';$('watchLimit').value='2';
  const crc=$('pageCrc').textContent;
  await $('watchStart').click();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(calls.length,4);
  assert.equal($('watchStatus').textContent,'Sample limit reached');
  assert.match($('watchHistory').children[0].textContent,/GAP.*00→01/);
  assert.equal($('pageCrc').textContent,crc);
  $('disconnect').click();
  assert.equal($('watchHistory').children.length,0);
});
test('leaving the watch pane releases a late subscription without pulling a sample',async()=>{
  let finish;
  const urls=[],id='b'.repeat(32);
  const {$,run}=fixture({fetch:async url=>{
    urls.push(url);
    if(url.includes('/api/page/'))return capture();
    if(url.includes('/start/'))await new Promise(resolve=>{finish=resolve});
    return {ok:true,json:async()=>({id})};
  }});
  await run('connectReader()');$('showWatch').click();
  $('watchLength').value='1';$('watchRate').value='500';$('watchLimit').value='2';
  const started=$('watchStart').click();
  $('showSearch').click();
  finish();await started;
  assert.equal(urls.length,3);
  assert.equal(urls[2],'/api/watch/stop/'+id);
  $('disconnect').click();
});
test('symbol maps preserve separate REU and C64 address spaces',async()=>{
  const {$,run}=fixture();
  for(const [space,address,name] of [['c64','C100','stage'],['reu','00FFFE','episode']]){
    const doc={format:'LDS1',space,matches:[{address,name,file:'loader.s',line:4}]};
    $('symbolFile').files=[{size:512,text:async()=>JSON.stringify(doc)}];
    await $('symbolFile').onchange();
  }
  assert.match($('symbolInfo').textContent,/episode/);
  run("setTrace({source:'assembly',format:'DMT1',dropped:0,saturated:false,events:[{sequence:1,source:'assembly',direction:'Compare',jiffy:2,address:'00FFFE',c64:'C100',length:2,verification:'failed'}]})");
  assert.match($('symbolInfo').textContent,/C64.*stage.*loader.s line 4.*REU.*episode/);
  $('clearSymbols').click();
  assert.equal($('symbolInfo').textContent,'Symbols cleared');
});
test('modeled 4 KiB transfers resolve a mismatch and source checkpoint offline',async()=>{
  const {$,run}=fixture();
  const event={sequence:2,source:'fixture',checkpoint:'08EF',c64:'199C',direction:'C64 → REU',
    address:'010800',length:4096,verification:'failed',mismatch:'01082A'};
  const log={format:'DMT1',source:'fixture',saturated:false,dropped:0,events:[event]};
  for(const [space,row] of [['c64',{address:'08EF',name:'chunk1',file:'station_loader.s',line:53}],
                            ['reu',{address:'010800',name:'Episode_1'}]]){
    const map={format:'LDS1',space,matches:[row]};
    $('symbolFile').files=[{size:512,text:async()=>JSON.stringify(map)}];
    await $('symbolFile').onchange();
  }
  const replay=()=>run('setTrace('+JSON.stringify(log)+')');
  replay();$('nextFailure').click();
  assert.equal($('addr').value,'01082A');
  assert.match($('symbolInfo').textContent,/chunk1.*station_loader.s line 53.*Episode_1/);
  assert.match($('traceInfo').textContent,/Synthetic fixture/);
  assert.match($('transfer').textContent,/checkpoint \$08EF/);
  event.checkpoint='10000';
  assert.throws(replay,/Malformed/);
  event.checkpoint='08EF';event.source=log.source='assembly';event.jiffy=0;
  assert.throws(replay,/Malformed/);
});
