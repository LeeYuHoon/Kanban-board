/* Paste images into any text field the AI reads. The text holds a mark; the file leaves this tab only when that text is sent. */
'use strict';
const WorkspaceImages = (() => {
  const MARK=/\[이미지 ([0-9a-f]{16})\]/g,TYPES=['image/png','image/jpeg','image/gif','image/webp'],MAX=10;
  // Commands and addresses are not read by an AI; the discovery goal goes to a text-only analysis.
  const TEXT_ONLY='textarea[name=command],textarea[name=browser-paths],textarea[name=browser-command],#discovery-panel textarea';
  const pending=new Map(),known=new Set(),boxes=new WeakMap();
  const names=text=>[...new Set([...String(text).matchAll(MARK)].map(m=>m[1]))];
  const url=name=>'/api/execution/attachment?name='+name;
  function picture(name,number){
    const local=pending.get(name),item=document.createElement('span');item.className='text-image';
    if(local){const canvas=document.createElement('canvas');canvas.width=local.canvas.width;canvas.height=local.canvas.height;canvas.getContext('2d').drawImage(local.canvas,0,0);canvas.setAttribute('role','img');canvas.setAttribute('aria-label','붙여넣은 이미지 '+number);item.append(canvas);return item;}
    const image=document.createElement('img');image.alt='첨부 이미지 '+number;
    image.onerror=()=>{item.className='text-image missing';(image.closest('.text-image-view')||image).replaceWith('이미지 '+number+'을 찾을 수 없습니다');};image.src=url(name);item.append(image);return item;
  }
  /* One picture over the current page. Closed with ×, Escape or a press beside it; what is below stays as it was. */
  let viewer=null;
  function open(source,label){
    if(!viewer){
      viewer=document.createElement('dialog');viewer.className='image-viewer';
      viewer.innerHTML='<div class="image-viewer-body"></div><p><span></span><button type="button" class="quiet small" data-view="size"></button></p><button type="button" class="icon-btn" data-view="close" aria-label="사진 닫기" autofocus>×</button>';
      viewer.addEventListener('click',e=>{
        if(e.target.closest('[data-view=size]'))resize(!viewer.classList.contains('actual'));
        else if(!e.target.closest('img,canvas,p')||e.target.closest('[data-view=close]'))viewer.close();});
      // The page below has its own Escape and shortcut keys.
      viewer.addEventListener('keydown',e=>e.stopPropagation());
      viewer.addEventListener('close',()=>viewer.firstElementChild.replaceChildren());
      addEventListener('hashchange',()=>viewer.close());
      document.body.append(viewer);
    }
    source.setAttribute('aria-label',label);viewer.setAttribute('aria-label',label);
    viewer.querySelector('span').textContent=label;viewer.firstElementChild.replaceChildren(source);resize(false);
    if(!viewer.open)viewer.showModal();
  }
  function resize(actual){viewer.classList.toggle('actual',actual);viewer.querySelector('[data-view=size]').textContent=actual?'화면에 맞추기':'원본 크기';viewer.firstElementChild.scrollTo(0,0);}
  function openUrl(address,label){
    const image=document.createElement('img');image.alt=label;
    image.onerror=()=>image.replaceWith('사진을 불러오지 못했습니다.');image.src=address;open(image,label);
  }
  async function openName(name,label){
    const local=pending.get(name);if(!local){openUrl(url(name),label);return;}
    // Not sent yet: drawn from the file in this tab, because the page may load pictures from the server only.
    const canvas=document.createElement('canvas'),bitmap=await createImageBitmap(local.file);
    canvas.width=bitmap.width;canvas.height=bitmap.height;canvas.getContext('2d').drawImage(bitmap,0,0);bitmap.close();canvas.setAttribute('role','img');open(canvas,label);
  }
  // Links to a picture open it here; with ⌘, Shift or the middle button they still open a tab.
  document.addEventListener('click',e=>{
    const link=e.target.closest?.('a[data-image]');if(!link||e.button||e.metaKey||e.ctrlKey||e.shiftKey||e.altKey)return;
    e.preventDefault();openUrl(link.href,link.dataset.image);
  });
  function boxOf(area){
    let box=boxes.get(area);if(box?.isConnected)return box;
    box=document.createElement('div');box.className='text-images';box.hidden=true;(area.closest('label')||area).after(box);boxes.set(area,box);return box;
  }
  function draw(area,note=''){
    const found=names(area.value),key=found.join()+'|'+note;
    if(!found.length&&!note){const old=boxes.get(area);if(old){old.remove();boxes.delete(area);}return;}
    const box=boxOf(area);if(box.dataset.key===key)return;box.dataset.key=key;box.hidden=false;
    box.replaceChildren(...found.map((name,i)=>{
      const item=picture(name,i+1),view=document.createElement('button'),remove=document.createElement('button');remove.type='button';remove.textContent='×';remove.setAttribute('aria-label','이미지 '+(i+1)+' 빼기');
      remove.onclick=()=>{if(area.disabled||area.readOnly)return;area.value=area.value.replaceAll('[이미지 '+name+']','');area.dispatchEvent(new Event('input',{bubbles:true}));area.focus();};
      view.type='button';view.className='text-image-view';view.setAttribute('aria-label','이미지 '+(i+1)+' 크게 보기');view.onclick=()=>openName(name,'이미지 '+(i+1));
      view.append(...item.childNodes);item.append(view,remove);return item;}));
    if(note){const text=document.createElement('p');text.className='form-error';text.setAttribute('role','alert');text.textContent=note;box.append(text);}
  }
  const refresh=(root=document)=>root.querySelectorAll('textarea').forEach(area=>{if(boxes.has(area)||area.value.includes('[이미지 '))draw(area);});
  async function read(file){
    if(!TYPES.includes(file.type))throw new Error('PNG·JPEG·GIF·WebP 이미지만 첨부할 수 있습니다.');
    if(file.size>10*1024*1024)throw new Error('이미지는 한 장에 10MB까지 첨부할 수 있습니다.');
    let bitmap;try{bitmap=await createImageBitmap(file);}catch{throw new Error('이미지를 읽지 못했습니다. 다시 복사해 주세요.');}
    const scale=Math.min(1,320/Math.max(bitmap.width,bitmap.height)),canvas=document.createElement('canvas');
    canvas.width=Math.max(1,Math.round(bitmap.width*scale));canvas.height=Math.max(1,Math.round(bitmap.height*scale));canvas.getContext('2d').drawImage(bitmap,0,0,canvas.width,canvas.height);bitmap.close();
    const digest=new Uint8Array(await crypto.subtle.digest('SHA-256',await file.arrayBuffer()));
    const name=[...digest.slice(0,8)].map(n=>n.toString(16).padStart(2,'0')).join('');
    if(!known.has(name))pending.set(name,{file,canvas});return name;
  }
  function insert(area,name){
    const before=area.value.slice(0,area.selectionStart),mark=(before&&!/\s$/.test(before)?' ':'')+'[이미지 '+name+'] ';
    if(names(area.value).length>=MAX)throw new Error('이미지는 한 입력칸에 '+MAX+'장까지 첨부할 수 있습니다.');
    if(area.maxLength>0&&area.value.length-(area.selectionEnd-area.selectionStart)+mark.length>area.maxLength)throw new Error('입력칸의 글자 수 한도를 넘어 이미지를 넣을 수 없습니다.');
    // insertText keeps ⌘Z working; it needs the field to have focus.
    if(document.activeElement!==area||!document.execCommand('insertText',false,mark)){area.setRangeText(mark,area.selectionStart,area.selectionEnd,'end');area.dispatchEvent(new Event('input',{bubbles:true}));}
  }
  document.addEventListener('paste',async e=>{
    const area=e.target;if(!(area instanceof HTMLTextAreaElement)||area.disabled||area.readOnly)return;
    const files=[...e.clipboardData.files].filter(f=>f.type.startsWith('image/')),text=e.clipboardData.getData('text/plain');
    // Office apps add a picture of the copied text: the text is what was meant. A file copied in Finder brings only its name.
    if(!files.length||text&&!files.some(f=>text.includes(f.name)))return;
    e.preventDefault();
    if(area.matches(TEXT_ONLY)){draw(area,'이 입력칸에는 글만 넣을 수 있습니다.');return;}
    let note='';
    for(const file of files){try{const name=await read(file);if(!area.isConnected||area.disabled)return;insert(area,name);}catch(error){note=error.message;}}
    draw(area,note);
  });
  document.addEventListener('input',e=>{if(e.target instanceof HTMLTextAreaElement)draw(e.target);});
  const encoded=file=>new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result.slice(reader.result.indexOf(',')+1));reader.onerror=()=>reject(new Error('이미지를 읽지 못했습니다.'));reader.readAsDataURL(file);});
  /* Called before a request leaves: stores the images its text names. True when there are any. */
  async function send(body,api){
    const found=body===undefined?[]:names(JSON.stringify(body));
    for(const name of found){
      if(known.has(name))continue;
      const local=pending.get(name);
      if(local)await api('execution/attachment','POST',{data:await encoded(local.file)});
      else if(!(await fetch(url(name))).ok)throw new Error('첨부 이미지를 찾을 수 없습니다. [이미지 '+name+'] 표시를 지우고 다시 붙여넣어 주세요.');
      known.add(name);pending.delete(name);
    }
    return found.length>0;
  }
  /* Marks in shown text become pictures. Raw output stays as it was received. */
  function show(node){
    if(!node.data.includes('[이미지 ')||!node.parentElement||node.parentElement.closest('pre,textarea,script,style,select,title'))return;
    const parts=node.data.split(MARK);if(parts.length<3)return;
    const linked=node.parentElement.closest('a,button,label,summary'),out=document.createDocumentFragment();
    parts.forEach((part,i)=>{
      if(i%2===0){out.append(part);return;}
      const item=picture(part,(i+1)/2);if(linked){out.append(item);return;}
      const link=document.createElement('a');link.href=url(part);link.target='_blank';link.rel='noopener';link.dataset.image='이미지 '+(i+1)/2;link.setAttribute('aria-label',link.dataset.image+' 크게 보기');link.append(item);out.append(link);});
    node.replaceWith(out);
  }
  function scan(node){
    if(node.nodeType===Node.TEXT_NODE){show(node);return;}
    if(node.nodeType!==Node.ELEMENT_NODE||!node.isConnected)return;
    if(node.matches('textarea'))draw(node);else if(node.querySelector('textarea'))refresh(node);
    if(!node.textContent.includes('[이미지 '))return;
    const walker=document.createTreeWalker(node,NodeFilter.SHOW_TEXT),texts=[];while(walker.nextNode())texts.push(walker.currentNode);texts.forEach(show);
  }
  new MutationObserver(changes=>{for(const change of changes)change.addedNodes.forEach(scan);}).observe(document.body,{childList:true,subtree:true});
  return {send,refresh};
})();
