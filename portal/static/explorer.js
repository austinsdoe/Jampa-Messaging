(async () => {
  const el = id => document.getElementById(id);
  const spec = await (await fetch('/static/openapi.json')).json();
  const operations = [];
  const select = el('operation');
  for (const [path, methods] of Object.entries(spec.paths)) {
    for (const [method, op] of Object.entries(methods)) {
      select.add(new Option(method.toUpperCase()+' '+path, operations.length));
      operations.push({path, method:method.toUpperCase(), op});
    }
  }
  const current = () => operations[select.selectedIndex];
  const fresh = () => el('retry').value = crypto.randomUUID();
  let quote = '', verification = '';
  function change() {
    const {path,method,op} = current();
    el('description').textContent = op.description;
    el('resourceLabel').hidden = !path.includes('{id}');
    el('resource').value = path.includes('/checks') ? verification : '';
    el('retryLabel').hidden = method === 'GET';
    el('payloadLabel').hidden = method !== 'POST';
    const example = {...op.requestBody?.content['application/json'].example};
    if (quote && example.quote_id) example.quote_id = quote;
    el('payload').value = JSON.stringify(example,null,2);
    fresh();
  }
  select.onchange = change;
  el('fresh').onclick = fresh;
  change();
  el('execute').onclick = async () => {
    const {method,path} = current();
    const headers = {Authorization:'Bearer '+el('bearer').value.trim()};
    if(method!=='GET') headers['Idempotency-Key']=el('retry').value;
    const options={method,headers,credentials:'omit',redirect:'error'};
    if(method==='POST'){
      headers['Content-Type']='application/json';
      options.body=el('payload').value;
    }
    try {
      const id=el('resource').value.trim();
      if(path.includes('{id}')&&!/^[a-f0-9-]{32,36}$/.test(id))throw Error();
      const res=await fetch(path.replace('{id}',id),options);
      const body=await res.json();
      if(res.ok && path==='/v1/quotes') quote=body.id;
      if(res.ok && path==='/v1/verifications') verification=body.id;
      el('result').textContent=res.status+' · '+res.headers.get('X-Request-ID')+'\n'+JSON.stringify(body,null,2);
    } catch { el('result').textContent='Check the resource ID and local server.'; }
  };
})();
