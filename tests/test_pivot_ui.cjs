// Optional Node standard-library test: execute the page's real request handlers.
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const html=fs.readFileSync(path.join(__dirname,'../src/ui/pivot.html'),'utf8');
const nodes=Object.fromEntries(['preview','apply','status','detail'].map(id=>[id,{disabled:false,textContent:''}]));
const radios=[{value:'bottom',checked:true},{value:'top',checked:false}];
const controls=[...Object.values(nodes).slice(0,2),...radios];let current,requests=[];
const document={getElementById:id=>nodes[id],querySelector:()=>radios.find(r=>r.checked),querySelectorAll:selector=>selector==='input[name=position]'?radios:controls};
async function fetch(url,options){
  if(options?.method==='POST'){
    assert(controls.every(c=>c.disabled),'Controls must be disabled during requests');
    current=JSON.parse(options.body);requests.push({url,...current});
    return {ok:true,json:async()=>({job:'test'})};
  }
  return {ok:true,json:async()=>({state:'done',result:{position:current.position,selected:1,eligible:1,to_change:1,changed:1,already:1,skipped:[],warnings:[],actors:[],message:'Done',elapsed_seconds:.01}})};
}
vm.runInNewContext(html.match(/<script>([\s\S]*?)<\/script>/)[1],{document,location:{hash:'#test'},fetch,setTimeout:fn=>fn()});
(async()=>{
  for(const position of ['bottom','top','bottom']){
    radios.forEach(r=>r.checked=r.value===position);radios.find(r=>r.checked).onchange();
    const label=position==='top'?'顶部':'底部';assert.equal(nodes.apply.textContent,'设置'+label+'枢轴');
    await nodes.preview.onclick();assert(nodes.status.textContent.includes(label));
    await nodes.apply.onclick();assert(nodes.status.textContent.includes('已在'+label));
    assert(controls.every(c=>!c.disabled));
  }
  assert.deepEqual(requests.map(r=>r.position),['bottom','bottom','top','top','bottom','bottom']);
  console.log('Pivot UI: bottom/top selection, preview/apply payloads and busy controls passed.');
})().catch(error=>{console.error(error);process.exitCode=1});
