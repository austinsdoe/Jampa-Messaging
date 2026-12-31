async function refreshStudio() {
  try {
    if (document.hidden) return;
    const response = await fetch('/studio?live=1',{redirect:'error',cache:'no-store'});
    const {runs} = await response.json();
    for (const node of document.querySelectorAll('[data-total]')) {
      const field = node.dataset.total;
      node.textContent = field==='runs' ? runs.length : runs.reduce((total,r)=>total+Number(r[field]),0);
    }
    for (const r of runs) {
      const item=document.querySelector('[data-run="'+r.id+'"]');
      if (!item) continue;
      item.querySelector('[data-status]').textContent=r.state;
      item.querySelector('progress').value=Number(r.sent)+Number(r.excluded);
      item.querySelector('[data-count]').textContent=r.delivered+' delivered · '+r.sent+' sent · '+r.excluded+' excluded · '+r.audience+' total';
    }
    document.querySelector('#refresh').textContent='Counts updated '+new Date().toLocaleTimeString();
  } catch { document.querySelector('#refresh').textContent='Updates paused. Refresh the page.'; }
  finally { window.setTimeout(refreshStudio,5000); }
}
window.setTimeout(refreshStudio,5000);
