"""Run the same media checks as the admin in a disposable browser."""
import base64, json, os, re, sys, urllib.request, urllib.error
from pathlib import Path
from playwright.sync_api import sync_playwright

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

def call(op, **params):
    request=urllib.request.Request("https://ribitu.kr/thek/api/daily/"+op,
        data=json.dumps(params).encode(),
        headers={"Authorization":"Bearer "+os.environ["THEK_DAILY_KEY"],
                 "Content-Type":"application/json","User-Agent":"ThekDaily/1"})
    with urllib.request.build_opener(NoRedirect).open(request,timeout=100) as response:
        if op=="file":
            data=response.read(20000001)
            if len(data)>20000000:
                raise ValueError("size")
            return base64.b64encode(data).decode()
        return json.load(response)

def check_item(page,item,run):
    meta={}
    for kind,ext in (("image",r"png|gif"),("audio","mp3")):
        m=call("meta",run=run,n=item["n"],kind=kind)
        meta[kind]=m
        if (m.get("id")!=item[kind]["id"] or not 0<int(m.get("size",0))<=20000000
            or not re.fullmatch(str(item["n"])+r"(?!\d).*\.("+ext+")",m.get("name",""),re.I)
            or not re.fullmatch("[a-fA-F0-9]{64}",m.get("sha256Checksum",""))):
            return None
    files={k:call("file",run=run,n=item["n"],kind=k) for k in meta}
    return page.evaluate("""async ({item,meta,files})=>{
       api=async (op,ref)=>{
         const k=item.image.id===ref.id?'image':'audio';
         return new Blob([Uint8Array.from(atob(files[k]),v=>v.charCodeAt(0))])
       };
       const im=await checkedFile(item.image,'image',meta.image);
       const ext=await imageExt(im);
       if(!meta.image.name.toLowerCase().endsWith('.'+ext))return null;
       await Promise.race([checkedFile(item.audio,'audio',meta.audio),
           new Promise((_,reject)=>setTimeout(()=>reject(Error('audio')),20000))]);
       const options=await analyse({file:im,box:$('working')});
       const blob=options[0][1];
       if(blob.type!=='image/webp'||blob.size>2000000)return null;
       const webp=await new Promise((resolve,reject)=>{
         const f=new FileReader();f.onload=()=>resolve(f.result.split(',')[1]);f.onerror=reject;f.readAsDataURL(blob)
       });
       return {ext,webp,hash:meta.image.md5Checksum||meta.image.sha256Checksum,
               image:meta.image.sha256Checksum,audio:meta.audio.sha256Checksum}
    }""",dict(item=item,meta=meta,files=files))

def main():
    scheduled=os.getenv('GITHUB_EVENT_NAME')=='schedule'
    plan=call('start',scheduled=scheduled,apply=scheduled or os.getenv('APPLY')=='true')
    if plan.get('disabled'):
        print('예약 적용 꺼짐')
        return
    run=plan['run']
    ok=[]
    try:
        html=Path('thek/admin/index.html').read_text(encoding='utf-8')
        if '\nstart()\n</script>' not in html:
            raise RuntimeError('admin version')
        html=html.replace('\nstart()\n</script>','\n</script>')
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=os.getenv('TEST_CHROME') or None,
                        channel=None if os.getenv('TEST_CHROME') else 'chrome')
            page=browser.new_page(service_workers='block')
            page.route('**/*',lambda route:route.fulfill(body=html,content_type='text/html') if route.request.url=='https://daily.invalid/' else route.abort())
            page.goto('https://daily.invalid/')
            page.evaluate('v=>Object.assign(cfg,v)',{'width':plan['width'],'quality':plan['quality']})
            for item in plan['add']:
                try:
                    result=check_item(page,item,run)
                except urllib.error.HTTPError as exc:
                    if exc.code!=422: raise
                    continue
                except Exception as exc:
                    if 'ReferenceError' in str(exc) or not page.evaluate("()=>typeof analyse==='function' && typeof checkedFile==='function'"): raise
                    print('개별 미디어 검사 보류',type(exc).__name__)
                    continue
                if result:
                    if plan['live']:
                        call('stage',run=run,n=item['n'],**result)
                    ok.append(item['n'])
            browser.close()
    except Exception:
        call('fail',run=run)
        raise
    print(call('finish',run=run,ok=ok))

if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        print('동기화 중단',type(exc).__name__,getattr(exc,'code',''))
        sys.exit(1)
