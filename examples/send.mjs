const {JAMPA_KEY, JAMPA_REQUEST} = process.env;
if (!JAMPA_KEY || !JAMPA_REQUEST) throw Error("Set JAMPA_KEY and JAMPA_REQUEST");
async function call(path, data) {
  const res = await fetch('http://127.0.0.1:5086/v1/' + path, {
    method: data ? 'POST' : 'GET', redirect: 'error', signal: AbortSignal.timeout(10000),
    headers: {Authorization: 'Bearer ' + JAMPA_KEY, 'Content-Type': 'application/json',
      'Idempotency-Key': JAMPA_REQUEST + '.' + path.split('/')[0]},
    body: JSON.stringify(data)
  });
  if (!res.ok) throw Error('Jampa HTTP ' + res.status);
  return res.json();
}
const quote = await call('quotes', {to:'+231000000001', sender:'JAMPA', purpose:'service',
  template:'notice', text:'Your order is ready.', reference:'order-1'});
const msg = await call('messages', {quote_id:quote.id});
console.log(JSON.stringify(await call('messages/' + msg.id)));
