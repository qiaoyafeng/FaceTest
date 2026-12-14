const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('app/static/app.js', 'utf8');

function harness(fetch) {
  const elements = new Map();
  function element(key) {
    if (!elements.has(key)) elements.set(key, {textContent:'', innerHTML:'', value:'', style:{}, dataset:{}, listeners:{},
      classList:{add(){},remove(){},toggle(){}}, appendChild(){}, addEventListener(type, handler){this.listeners[type]=handler}, setAttribute(){},
      getContext(){return {setTransform(){},clearRect(){}}}, getBoundingClientRect(){return {width:0,height:0}}});
    return elements.get(key);
  }
  const ctx = {console, fetch, setTimeout(){}, clearTimeout(){}, setInterval(){}, clearInterval(){},
    document:{createElement:element,querySelector:element,querySelectorAll(){return []},addEventListener(){}}, window:{addEventListener(){}},
    navigator:{}, localStorage:{setItem(){}}};
  vm.createContext(ctx);
  vm.runInContext(source.replace(/\}\)\(\);\s*$/, 'globalThis.exposed={state,renderRecords,CameraController,startLiveCompare,switchEngine,renderUserLists,bindRegister,applyEngineOptions};})();'), ctx);
  return {...ctx.exposed, element};
}
function health(){return {engines:{arcsoft:{ready:true},insightface:{ready:true}},thresholds:{arcsoft:.8,insightface:.5}}}
function enrollmentHealth() {
  const result=health();
  for (const [engine,status] of Object.entries(result.engines)) {
    Object.assign(status,{model_id:`${engine}-model`,model_fingerprint:`${engine}-fingerprint`,mode:'real'});
  }
  return result;
}
function feature(engine,status) {
  return {engine,model_id:status.model_id,model_fingerprint:status.model_fingerprint,mode:status.mode};
}
function enrollmentHarness(engines,fetch) {
  const h=harness(fetch);
  h.state.health=enrollmentHealth();
  h.state.users=[{id:1,name:'测试人员',features:engines.map(engine=>feature(engine,h.state.health.engines[engine]))}];
  return h;
}

for (const [existing,missing,label] of [['arcsoft','insightface','InsightFace'],['insightface','arcsoft','ArcFace']]) {
  test(`已有 ${existing} 时按钮补录缺失的 ${label}，不受选择器影响`,()=>{
    const h=enrollmentHarness([existing]);
    for (const selected of ['arcsoft','insightface']) {
      h.switchEngine('register',selected);
      const html=h.element('#user-list').innerHTML;
      assert.match(html,new RegExp(`data-face-engine="${missing}"[^>]*>补录 ${label}`));
      assert.equal((html.match(/data-face="1"/g)||[]).length,1);
      assert.doesNotMatch(html,new RegExp(`data-face-engine="${existing}"`));
    }
  });
}
test('两个引擎都缺失时分别提供补录按钮',()=>{
  const h=enrollmentHarness([]);
  h.renderUserLists();
  const html=h.element('#user-list').innerHTML;
  assert.match(html,/data-face-engine="arcsoft"[^>]*>补录 ArcFace/);
  assert.match(html,/data-face-engine="insightface"[^>]*>补录 InsightFace/);
  assert.equal((html.match(/data-face="1"/g)||[]).length,2);
});
test('两个引擎齐全时保留明确的所选引擎重录入口',()=>{
  const h=enrollmentHarness(['arcsoft','insightface']);
  for (const [engine,label] of [['arcsoft','ArcFace'],['insightface','InsightFace']]) {
    h.switchEngine('register',engine);
    const html=h.element('#user-list').innerHTML;
    assert.match(html,new RegExp(`data-face-engine="${engine}"[^>]*>重录 ${label}`));
    assert.doesNotMatch(html,/>补录 /);
  }
});
test('模型指纹不兼容的模板仍需要补录对应引擎',()=>{
  const h=enrollmentHarness(['arcsoft','insightface']);
  h.state.users[0].features[1].model_fingerprint='旧模型';
  h.renderUserLists();
  assert.match(h.element('#user-list').innerHTML,/data-face-engine="insightface"[^>]*>补录 InsightFace/);
});
for (const image of [null,'data:image/jpeg;base64,synthetic']) {
  test(`点击补录发送按钮绑定的 InsightFace，引擎切换不改变请求（${image ? '采集照片' : '原照片'}）`,async()=>{
    const requests=[];
    let finish;
    const response=body=>({ok:true,headers:{get(){return 'application/json'}},json:async()=>body});
    const h=enrollmentHarness(['arcsoft'],(path,options)=>{
      requests.push({path,options});
      if (options.method==='POST') return new Promise(resolve=>{finish=()=>resolve(response({}))});
      return Promise.resolve(response({items:[{id:1,name:'测试人员',features:['arcsoft','insightface'].map(engine=>feature(engine,h.state.health.engines[engine]))}]}));
    });
    h.state.registerImage=image;
    h.bindRegister();
    const button={textContent:'补录 InsightFace（采集 / 原照）',dataset:{face:'1',faceEngine:'insightface'}};
    h.element('#user-list').listeners.click({target:{closest:()=>button},stopPropagation(){}});
    h.switchEngine('register','insightface');
    h.switchEngine('register','arcsoft');
    finish();
    await new Promise(resolve=>setImmediate(resolve));
    assert.equal(requests[0].path,'/api/users/1/faces');
    assert.equal(requests[0].options.method,'POST');
    assert.deepEqual(JSON.parse(requests[0].options.body),{engine:'insightface',image});
    assert.equal(requests.filter(request=>request.options.method==='POST').length,1);
    assert.equal(h.state.users.length,1);
    assert.equal(button.disabled,false);
  });
}

test('页面保留引擎选择器与强制活体',()=>{
  const html=fs.readFileSync('app/static/index.html','utf8');
  assert.match(html,/id="verify-engine"/);
  assert.match(html,/id="register-engine"/);
  assert.match(html,/id="verify-liveness"[^>]*disabled/);
});
test('页面标题与页头不含 ArcFace',()=>{
  const html=fs.readFileSync('app/static/index.html','utf8');
  assert.match(html,/<title>人脸比对台<\/title>/);
  assert.match(html,/<h1[^>]*>人脸比对台<\/h1>/);
});
test('仅启用 InsightFace 时只渲染单一选项并隐藏选择器',()=>{
  const h=harness();
  h.applyEngineOptions({engines:{insightface:{ready:true}},default_engine:'insightface'});
  for (const tab of ['register','verify']) {
    const select=h.element(`#${tab}-engine`);
    assert.match(select.innerHTML,/value="insightface">InsightFace/);
    assert.doesNotMatch(select.innerHTML,/arcsoft/i);
    assert.equal(select.hidden,true);
    assert.equal(h.element(`label[for="${tab}-engine"]`).hidden,true);
    assert.equal(h.state.engines[tab],'insightface');
  }
});
test('双引擎 health 下选择器保留全部选项且可见',()=>{
  const h=harness();
  h.applyEngineOptions({engines:{arcsoft:{ready:true},insightface:{ready:true}},default_engine:'insightface'});
  const select=h.element('#register-engine');
  assert.match(select.innerHTML,/value="arcsoft">ArcFace/);
  assert.match(select.innerHTML,/value="insightface">InsightFace/);
  assert.equal(select.hidden,false);
  assert.equal(h.state.engines.register,'insightface');
});
test('未启用引擎的历史记录显示为历史引擎',()=>{
  const h=harness();
  h.state.health={engines:{insightface:{ready:true}}};
  h.renderRecords([{engine:'arcsoft',confidence:.9,success:true,matched:true}]);
  const html=h.element('#records-body').innerHTML;
  assert.match(html,/历史引擎/);
  assert.doesNotMatch(html,/arcsoft/i);
});
test('阶段和结果长文本在卡片内换行',()=>{
  const css=fs.readFileSync('app/static/styles.css','utf8');
  assert.match(css, /\.result-card p\s*\{[^}]*overflow-wrap:\s*anywhere/);
  assert.match(css, /#live-stages\s*\{[^}]*overflow-wrap:\s*anywhere/);
});
test('历史 matched 不伪装成最终成功',()=>{
  const h=harness();
  h.renderRecords([{matched:true,success:null,confidence:.9}]);
  assert.match(h.element('#records-body').innerHTML,/未知/);
  assert.doesNotMatch(h.element('#records-body').innerHTML,/>成功</);
});
test('切换后忽略旧检测响应',async()=>{
  let resolve;
  const h=harness(()=>new Promise(r=>resolve=r));
  h.state.health=health();
  h.state.engines={register:'arcsoft',verify:'arcsoft'};
  const cam=new h.CameraController({video:'#v',frame:'#f',overlay:'#o',empty:'#e',hint:'#h'});
  cam.stream={}; cam.capture=()=> 'image'; cam.startLoop=()=>{};
  h.state.cameras={register:cam,verify:cam};
  const pending=cam.detectOnce();
  h.switchEngine('verify','insightface');
  resolve({ok:true,headers:{get(){return 'application/json'}},json:async()=>({faces:[{left:1}],width:320,height:240})});
  await pending;
  assert.equal(cam.lastFaces.length,0);
});
test('切换后忽略旧成功并重置会话',async()=>{
  let resolve;
  const h=harness(()=>new Promise(r=>resolve=r));
  h.state.health=health(); h.state.selectedUserId=1;
  h.state.engines={register:'arcsoft',verify:'arcsoft'};
  h.state.users=[{id:1,name:'测试',features:[]}];
  const cam={active:true,frame:{classList:{add(){},remove(){}}},stopLoop(){},startLoop(){},capture(){return 'image'},setHint(){},setFaces(){}};
  h.state.cameras={verify:cam,register:cam};
  const pending=h.startLiveCompare();
  h.switchEngine('verify','insightface');
  resolve({ok:true,headers:{get(){return 'application/json'}},json:async()=>({success:true,user:{name:'旧结果'},record_id:1,session_id:'old'})});
  await pending;
  assert.equal(h.state.sessionId,null);
  assert.equal(h.state.scanning,false);
  assert.doesNotMatch(h.element('#verify-result').innerHTML,/旧结果/);
});
