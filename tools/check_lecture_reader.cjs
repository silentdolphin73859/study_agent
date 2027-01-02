// Run with the bundled Node.js. No browser, network or private library needed.
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const assert = require('node:assert/strict');
const reader = vm.createContext({});
for (const name of ['55_coach_textbook.js','56_coach_slides.js']){
  const file=path.join(__dirname,'../core/frontend',name);
  vm.runInContext(fs.readFileSync(file,'utf8'),reader,{filename:name});
}
const pages = new Map(Array.from({length:70},(_,i)=>[i+1,i]));
const chapter='（教材印刷页 193）——这正是第 40 页的依据（课件第 40 页）。';
function expect(text,book,slides,verified=[],before='',checked=false){
  const b=reader.coachTextbookPageMatches(text,before,true);
  const s=reader.coachSlideMatches(text,before,35,pages,new Set(verified),checked);
  assert.deepEqual(Array.from(b,x=>x.start),book);
  assert.deepEqual(Array.from(s).flatMap(x=>Array.from(x.targets)),slides);
}
expect(chapter,[193],[40,40],[40]);
expect(chapter,[193],[40]);
expect('这正是第 40 页的解释。',[],[40],[40],'（教材印刷页 193）——');
expect('教材第 40 页，见课件第 41 页。',[40],[41]);
expect('（教材第 40 页）——第 41 页。',[40],[]);
expect('（课件第 40 页）——教材第 41 页。',[41],[40]);
expect('教材第 1–2 页。课件第 45–47 页。',[1],[45,46,47]);
expect('上一页、下一页。',[],[34,36]);
expect('上一页、下一页、前页、后页。',[],[],[],'',true);
expect('上一页、下一页、前一页、后一页。',[],[34,34],[34],'',true);
expect('上页、下页、前页、后页。',[],[36,36],[36],'',true);
expect('见课件第 37 页。这在下一页还会再出现一次。',[],[37],[37],'',true);
expect('下一页开始讲这个切点（课件第 36 页）。',[],[36],[],'',true);
expect('第 350 页。',[],[]);
function refs(value){return JSON.stringify(reader.coachReferencedPageRanges(value))}
assert.equal(refs('205:206,205:207'),'[[205,207]]');
assert.equal(refs('17:20,12:13,17:18,16:16'),'[[12,13],[16,20]]');
assert.equal(refs('1:55,20:14,-1:0,abc,'),'[]');
assert.equal(refs('1:50,51:52'),'[[1,50],[51,52]]');
function citation(printed,physical){
  return {numbering:'printed',evidence:'page_headers',
    pages:physical.map((page,index)=>({page,label:printed+index}))};
}
function bookLinks(text){
  return Array.from(reader.coachTextbookPageMatches(text,'',true,true),item=>item.start);
}
assert.deepEqual(bookLinks('教材写明这一点（教材印刷页 197），这对应第 4 页。'),[197]);
assert.deepEqual(bookLinks('见教材中的第 4 页和课件第 5 页。'),[4]);
assert.deepEqual(bookLinks('教材 PDF 物理页 10，教材印刷页 197。'),[10,197]);
function examLinks(text,bookRef=false,before=''){
  return Array.from(reader.coachTextbookPageMatches(text,before,bookRef,false,true),item=>item.start);
}
assert.deepEqual(examLinks('PDF 物理页 5–10 是题目（印刷页 104–109），物理页 12–14 是参考答案（印刷页 315–317）。'),[]);
assert.deepEqual(examLinks('原书第 5 页，参考答案 PDF 12，印刷页 315。',true),[]);
assert.deepEqual(examLinks('对照教材印刷页 197，习题集原书第 5 页，参考答案 PDF 12。',true),[197]);
assert.deepEqual(examLinks('教材第 193 页与题册印刷页 104，课本 PDF 物理页 10。',true),[193,10]);
assert.deepEqual(examLinks('教材第 193 页，印刷页 104–109 是题目。',true),[193]);
assert.deepEqual(examLinks('题册印刷页 104，教材中的第 197 页。'),[197]);
assert.deepEqual(examLinks('印刷页 197。',true,'核对教材'),[197]);
assert.deepEqual(examLinks('印刷页 104。',true,'教材印刷页 197 与题册'),[]);
assert.deepEqual(bookLinks('原书第 7 页，教材印刷页 194。'),[7,194]);
assert.equal(reader.coachBookConflict(citation(195,[8]),'6:7,7:8'),'');
assert.equal(reader.coachBookConflict(citation(198,[11]),'10:10'),'conflict');
assert.equal(reader.coachBookConflict(citation(197,[10,11]),'9:10'),'conflict');
assert.equal(reader.coachBookConflict(citation(197,[10,11]),'9:10,11:11'),'');
assert.equal(reader.coachBookConflict(citation(195,[8]),'1:16'),'unconfirmed');
assert.equal(reader.coachBookConflict(citation(195,[8]),'7:8,8:9,10:11',true),'summary');
assert.equal(reader.coachBookConflict(citation(195,[8]),'8:8',true),'');
assert.equal(reader.coachBookConflict(citation(195,[8]),''),'unconfirmed');
assert.equal(reader.coachBookConflict({numbering:'pdf',pages:[{page:8}]},''),'');
assert.equal(reader.coachBookConflict({numbering:'pdf',pages:[{page:8}]},'9:10'),'conflict');
assert.equal(reader.coachTextbookPageChoice([citation(195,[8,9]),citation(195,[195,196])],'8:8'),null);
console.log('OK: scoped textbook and slide links, explicit sources and restricted reference ranges');
