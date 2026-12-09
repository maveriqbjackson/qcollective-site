/* Share this: at the end of every note-style page (article.post). Mav, Dec 9, 2026: on The Q Collective "people
   don't necessarily need to comment on anything, but they should be allowed to share things".
   Plain links, no tracking scripts, nothing loaded from the networks until someone taps one. */
(function(){
  function run(){
    var art=document.querySelector('article.post'); if(!art||document.getElementById('q-share'))return;
    var url=location.href.split('#')[0], title=(document.querySelector('meta[property="og:title"]')||{}).content||document.title;
    var e=encodeURIComponent, u=e(url), t=e(title);
    var css='#q-share{margin:34px 0 6px;padding:20px 22px;border:1px solid var(--border,#E2DDD2);border-radius:8px;background:var(--white,#fff)}'
      +'#q-share h3{font-family:"Source Serif 4",Georgia,serif;font-size:21px;margin:0 0 4px;color:var(--navy-deep,#122848)}'
      +'#q-share p{margin:0 0 12px;font-size:15.5px;color:var(--text-muted,#5A6472)}'
      +'#q-share .qs-row{display:flex;flex-wrap:wrap;gap:8px}'
      +'#q-share a,#q-share button{display:inline-flex;align-items:center;gap:6px;font:600 14.5px/1 "Public Sans",system-ui,sans-serif;padding:10px 14px;border-radius:5px;border:1px solid var(--navy-deep,#122848);background:transparent;color:var(--navy-deep,#122848);text-decoration:none;cursor:pointer}'
      +'#q-share .qs-main{background:var(--gold,#B8962E);border-color:var(--gold,#B8962E);color:var(--navy-deep,#122848)}'
      +'#q-share a:hover,#q-share button:hover{border-color:var(--gold,#B8962E)}';
    var st=document.createElement('style'); st.textContent=css; document.head.appendChild(st);
    var d=document.createElement('section'); d.id='q-share'; d.setAttribute('aria-label','Share this');
    d.innerHTML='<h3>Share this</h3><p>Know someone who should see this? Send it to them.</p><div class="qs-row">'
      +(navigator.share?'<button type="button" class="qs-main" data-qs="native">Share</button>':'')
      +'<button type="button" class="'+(navigator.share?'':'qs-main')+'" data-qs="copy">Copy link</button>'
      +'<a href="sms:?&body='+t+'%20'+u+'">Text</a>'
      +'<a href="mailto:?subject='+t+'&body='+t+'%0A%0A'+u+'">Email</a>'
      +'<a target="_blank" rel="noopener" href="https://www.facebook.com/sharer/sharer.php?u='+u+'">Facebook</a>'
      +'<a target="_blank" rel="noopener" href="https://twitter.com/intent/tweet?url='+u+'&text='+t+'">X</a>'
      +'<a target="_blank" rel="noopener" href="https://www.linkedin.com/sharing/share-offsite/?url='+u+'">LinkedIn</a>'
      +'<a target="_blank" rel="noopener" href="https://bsky.app/intent/compose?text='+t+'%20'+u+'">Bluesky</a>'
      +'</div>';
    art.appendChild(d);
    d.addEventListener('click',function(ev){var b=ev.target.closest('[data-qs]'); if(!b)return;
      if(b.dataset.qs==='native'){navigator.share({title:title,url:url}).catch(function(){});}
      if(b.dataset.qs==='copy'){(navigator.clipboard?navigator.clipboard.writeText(url):Promise.reject()).then(function(){b.textContent='Copied';setTimeout(function(){b.textContent='Copy link'},1800)}).catch(function(){prompt('Copy this link:',url)});}
    });
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',run);else run();
})();
