<?php
function callJampa(string $path, ?array $data=null): array {
    $key = getenv('JAMPA_KEY');
    $request = getenv('JAMPA_REQUEST');
    if (!$key || !$request) throw new Exception('Set JAMPA_KEY and JAMPA_REQUEST');
    $options = ['method'=>$data ? 'POST' : 'GET', 'timeout'=>10, 'follow_location'=>0,
        'header'=>['Authorization: Bearer '.$key, 'Content-Type: application/json',
                   'Idempotency-Key: '.$request.'.'.explode('/', $path)[0]]];
    if ($data) $options['content']=json_encode($data, JSON_THROW_ON_ERROR);
    $response = file_get_contents('http://127.0.0.1:5086/v1/'.$path, false,
        stream_context_create(['http'=>$options]));
    if ($response===false) throw new Exception('Jampa request failed');
    return json_decode($response, true, flags: JSON_THROW_ON_ERROR);
}
$q = callJampa('quotes', ['to'=>'+231000000001','sender'=>'JAMPA','purpose'=>'service',
    'template'=>'notice','text'=>'Your order is ready.','reference'=>'order-1']);
$m = callJampa('messages', ['quote_id'=>$q['id']]);
echo json_encode(callJampa('messages/'.$m['id']),JSON_THROW_ON_ERROR).PHP_EOL;
