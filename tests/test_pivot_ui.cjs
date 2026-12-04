// Optional Node standard-library test: execute the page's real request handlers.
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const html=fs.readFileSync(path.join(__dirname,'../src/ui/pivot.html'),'utf8');
const nodes=Object.fromEntries(['preview','apply','restore','status','detail','childrenOptions','scopeHint'].map(id=>[id,{disabled:false,textContent:''}]));
const radios=[{value:'bottom',checked:true},{value:'top',checked:false}];
nodes.includeChildren={checked:true,disabled:false};
const scopes=[{value:'scene',checked:true},{value:'assets',checked:false}];
const controls=[nodes.preview,nodes.apply,nodes.restore,nodes.includeChildren,...radios,...scopes];let current,requests=[];
const document={getElementById:id=>nodes[id],querySelector:selector=>(selector.includes('scope')?scopes:radios).find(r=>r.checked),querySelectorAll:selector=>selector==='input[name=position]'?radios:selector==='input[name=scope]'?scopes:controls};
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
    await nodes.apply.onclick();assert(nodes.status.textContent.includes('已更新'));
    assert(controls.every(c=>!c.disabled));
  }
  assert(requests.every(r=>r.include_children===true));
  nodes.includeChildren.checked=false;await nodes.preview.onclick();assert.equal(requests.at(-1).include_children,false);
  await nodes.restore.onclick();assert.equal(requests.at(-1).url,'/api/restore');assert(nodes.status.textContent.includes('已恢复'));
  assert.deepEqual(requests.slice(0,6).map(r=>r.position),['bottom','bottom','top','top','bottom','bottom']);
  assert(requests.every(r=>r.scope==='scene'));
  scopes.forEach(r=>r.checked=r.value==='assets');scopes[1].onchange();assert(nodes.childrenOptions.hidden);
  await nodes.preview.onclick();await nodes.apply.onclick();await nodes.restore.onclick();assert(requests.slice(-3).every(r=>r.scope==='assets'));
  scopes[0].onchange();assert.equal(nodes.childrenOptions.hidden,false);
  console.log('Pivot UI: bottom/top selection, preview/apply payloads and busy controls passed.');
})().catch(error=>{console.error(error);process.exitCode=1});
