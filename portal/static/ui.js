const menu=document.querySelector('#menu');
menu?.addEventListener('click',()=>menu.setAttribute('aria-expanded',document.body.classList.toggle('open')));
document.addEventListener('keydown',e=>{if(e.key==='Escape'){document.body.classList.remove('open');menu?.setAttribute('aria-expanded','false');document.querySelector('.account')?.removeAttribute('open');}});
document.querySelector('.period')?.addEventListener('change',e=>e.target.form.submit());
document.querySelector('#snippet')?.addEventListener('change',e=>{if(e.target.value)document.querySelector('#body').value=e.target.value;});
