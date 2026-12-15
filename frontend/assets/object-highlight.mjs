const NS='http://www.w3.org/2000/svg';
let serial=0;
// 指间万象定制蓝色流光色板（强调色统一用蓝）：冰蓝白 → 浅蓝 → 主蓝 → 天蓝 → 深蓝，循环首尾衔接
export const POINTATLAS_WARM_PALETTE=['#eaf3ff','#bcd8f8','#3f6aa8','#7fb0e8','#2f5590','#eaf3ff'];

function svg(tag,attrs={}){
  const el=document.createElementNS(NS,tag);
  for(const [key,value] of Object.entries(attrs))el.setAttribute(key,String(value));
  return el;
}
export function fittedImageBox(rect,outer,width,height){
  if(![rect.width,rect.height,width,height].every(v=>Number.isFinite(v)&&v>0))return null;
  const scale=Math.min(rect.width/width,rect.height/height),w=width*scale,h=height*scale;
  return {left:rect.left-outer.left+(rect.width-w)/2,top:rect.top-outer.top+(rect.height-h)/2,width:w,height:h};
}
export function selectionPath(region,point){
  if(!region||![region.x,region.y,region.width,region.height].every(Number.isFinite))return null;
  const {x,y,width,height}=region;
  if(x<0||y<0||width<=0||height<=0||x+width>1.001||y+height>1.001||width*height>.88||point.x<x-.02||point.x>x+width+.02||point.y<y-.02||point.y>y+height+.02)return null;
  const points=region.outline;
  if(Array.isArray(points)&&points.length>=3&&points.length<=128&&points.every(p=>Array.isArray(p)&&p.length===2&&p.every(v=>Number.isFinite(v)&&v>=0&&v<=1))){
    return {path:points.map((p,i)=>`${i?'L':'M'}${(p[0]*1000).toFixed(2)} ${(p[1]*1000).toFixed(2)}`).join(' ')+' Z',shape:'contour'};
  }
  const l=x*1000,t=y*1000,r=Math.min(1,x+width)*1000,b=Math.min(1,y+height)*1000,c=Math.min(18,width*100,height*100);
  return {path:`M${l+c} ${t} H${r-c} Q${r} ${t} ${r} ${t+c} V${b-c} Q${r} ${b} ${r-c} ${b} H${l+c} Q${l} ${b} ${l} ${b-c} V${t+c} Q${l} ${t} ${l+c} ${t} Z`,shape:'region'};
}

// Keep the enlarged subject inside the picture, even when it touches an edge.
export function focusTransform({x,y,width,height}){
  const scale=Math.min(1.14,.988/width,.988/height),cx=x+width/2,cy=y+height/2;
  const halfW=width*scale/2,halfH=height*scale/2;
  const clamp=(v,lo,hi)=>Math.max(lo,Math.min(hi,v));
  return {scale,cx,cy,dx:clamp(cx,halfW+.006,1-halfW-.006)-cx,dy:clamp(cy-.012,halfH+.006,1-halfH-.006)-cy};
}

// One lightweight SVG per selection; no animation frame loop or extra model call.
export class ObjectHighlight {
  constructor({image,container,point,width,height,source,palette=POINTATLAS_WARM_PALETTE,showLabel=false}){
    this.image=image;this.container=container;this.point=point;this.width=width;this.height=height;
    this.root=document.createElement('div');this.root.className='object-highlight';this.root.dataset.state='pending';this.root.setAttribute('aria-hidden','true');
    const id=`selection-${++serial}`,gradientId=id+'-color',clipId=id+'-clip',shineId=id+'-shine';
    this.svg=svg('svg',{viewBox:'0 0 1000 1000',preserveAspectRatio:'none'});
    const defs=svg('defs'),gradient=svg('linearGradient',{id:gradientId,gradientUnits:'userSpaceOnUse'});this.gradient=gradient;
    const stops=Array.isArray(palette)&&palette.length>=2?palette:POINTATLAS_WARM_PALETTE;
    const step=100/(stops.length-1);
    stops.forEach((color,i)=>gradient.append(svg('stop',{offset:(i*step).toFixed(1)+'%','stop-color':color})));
    const shine=svg('linearGradient',{id:shineId});
    [[0,0],[.46,0],[.53,.82],[.58,.14],[1,0]].forEach(([offset,opacity])=>shine.append(svg('stop',{offset,'stop-color':'#f5faff','stop-opacity':opacity})));
    const clip=svg('clipPath',{id:clipId});this.clipPath=svg('path');clip.append(this.clipPath);defs.append(gradient,shine,clip);this.svg.append(defs);
    this.backdrop=svg('rect',{class:'selection-backdrop',x:0,y:0,width:1000,height:1000,fill:'#0e1620'});this.svg.append(this.backdrop);
    this.subject=svg('g',{class:'selection-subject'});this.svg.append(this.subject);
    const cutout=svg('g',{class:'selection-cutout'});
    this.subjectImage=svg('image',{x:0,y:0,width:1000,height:1000,preserveAspectRatio:'none','clip-path':`url(#${clipId})`});
    cutout.append(this.subjectImage);this.subject.append(cutout);
    this.paths=[];
    for(const [name,attrs]of [
      ['selection-wash',{fill:`url(#${gradientId})`,stroke:'none'}],
      ['selection-bloom',{fill:'none',stroke:`url(#${gradientId})`}],
      ['selection-edge',{fill:'none',stroke:`url(#${gradientId})`}],
      ['selection-glint',{fill:'none',stroke:'#f5faff',pathLength:100}]
    ]){const p=svg('path',{class:name,'vector-effect':'non-scaling-stroke','stroke-linejoin':'round',...attrs});this.paths.push(p);this.subject.append(p);}
    const sweep=svg('g',{'clip-path':`url(#${clipId})`});sweep.append(svg('rect',{class:'selection-sweep',x:-1000,y:0,width:1000,height:1000,fill:`url(#${shineId})`}));this.subject.append(sweep);
    this.label=document.createElement('span');this.label.className='selection-label';this.label.textContent='正在看这里';
    if(!showLabel)this.label.hidden=true;
    this.root.append(this.svg,this.label);container.append(this.root);
    // A video uses the exact paused snapshot, never its moving video URL.
    const imageSource=source||(image.tagName?.toLowerCase()==='img'?(image.currentSrc||image.src):'');
    this.subjectImage.onload=()=>{if(this.closed)return;this.sourceReady=true;this.updateFocus();};
    this.subjectImage.onerror=()=>{if(this.closed)return;this.sourceReady=false;this.root.dataset.focus='false';};
    if(imageSource){
      this.subjectImage.setAttribute('href',imageSource);
      // 同一张已解码的图片（data/blob/cached URL）部分浏览器在 SVG <image> 上可能已就绪
      if(image.tagName?.toLowerCase()==='img'&&image.complete&&image.naturalWidth>0){
        this.sourceReady=true;
      }
    }
    this.motion=typeof matchMedia==='function'?matchMedia('(prefers-reduced-motion: reduce)'):null;
    this.syncMotion=()=>{
      this.flow?.remove();this.flow=null;
      if(this.closed||this.motion?.matches)return;
      const {cx,cy}=this.flowCenter;
      this.flow=svg('animateTransform',{attributeName:'gradientTransform',type:'rotate',from:`0 ${cx} ${cy}`,to:`360 ${cx} ${cy}`,dur:'3.6s',repeatCount:'indefinite'});
      this.gradient.append(this.flow);
    };
    this.motion?.addEventListener?.('change',this.syncMotion);
    this.setGradient({x:point.x-.08,y:point.y-.08,width:.16,height:.16});
    this.layout=()=>{
      const rect=image.getBoundingClientRect(),outer=container.getBoundingClientRect();
      const fit=fittedImageBox(rect,outer,width||image.naturalWidth,height||image.naturalHeight);
      if(!fit)return;
      for(const key of ['left','top','width','height'])this.root.style[key]=fit[key]+'px';
      // Dim the media surface including its letterbox, without touching the app controls.
      for(const [key,value]of Object.entries({x:(rect.left-outer.left-fit.left)/fit.width*1000,y:(rect.top-outer.top-fit.top)/fit.height*1000,width:rect.width/fit.width*1000,height:rect.height/fit.height*1000}))this.backdrop.setAttribute(key,value);
      const edgeScale=this.region?Math.max(.55,Math.min(1,Math.min(this.region.width*fit.width,this.region.height*fit.height)/65)):1;
      this.root.style.setProperty('--selection-edge-width',`${2.6*edgeScale}px`);
      this.root.style.setProperty('--selection-bloom-width',`${7*edgeScale}px`);
      this.root.style.setProperty('--selection-bloom-blur',`${3*edgeScale}px`);
      if(!this.geometry){
        const cx=point.x*1000,cy=point.y*1000,rx=Math.min(42,fit.width*.14)/fit.width*1000,ry=Math.min(42,fit.height*.14)/fit.height*1000;
        this.setPath(`M${cx-rx} ${cy} a${rx} ${ry} 0 1 0 ${rx*2} 0 a${rx} ${ry} 0 1 0 ${-rx*2} 0`);
      }
    };
    this.layout();this.placeLabel(point.x,point.y);
    if(typeof ResizeObserver!=='undefined'){this.observer=new ResizeObserver(this.layout);this.observer.observe(image);this.observer.observe(container);}
  }
  setGradient({x,y,width,height}){
    for(const [key,value]of Object.entries({x1:x*1000,y1:(y+height*.15)*1000,x2:(x+width)*1000,y2:(y+height*.85)*1000}))this.gradient.setAttribute(key,value);
    this.flowCenter={cx:(x+width/2)*1000,cy:(y+height/2)*1000};this.syncMotion();
  }
  updateFocus(){if(this.geometry&&this.sourceReady&&this.root.dataset.state==='identified')this.root.dataset.focus='true';}
  setPath(path){this.clipPath.setAttribute('d',path);for(const p of this.paths)p.setAttribute('d',path);}
  placeLabel(x,y){this.label.style.left=Math.max(.16,Math.min(.84,x))*100+'%';this.label.style.top=Math.max(.06,Math.min(.93,y+.06))*100+'%';}
  complete(result){
    if(this.closed)return;
    if(result.status==='unknown'){this.root.dataset.state='unknown';this.label.textContent='换个位置试试';this.timer=setTimeout(()=>this.clear(),1500);return;}
    const geometry=selectionPath(result.region,this.point);
    if(geometry){
      this.geometry=geometry;this.region=result.region;this.setPath(geometry.path);this.setGradient(result.region);this.root.dataset.shape=geometry.shape;this.layout();
      const {cx,cy,dx,dy,scale}=focusTransform(result.region);
      this.subject.style.transformOrigin=`${cx*100}% ${cy*100}%`;
      this.subject.style.setProperty('--selection-lift',`translate(${dx*1000}px,${dy*1000}px) scale(${scale})`);
      this.placeLabel(cx+dx,cy+dy+result.region.height*scale/2);
    }
    this.root.dataset.state='identified';this.label.textContent=result.name||'已找到';
    this.updateFocus();
  }
  clear(){if(this.closed)return;this.closed=true;clearTimeout(this.timer);this.observer?.disconnect();this.motion?.removeEventListener?.('change',this.syncMotion);this.subjectImage.onload=this.subjectImage.onerror=null;this.root.remove();}
}
