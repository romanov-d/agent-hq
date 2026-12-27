"use strict";
/* Private browser appearance. Raster-only, local decoding, no uploads/network. */
(function(root){
  const KEY='agent-hq.branding.v1', SCHEMA='agenthq.branding/v1', PREFIX='data:image/png;base64,';
  const SOURCE_BYTES=2*1024*1024, SOURCE_SIDE=2048, SOURCE_PIXELS=2000000;
  const LIMITS={logo:{width:256,height:256,bytes:350000},banner:{width:960,height:320,bytes:1300000}};
  const PNG=[137,80,78,71,13,10,26,10];
  const DEFAULT=()=>({schema:SCHEMA,title:null,logo:null,banner:null});
  const need=(ok,message)=>{if(!ok)throw Error(message)};
  const u32=(b,i)=>new DataView(b.buffer,b.byteOffset,b.byteLength).getUint32(i,false);
  const le32=(b,i)=>new DataView(b.buffer,b.byteOffset,b.byteLength).getUint32(i,true);
  const le24=(b,i)=>b[i]+b[i+1]*256+b[i+2]*65536;
  const tag=(b,i,n=4)=>String.fromCharCode(...b.subarray(i,i+n));
  const match=(b,s)=>s.every((v,i)=>b[i]===v);
  const CRC=Uint32Array.from({length:256},(_,i)=>{let c=i;for(let j=0;j<8;j++)c=c&1?0xedb88320^(c>>>1):c>>>1;return c>>>0});
  function crc(b,lo,hi){let c=0xffffffff;for(let i=lo;i<hi;i++)c=CRC[(c^b[i])&255]^(c>>>8);return (c^0xffffffff)>>>0}
  function dim(w,h,maxw=SOURCE_SIDE,maxh=SOURCE_SIDE,maxpix=SOURCE_PIXELS){need(Number.isInteger(w)&&Number.isInteger(h)&&w>0&&h>0&&w<=maxw&&h<=maxh&&w*h<=maxpix,'Image dimensions exceed limits.');return {width:w,height:h}}
  function pngInfo(b,canonical=false){
    need(b.length>=45&&match(b,PNG),'Invalid PNG signature.');let p=8,header=null,end=false,idat=false,idatClosed=false,keep=[],idatChunks=[];
    while(p<b.length){
      need(b.length-p>=12,'Truncated PNG chunk.');const n=u32(b,p),t=tag(b,p+4),e=p+12+n;
      need(e<=b.length&&/^[A-Za-z]{4}$/.test(t),'Invalid PNG chunk.');need(crc(b,p+4,p+8+n)===u32(b,p+8+n),'Corrupt PNG CRC.');
      if(t==='IHDR'){
        need(p===8&&!header&&n===13,'Invalid PNG header.');const w=u32(b,p+8),h=u32(b,p+12),depth=b[p+16],color=b[p+17];
        dim(w,h);const supportedDepths={0:[1,2,4,8,16],2:[8,16],3:[1,2,4,8],4:[8,16],6:[8,16]};need(supportedDepths[color]?.includes(depth)&&b[p+18]===0&&b[p+19]===0&&b[p+20]===0,'Unsupported PNG encoding (interlaced PNG is not supported).');
        if(canonical)need(depth===8&&[2,6].includes(color)&&b[p+20]===0,'Unsupported canonical PNG.');
        header={width:w,height:h,depth,color};keep.push(b.subarray(p,e));
      }else if(t==='IDAT'){
        need(header&&!end&&!idatClosed&&n>0,'Invalid PNG data order.');idat=true;idatChunks.push(b.subarray(p+8,p+8+n));keep.push(b.subarray(p,e));
      }else if(t==='IEND'){
        need(header&&idat&&!end&&n===0&&e===b.length,'Invalid PNG end.');end=true;keep.push(b.subarray(p,e));
      }else{
        need(header&&!end&&!canonical&&!['acTL','fcTL','fdAT'].includes(t),'PNG metadata or animation rejected.');
        need(t==='PLTE'||t[0]===t[0].toLowerCase(),'Unsupported PNG chunk.');if(idat)idatClosed=true;
      }
      p=e;
    }
    need(header&&end&&idat,'Incomplete PNG.');return {...header,mime:'image/png',keep,idatChunks};
  }
  function jpegInfo(b){
    need(b.length>=16&&b[0]===255&&b[1]===216&&b[b.length-2]===255&&b[b.length-1]===217,'Invalid JPEG.');
    let p=2,header=null,sos=false;
    while(p<b.length-2){
      need(b[p]===255,'Invalid JPEG marker.');while(p<b.length&&b[p]===255)p++;const marker=b[p++];
      need(marker!==0&&marker!==216&&marker!==217&&marker!==1&&!(marker>=208&&marker<=215)&&p+2<=b.length,'Invalid JPEG segment.');
      const n=b[p]*256+b[p+1];need(n>=2&&p+n<=b.length,'Truncated JPEG segment.');
      if([192,193,194].includes(marker)){
        need(!header&&n>=8&&b[p+2]===8,'Unsupported JPEG frame.');header=dim(b[p+5]*256+b[p+6],b[p+3]*256+b[p+4]);
      }else if(marker>=192&&marker<=207&&![196,200,204].includes(marker))throw Error('Unsupported JPEG frame.');
      if(marker===218){need(header,'Missing JPEG dimensions.');sos=true;break;}p+=n;
    }
    need(header&&sos,'Incomplete JPEG.');return {...header,mime:'image/jpeg'};
  }
  function webpInfo(b){
    need(b.length>=20&&tag(b,0)==='RIFF'&&tag(b,8)==='WEBP'&&le32(b,4)+8===b.length,'Invalid WebP container.');
    let p=12,header=null,frame=null;
    while(p<b.length){
      need(b.length-p>=8,'Truncated WebP chunk.');const t=tag(b,p),n=le32(b,p+4),q=p+8,e=q+n+(n%2);
      need(e<=b.length,'Invalid WebP size.');
      need(!['ANIM','ANMF'].includes(t),'Animated images are not supported.');
      if(t==='VP8X'){need(!header&&n===10&&!(b[q]&2),'Invalid or animated WebP.');header=dim(1+le24(b,q+4),1+le24(b,q+7));}
      if(t==='VP8 '){need(!frame&&n>=10&&!(b[q]&1)&&b[q+3]===0x9d&&b[q+4]===1&&b[q+5]===0x2a,'Invalid WebP frame.');frame=dim((b[q+6]+256*b[q+7])&0x3fff,(b[q+8]+256*b[q+9])&0x3fff);}
      if(t==='VP8L'){need(!frame&&n>=5&&b[q]===0x2f,'Invalid WebP lossless frame.');const bits=le32(b,q+1);need((bits>>>29)===0,'Unsupported WebP lossless version.');frame=dim((bits&0x3fff)+1,((bits>>>14)&0x3fff)+1);}
      p=e;
    }
    need(frame&&(!header||header.width===frame.width&&header.height===frame.height),'Missing or mismatched WebP frame.');return {...(header||frame),mime:'image/webp'};
  }
  function preflight(b){need(b instanceof Uint8Array&&b.length>0&&b.length<=SOURCE_BYTES,'Choose a raster image under 2 MB.');if(match(b,PNG))return pngInfo(b);if(b[0]===255&&b[1]===216)return jpegInfo(b);if(tag(b,0)==='RIFF')return webpInfo(b);throw Error('Only PNG, WebP or JPEG images are accepted.');}
  function toBase64(bytes){let s='';for(let i=0;i<bytes.length;i+=0x4000)s+=String.fromCharCode(...bytes.subarray(i,i+0x4000));return root.btoa(s)}
  function bytesOf(value,limit){
    need(typeof value==='string'&&value.startsWith(PREFIX)&&value.length<=PREFIX.length+4*Math.ceil(limit/3),'Invalid bounded PNG.');const encoded=value.slice(PREFIX.length);
    need(encoded.length%4===0&&/^[A-Za-z0-9+/]+={0,2}$/.test(encoded),'Invalid PNG base64.');let bytes;try{bytes=Uint8Array.from(root.atob(encoded),c=>c.charCodeAt(0))}catch(_){throw Error('Invalid PNG base64.')}
    need(bytes.length<=limit&&toBase64(bytes)===encoded,'Invalid canonical PNG base64.');return bytes;
  }
  function canonicalAsset(value,kind){const l=LIMITS[kind],b=bytesOf(value,l.bytes),info=pngInfo(b,true);dim(info.width,info.height,l.width,l.height,l.width*l.height);return value;}
  function normalize(value){
    need(value&&typeof value==='object'&&!Array.isArray(value)&&Object.keys(value).sort().join(',')==='banner,logo,schema,title'&&value.schema===SCHEMA,'Unsupported branding format.');
    let title=value.title;need(title===null||typeof title==='string'&&[...title.trim()].length>0&&[...title.trim()].length<=48&&!/[<>\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069\ud800-\udfff]/u.test(title),'Enter a valid title (up to 48 characters).');
    return {schema:SCHEMA,title:title===null?null:title.trim(),logo:value.logo===null?null:canonicalAsset(value.logo,'logo'),banner:value.banner===null?null:canonicalAsset(value.banner,'banner')};
  }
  async function checkPngScanlines(info){
    // Browser Image decoders may accept a malformed PNG as a blank/partial
    // image. Independently validate the bounded zlib stream and row filters.
    need(typeof root.DecompressionStream==='function','PNG validation requires a modern browser.');
    const channels={0:1,2:3,3:1,4:2,6:4}[info.color],stride=Math.ceil(info.width*channels*info.depth/8)+1,expected=stride*info.height;
    let reader,count=0;
    try{
      reader=new root.Blob(info.idatChunks).stream().pipeThrough(new root.DecompressionStream('deflate')).getReader();
      for(;;){const {done,value}=await reader.read();if(done)break;need(count+value.length<=expected,'PNG decoded length exceeds bounds.');for(let i=(stride-count%stride)%stride;i<value.length;i+=stride)need(value[i]<=4,'Invalid PNG decoded scanline.');count+=value.length;}
      need(count===expected,'PNG decoded length mismatch.');
    }catch(_){try{await reader?.cancel()}catch(__){}throw Error('PNG could not be decoded within its exact bounds.');}
  }
  async function decode(data,mime,dimensions){
    // Feed the bounded, signature-checked bytes only to the local raster decoder.
    // Never insert source bytes into visible DOM. No network or object URL needed.
    const img=new root.Image();img.decoding='async';const loaded=new Promise((ok,no)=>{img.onload=ok;img.onerror=()=>no(Error('Image could not be decoded.'))});
    img.src='data:'+mime+';base64,'+toBase64(data);await loaded;
    const actual=dim(img.naturalWidth,img.naturalHeight);need((actual.width===dimensions.width&&actual.height===dimensions.height)||(mime==='image/jpeg'&&actual.width===dimensions.height&&actual.height===dimensions.width),'Decoded dimensions differ from image header.');return img;
  }
  function stripPng(data,kind){
    const l=LIMITS[kind],bytes=bytesOf(data,l.bytes+65536),info=pngInfo(bytes);dim(info.width,info.height,l.width,l.height,l.width*l.height);
    const length=8+info.keep.reduce((n,x)=>n+x.length,0);need(length<=l.bytes,'Re-encoded image is too large.');const clean=new Uint8Array(length);clean.set(PNG);let p=8;for(const c of info.keep){clean.set(c,p);p+=c.length;}
    return canonicalAsset(PREFIX+toBase64(clean),kind);
  }
  async function prepare(file,kind){
    need(kind in LIMITS&&file&&Number.isInteger(file.size)&&file.size>0&&file.size<=SOURCE_BYTES,'Choose a raster image under 2 MB.');
    const bytes=new Uint8Array(await file.arrayBuffer());need(bytes.length===file.size,'Image changed while reading.');const info=preflight(bytes);
    if(info.mime==='image/png')await checkPngScanlines(info);const img=await decode(bytes,info.mime,info),l=LIMITS[kind],scale=Math.min(1,l.width/img.naturalWidth,l.height/img.naturalHeight);
    const canvas=root.document.createElement('canvas');canvas.width=Math.max(1,Math.floor(img.naturalWidth*scale));canvas.height=Math.max(1,Math.floor(img.naturalHeight*scale));
    const ctx=canvas.getContext('2d');need(ctx,'Local raster decoder unavailable.');ctx.drawImage(img,0,0,canvas.width,canvas.height);const result=stripPng(canvas.toDataURL('image/png'),kind);canvas.width=canvas.height=1;
    return result;
  }
  async function verify(value){const v=normalize(value);for(const kind of ['logo','banner'])if(v[kind]){const data=bytesOf(v[kind],LIMITS[kind].bytes);const info=pngInfo(data,true);await checkPngScanlines(info);await decode(data,'image/png',info);}return v;}
  function getSaved(){try{const raw=root.localStorage.getItem(KEY);if(!raw)return DEFAULT();need(raw.length<=2300000,'Branding storage exceeds limit.');return normalize(JSON.parse(raw));}catch(_){return DEFAULT()}}
  let applyGeneration=0;const originals=new WeakMap();
  function image(src,className){const img=root.document.createElement('img');img.className=className;img.alt='';img.src=src;return img;}
  function applyVerified(value){
    if(!root.document)return;
    const title=value.title||'Agent HQ';root.document.title=value.title?title+' · Agent HQ':'Agent HQ';
    for(const node of root.document.querySelectorAll('[data-brand-title]')){node.textContent=title;node.title=title;}
    for(const node of root.document.querySelectorAll('[data-brand-logo]')){
      if(!originals.has(node))originals.set(node,[...node.childNodes].map(x=>x.cloneNode(true)));
      node.replaceChildren(...(value.logo?[image(value.logo,'hq-custom-logo')]:originals.get(node).map(x=>x.cloneNode(true))));
    }
    for(const node of root.document.querySelectorAll('img[data-brand-banner]')){if(value.banner){node.src=value.banner;node.hidden=false;}else{node.hidden=true;node.removeAttribute('src');}}
  }
  async function applySaved(){const ticket=++applyGeneration;let v;try{v=await verify(getSaved())}catch(_){v=DEFAULT()};if(ticket===applyGeneration)applyVerified(v);return v;}
  async function save(value){const v=await verify(value);const ticket=++applyGeneration;try{root.localStorage.setItem(KEY,JSON.stringify(v))}catch(_){throw Error('Could not save branding locally.');}if(ticket===applyGeneration)applyVerified(v);return v;}
  const api={SCHEMA,KEY,LIMITS,defaultConfig:DEFAULT,normalize,preflight,prepare,verify,getSaved,applySaved,save,reset:()=>save(DEFAULT())};
  if(typeof module!=='undefined'&&module.exports)module.exports=api;if(!root.document)return;root.HQBranding=api;
  root.addEventListener('storage',e=>{if(e.key===KEY||e.key===null)applySaved()});
  const el=(tag,cls,text)=>{const n=root.document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n};
  const button=(label,fn,cls='btn')=>{const b=el('button',cls,label);b.type='button';b.onclick=fn;return b};
  class HQBrandingEditor extends HTMLElement{
    connectedCallback(){this.draft=DEFAULT();this.saved=DEFAULT();this.gen=0;this.busy=true;this.render();const gen=++this.gen;verify(getSaved()).then(v=>{if(this.isConnected&&gen===this.gen){this.draft={...v};this.saved={...v};this.busy=false;this.render();}}).catch(()=>{if(this.isConnected&&gen===this.gen){this.busy=false;this.render();this.status('Stored image could not be decoded.',true)}});}
    disconnectedCallback(){this.gen++;}
    status(msg='',bad=false){const n=this.querySelector('[data-brand-status]');if(n){n.textContent=msg;n.dataset.valid=String(!bad)}}
    refreshPreview(){const n=this.querySelector('[data-brand-preview]');if(!n)return;const mark=el('span','hq-brand-preview-icon');mark.append(this.draft.logo?image(this.draft.logo,'hq-custom-logo'):el('span','','HQ'));const title=el('strong','',this.draft.title||'Agent HQ');const preview=el('div','hq-brand-preview-title');preview.append(mark,title);n.replaceChildren(preview);if(this.draft.banner)n.append(image(this.draft.banner,'hq-brand-preview-banner'));n.append(el('small','','Powered by Agent HQ'));}
    render(){
      this.replaceChildren();const section=el('section','appearance-panel hq-branding-panel');section.append(el('h2','','Branding'),el('span','hq-brand-local','Personal · this browser'));
      const field=el('label','hq-brand-field','Company name');const title=el('input');title.type='text';title.maxLength=96;title.placeholder='Agent HQ';title.value=this.draft.title||'';title.oninput=()=>{this.draft.title=title.value.trim()||null;try{normalize(this.draft);this.status();this.refreshPreview()}catch(e){this.status(e.message,true)}};field.append(title);section.append(field);
      const grid=el('div','hq-brand-assets');for(const kind of ['logo','banner']){const group=el('div','hq-brand-asset');group.append(el('strong','',kind==='logo'?'Logo':'Banner'));const thumb=el('div','hq-brand-thumb '+kind);thumb.append(this.draft[kind]?image(this.draft[kind],''):el('span','','Default'));const f=el('input');f.type='file';f.accept='image/png,image/webp,image/jpeg,.png,.webp,.jpg,.jpeg';f.hidden=true;f.dataset.brandFile=kind;f.onchange=async()=>{const file=f.files?.[0];if(!file)return;const gen=++this.gen;this.busy=true;this.status('Checking image…');this.setBusy(true);try{const data=await prepare(file,kind);if(this.isConnected&&gen===this.gen){this.draft[kind]=data;this.busy=false;this.render();this.status('Image ready.');}}catch(e){if(this.isConnected&&gen===this.gen)this.status(e.message,true)}finally{if(this.isConnected&&gen===this.gen){this.busy=false;this.setBusy(false)}f.value=''}};const actions=el('div','hq-brand-asset-actions');actions.append(button('Choose '+kind,()=>f.click()),button('Remove',()=>{this.gen++;this.draft[kind]=null;this.render()}));group.append(thumb,actions,f);grid.append(group);}section.append(grid);
      const preview=el('div','hq-brand-preview');preview.dataset.brandPreview='';section.append(preview);
      const actions=el('div','appearance-actions');const saveButton=button('Save branding',async()=>{this.busy=true;this.setBusy(true);const gen=++this.gen;try{const v=await save(this.draft);if(this.isConnected&&gen===this.gen){this.draft={...v};this.saved={...v};this.busy=false;this.render();this.status('Saved on this browser.')}}catch(e){if(this.isConnected&&gen===this.gen)this.status(e.message,true)}finally{if(this.isConnected&&gen===this.gen){this.busy=false;this.setBusy(false)}}},'btn primary');saveButton.dataset.brandSave='';actions.append(saveButton,button('Cancel branding',()=>{this.gen++;this.draft={...this.saved};this.render()}),button('Reset branding',()=>{this.gen++;this.draft=DEFAULT();this.render();this.status('Default branding. Save to apply.')}));section.append(actions);const status=el('p','appearance-status');status.dataset.brandStatus='';status.setAttribute('role','status');section.append(status);this.append(section);this.refreshPreview();this.setBusy(this.busy);
    }
    setBusy(busy){for(const node of this.querySelectorAll('button,input'))node.disabled=busy;}
  }
  root.customElements.define('hq-branding',HQBrandingEditor);
})(typeof window!=='undefined'?window:globalThis);
