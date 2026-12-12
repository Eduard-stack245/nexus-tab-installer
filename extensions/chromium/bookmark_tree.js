/* Pure bookmark selection helpers. */
(function(root){
  function parse(url){
    try{
      const u=new URL(url);
      if(u.protocol!=='https:'||!['nexusmods.com','www.nexusmods.com'].includes(u.hostname.toLowerCase()))return null;
      const m=u.pathname.match(/^\/(?:games\/)?([a-z0-9_-]{2,80})\/mods\/(\d+)(?:\/|$)/i);
      if(!m||['games','users'].includes(m[1].toLowerCase()))return null;
      const game=m[1].toLowerCase(), mod=m[2].replace(/^0+(?=\d)/,'');
      if(!Number.isSafeInteger(Number(mod))||Number(mod)<=0||Number(mod)>=2147483648)return null;
      const ids=u.searchParams.getAll('file_id');
      if(ids.some(raw=>!/^\d+$/.test(raw)||Number(raw)<=0||Number(raw)>=2147483648)||new Set(ids).size>1)return null;
      const fid=ids.length?Number(ids[0]):0;
      return {key:game+':'+mod,url:'https://www.nexusmods.com/'+game+'/mods/'+mod,fid};
    }catch(_){return null;}
  }
  // Browser trees and imported HTML share the same bounded traversal.
  // Never rely on localized root names, folder positions or a fixed game.
  function prune(nodes){
    const ids=new Set();
    let count=0;
    function visit(items,depth){
      if(!Array.isArray(items))throw Error('bookmark_format');
      if(depth>64)throw Error('bookmark_depth');
      const result=[];
      for(const n of items){
        if(++count>50000)throw Error('bookmark_size');
        if(!n||typeof n!=='object'||typeof n.id!=='string'||!n.id||ids.has(n.id))throw Error('bookmark_format');
        ids.add(n.id);
        const title=typeof n.title==='string'?n.title.slice(0,512):'';
        if(n.url){
          const mod=typeof n.url==='string'?parse(n.url):null;
          if(mod)result.push({id:n.id,title:title||mod.key,mod});
        }else if(n.children!==undefined){
          const children=visit(n.children,depth+1);
          if(children.length)result.push({id:n.id,title,children});
        }
      }
      return result;
    }
    return visit(nodes,0);
  }
  function leaves(nodes){return nodes.flatMap(n=>n.children?leaves(n.children):[n]);}
  function payload(nodes,selected){
    const map=new Map();
    for(const n of leaves(nodes)){
      if(!selected.has(n.id))continue;
      const {key,url,fid}=n.mod;
      if(!map.has(key))map.set(key,{url,title:n.title.slice(0,160),file_ids:[]});
      const ids=map.get(key).file_ids;
      if(fid&&!ids.includes(fid))ids.push(fid);
    }
    return [...map.values()];
  }
  // A search retains folder paths. Matching a folder includes its descendants.
  function filter(nodes,query){
    const terms=String(query||'').trim().toLowerCase().split(/\s+/).filter(Boolean);
    if(!terms.length)return nodes;
    function visit(node,path){
      const label=path+' '+node.title;
      const haystack=(label+(node.mod?' '+node.mod.key+' '+node.mod.url+' '+(node.mod.fid?'file_id '+node.mod.fid:''):'')).toLowerCase();
      if(node.children){
        if(terms.every(term=>haystack.includes(term)))return node;
        const children=node.children.map(child=>visit(child,label)).filter(Boolean);
        return children.length?{...node,children}:null;
      }
      return terms.every(term=>haystack.includes(term))?node:null;
    }
    return nodes.map(node=>visit(node,'')).filter(Boolean);
  }
  // Parse the Netscape bookmark exchange format as text, never as live HTML.
  // This avoids executing markup, requesting remote icons or creating DOM nodes.
  function decode(text){
    const names={amp:'&',lt:'<',gt:'>',quot:'"',apos:"'",nbsp:' '};
    return text.replace(/&(#x[\da-f]+|#\d+|amp|lt|gt|quot|apos|nbsp);/gi,(whole,entity)=>{
      if(entity[0]!=='#')return names[entity.toLowerCase()]??whole;
      const cp=entity[1].toLowerCase()==='x'?parseInt(entity.slice(2),16):Number(entity.slice(1));
      return Number.isInteger(cp)&&cp>0&&cp<=0x10ffff&&!(cp>=0xd800&&cp<=0xdfff)?String.fromCodePoint(cp):'\ufffd';
    });
  }
  function parseHTML(html){
    if(typeof html!=='string'||html.length>10*1024*1024)throw Error('bookmark_size');
    if(!/<dl(?:\s|>)/i.test(html))throw Error('bookmark_format');
    const root=[],stack=[root];
    let serial=0,pending=null,capture=null,ignored='',listDepth=0;
    function finish(){
      if(!capture)return;
      const title=decode(capture.text).trim().slice(0,512);
      if(++serial>50000)throw Error('bookmark_size');
      const id='html:'+serial;
      if(capture.tag==='h3'){
        pending={id,title,children:[]};
        stack.at(-1).push(pending);
      }else if(capture.href){
        stack.at(-1).push({id,title,url:decode(capture.href)});
        pending=null;
      }
      capture=null;
    }
    // Quoted attributes may contain angle brackets. Comments are skipped whole.
    const tokens=/<!--[\s\S]*?(?:-->|$)|<(?:[^<>"']|"[^"]*"|'[^']*')*>|[^<]+|</g;
    for(const match of html.matchAll(tokens)){
      const token=match[0];
      if(token.startsWith('<!--'))continue;
      if(token[0]!=='<'){
        if(capture&&!ignored)capture.text+=token;
        continue;
      }
      const tag=token.match(/^<(\/?)\s*([a-z][a-z0-9:-]*)\b/i);
      if(!tag)continue;
      const close=!!tag[1],name=tag[2].toLowerCase();
      if(ignored){if(close&&name===ignored)ignored='';continue;}
      if(!close&&['script','style','template','iframe','object','noscript'].includes(name)){ignored=name;continue;}
      if(name==='dl'){
        finish();
        if(close){
          if(listDepth){listDepth--;stack.pop();}
          pending=null;
        }else{
          if(++listDepth>64)throw Error('bookmark_depth');
          stack.push(pending?pending.children:stack.at(-1));
          pending=null;
        }
      }else if(name==='dt'&&!close){finish();pending=null;}
      else if(name==='h3'||name==='a'){
        if(close){if(capture?.tag===name)finish();continue;}
        finish();pending=null;
        if(!listDepth)continue;
        let href='';
        if(name==='a'){
          const attrs=token.slice(tag[0].length,-1);
          const attr=/([^\s=/"'<>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'<>\x60]+)))?/g;
          for(const a of attrs.matchAll(attr)){
            if(a[1].toLowerCase()==='href'){href=a[2]??a[3]??a[4]??'';break;}
          }
        }
        capture={tag:name,text:'',href};
      }
    }
    finish();
    return prune(root);
  }

  const helpers={parse,prune,leaves,payload,filter,parseHTML};
  if(typeof module!=='undefined'&&module.exports)module.exports=helpers;
  else root.BookmarkTree=helpers;
})(globalThis);
