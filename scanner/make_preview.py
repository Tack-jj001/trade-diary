"""Branch only: turn index.html into a preview page. argv: out dir, 'real' or 'test'."""
import re, sys, os
out, kind = sys.argv[1:3]; s = open('index.html', encoding='utf-8').read()
shim = """<meta name="robots" content="noindex"><script>
/* Preview: nothing of the real app is read or changed, except reading the scan password this phone already keeps. */
window.TERR=[];addEventListener('error',e=>TERR.push(e.message));addEventListener('unhandledrejection',e=>TERR.push('rej '+e.reason));
(()=>{const PK='tradeDiary.scanPass';let pw='%s';try{pw=pw||window.localStorage.getItem(PK)||''}catch(e){}
const mk=()=>{const m=new Map();return{getItem:k=>m.has(k)?m.get(k):null,setItem:(k,v)=>{m.set(k,String(v))},removeItem:k=>{m.delete(k)},clear:()=>m.clear(),key:i=>[...m.keys()][i]??null,get length(){return m.size}}};
const L=mk();if(pw)L.setItem(PK,pw);const put=(k,v)=>Object.defineProperty(window,k,{value:v,configurable:true,writable:false});
put('localStorage',L);put('sessionStorage',mk());put('indexedDB',undefined);put('caches',undefined);
if(window.localStorage!==L||window.indexedDB)  {document.documentElement.innerHTML='';throw new Error('preview could not be separated from the app')}})();
</script><style>.pvb{background:#8a4b00;color:#fff;padding:10px 16px;font-size:14px;line-height:1.5;text-align:center}.sarun,body>header,body>.tabs,nav.tabs,.fab,#fab{display:none!important}.saxh{scroll-margin-top:16px!important}</style>""" % ('testtest1' if kind == 'test' else '')
s = s.replace('<head>', '<head>' + shim, 1)
s = re.sub(r'<link rel="manifest"[^>]*>\n|<meta name="(apple-mobile-web-app-capable|mobile-web-app-capable)"[^>]*>\n', '', s)
s = s.replace('href="icon-', 'href="../icon-').replace("DIR='data/chart/'", "DIR='../data/chart/'").replace('<title>Trading Journal</title>', '<title>ตัวอย่าง Trading Journal</title>')
note = 'หน้าตัวอย่าง ยังไม่ใช่แอปจริง ' + ('หุ้นและตัวเลขทั้งหมดในหน้านี้สมมติขึ้น' if kind == 'test' else 'หุ้นเป็นผลจริงจากราคาปิด 24 ธ.ค. ไม้และรายการของคุณไม่ถูกดึงมาหรือแก้ไข สิ่งที่กดในหน้านี้ไม่ถูกบันทึก')
s = re.sub(r'<body([^>]*)>', lambda m: f'<body{m.group(1)}><div class="pvb">{note}</div>', s, count=1)
if kind == 'real':
    t = 'ผลสแกนล็อกไว้ด้วยรหัสที่คุณตั้งใน GitHub ชื่อ SCAN_PASSWORD ใส่ครั้งเดียว เครื่องนี้จะจำไว้'; assert s.count(t) == 1
    s = s.replace(t, 'ใส่รหัสเดียวกับที่ใช้เปิดผลสแกนในแอปจริง หน้าตัวอย่างไม่จำรหัสไว้ ถ้าเปิดหน้านี้ใหม่อาจต้องใส่อีกครั้ง')
if kind == 'test': s = s.replace("ENC='data/scan.enc.json'", "ENC='data/'+(new URLSearchParams(location.search).get('d')||'scan')+'.enc.json'")
i = s.rindex('</body>')
s = s[:i] + "<script>addEventListener('load',()=>setTimeout(()=>{const b=document.querySelector('.tabs button[data-v=\"scan\"]');if(b)b.click()},150))</script>\n" + s[i:]
os.makedirs(out + '/data', exist_ok=True); open(out + '/index.html', 'w', encoding='utf-8').write(s)
