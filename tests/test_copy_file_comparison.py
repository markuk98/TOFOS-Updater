"""V1.26 actual HTTP view, exact inventory metadata and Clipboard fallback tests."""
import base64,copy,hashlib,json,subprocess,threading,unittest,urllib.request
from html.parser import HTMLParser
import test_updater as t
from server import Controller,Server,FILE_COPY_HASH,FILE_COPY_JS,file_report_copy_text,copy_error_html
from catalog import scan_tree

class Fields(HTMLParser):
    def __init__(self,html):
        super().__init__();self.values=[];self.buttons=[];self.field=None;self.feed(html)
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=="textarea" and a.get("class")=="copy-file-text":
            assert "readonly" in a and "hidden" in a;self.field=[]
        if tag=="button" and "copy-file-button" in a.get("class","").split():self.buttons.append(a)
    def handle_data(self,data):
        if self.field is not None:self.field.append(data)
    def handle_endtag(self,tag):
        if tag=="textarea" and self.field is not None:
            self.values.append("".join(self.field));self.field=None

class FileComparison(unittest.TestCase):
    def example(self):
        return {"domain":"tofos_sql","installed_version":"1.0.8","comparison_version":"1.0.8","comparison_commit":"a"*40,"error":"raw token not copied","private":"DO_NOT_COPY","mismatches":[
          {"path":"__init__.py","reason":"SIZE_MISMATCH","expected_size":50,"local_size":49,"expected_sha256":"1"*64,"local_sha256":"2"*64},
          {"path":"engine.py","reason":"CONTENT_HASH_MISMATCH","expected_size":30,"local_size":30,"expected_sha256":"3"*64,"local_sha256":"4"*64},
          {"path":"missing.py","reason":"MISSING_LOCAL_FILE","expected_size":10,"local_size":None,"expected_sha256":"5"*64,"local_sha256":None},
          {"path":"extra.py","reason":"EXTRA_LOCAL_FILE","expected_size":None,"local_size":20,"expected_sha256":None,"local_sha256":"6"*64}
        ]}
    def test_full_original_version_hash_report_and_privacy(self):
        r=self.example();v=file_report_copy_text(r)
        for needle in ("tofos_sql","Local 1.0.8 compared with GitHub 1.0.8","original installed version, not the update target","a"*40,"Differences: 4","Size differs","Content differs (same size)","Missing local file","Extra local file","GitHub: not present","Local: not present","1"*64,"6"*64):
            self.assertIn(needle,v)
        self.assertNotIn("raw token",v);self.assertNotIn("DO_NOT_COPY",v)
        for path in ("../secret","/config/token","token\nraw","github_pat_"+"a"*30+".py"):
            bad=copy.deepcopy(r);bad["mismatches"][0]["path"]=path;self.assertIsNone(file_report_copy_text(bad))
        bad=copy.deepcopy(r);bad["mismatches"][0]["local_sha256"]="invalid";self.assertIsNone(file_report_copy_text(bad))
        bad=copy.deepcopy(r);bad["mismatches"][0]["local_size"]=True;self.assertIsNone(file_report_copy_text(bad))
        large=copy.deepcopy(r);large["mismatches"]=[{**r["mismatches"][0],"path":f"file_{i}.py"} for i in range(2048)]
        complete=file_report_copy_text(large);self.assertIn("file_2047.py",complete);self.assertGreater(len(complete),16384)
    def test_actual_card_and_output_http(self):
        fixture=t.UpdaterTests();fixture.setUp();srv=None
        try:
            folder=fixture.live/t.A
            (folder/"__init__.py").write_bytes(b"X"*len(fixture.pairs[0][1]["__init__.py"]))
            (folder/"details/info.json").write_text("private live file contents")
            (folder/"old.py").unlink();(folder/"leftover.py").write_bytes(b"extra private content")
            before=scan_tree(folder);view=fixture.engine.sync();ctl=Controller(fixture.engine)
            srv=Server(("127.0.0.1",0),ctl,allowed_peers=("127.0.0.1",))
            worker=threading.Thread(target=srv.serve_forever,daemon=True);worker.start()
            reply=urllib.request.urlopen("http://127.0.0.1:"+str(srv.server_address[1])+"/")
            page=reply.read().decode();expected=file_report_copy_text(view["file_reports"][0]);parsed=Fields(page)
            self.assertEqual(parsed.values,[expected,expected]);self.assertEqual(len(parsed.buttons),2)
            self.assertTrue(all(b["type"]=="button" and "name" not in b for b in parsed.buttons))
            card=page.split('id="local-files-'+t.A+'"',1)[1].split('</details>',1)[0]
            output=page.split('id="inventory-file-log"',1)[1].split('</details>',1)[0]
            self.assertIn("Copy file comparison",card);self.assertIn("Copy file comparison",output)
            self.assertIn("V1.41",page);self.assertIn("'sha256-"+FILE_COPY_HASH+"'",reply.headers["Content-Security-Policy"])
            self.assertNotIn("private live file contents",page);self.assertNotIn("extra private content",page)
            self.assertEqual(scan_tree(folder),before);self.assertNotIn("restart",fixture.supervisor.calls)
            self.assertIn("Copy error",copy_error_html("Known reviewed failure"))
        finally:
            if srv:srv.shutdown();srv.server_close();worker.join()
            fixture.tearDown()
    def test_javascript_success_denied_absent_and_no_submission(self):
        program=r"""
const vm=require('node:vm');
const value='tofos_sql\n__init__.py\nGitHub: 100 bytes · Local: 99 bytes';
async function run(mode){
  let copied=[],selected=0,focused=0,prevented=0;
  const text={hidden:true,value,focus(o){if(!o.preventScroll)throw Error('scroll');focused++},select(){selected++},setSelectionRange(a,b){if(a!==0||b!==value.length)throw Error('not full')}};
  const feedback={textContent:''},button={listener:null,addEventListener(k,f){this.listener=f}};
  const box={querySelector:s=>s==='.copy-file-button'?button:s==='.copy-file-text'?text:feedback};
  const navigator=mode==='absent'?{}:{clipboard:{async writeText(x){if(mode==='denied')throw Error('permission');copied.push(x)}}};
  vm.runInNewContext(SCRIPT,{document:{querySelectorAll:s=>{if(s!=='.copy-file-control')throw Error('old error copied');return [box]}},navigator});
  await button.listener({preventDefault(){prevented++}});
  if(prevented!==1)throw Error('default action not prevented');
  if(mode==='success'){
    if(copied.length!==1||copied[0]!==value||!text.hidden||feedback.textContent!=='Copied file comparison.'||selected!==0)throw Error('incorrect clipboard');
  }else{
    if(copied.length||text.hidden||selected!==1||focused!==1||!feedback.textContent.includes('Clipboard not available'))throw Error('dishonest fallback');
  }
}
(async()=>{for(const x of ['success','denied','absent'])await run(x)})().catch(e=>{console.error(e);process.exit(1)});
"""
        subprocess.run(["node","-e",program.replace("SCRIPT",json.dumps(FILE_COPY_JS))],check=True)
        self.assertEqual(FILE_COPY_HASH,base64.b64encode(hashlib.sha256(FILE_COPY_JS.encode()).digest()).decode())
        for value in ("submit","scrollTo","innerHTML","fetch("):self.assertNotIn(value,FILE_COPY_JS)
