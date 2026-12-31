// No DOM, package installation or network required. Exercise the same code as the file viewer.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const html=fs.readFileSync('inspector/index.html','utf8');
const js=html.split('<script>')[1].split('</script>')[0];
new vm.Script(js); // syntax check the complete application
const model=js.slice(0,js.indexOf('const $='));
const {analyze,parseAddress,glyph,nextDiff,demo,validSize} =
  vm.runInNewContext(model+'\n({analyze,parseAddress,glyph,nextDiff,demo,validSize})',{TextEncoder});

test('sample identifies all six mismatches across five banks',()=>{
  const {data,ref}=demo();
  const report=analyze(data,ref);
  assert.equal(report.banks.length,256);
  assert.equal(report.changes,6);
  assert.equal(report.banks.filter(b=>b.diff>0).length,5);
  assert.equal(report.first,0xfffe);
  assert.equal(nextDiff(data,ref,report.first,1),0x10000);
  assert.equal(nextDiff(data,ref,report.first,-1),0xffffff);
  assert.equal(nextDiff(data,ref,0xffffff,1),report.first);
  assert.equal(data[0xffffff],255);
  assert.equal(data[0x10000],ref[0x10000]^255);
});
test('small images, no comparison, identical images, size errors',()=>{
  const data=new Uint8Array(131072);
  data[0]=1;
  assert.equal(analyze(data,null).banks[0].used,1);
  assert.equal(analyze(data,data).first,-1);
  assert.throws(()=>analyze(data,new Uint8Array(262144)),/same size/);
  for(const size of [0,65536,196608,16777217])assert.equal(validSize(size),false);
});
test('address parsing, text preview and boundary rejection',()=>{
  assert.equal(parseAddress('$ffffff',16777216),16777215);
  assert.equal(parseAddress('0x10000',131072),65536);
  for(const bad of ['-1','1000000','20000','0junk',''])assert.throws(()=>parseAddress(bad,131072));
  assert.equal(glyph(92,true),'£');
  assert.equal(glyph(65),'A');
  assert.equal(glyph(0),'·');
});
