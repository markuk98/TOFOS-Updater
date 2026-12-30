"""Real Chromium on mocked local ingress at wide and mobile viewports."""
import tempfile,threading,time
from pathlib import Path
from test_updater import release,FakeGH,FakeSupervisor,SimClock
from transaction import Engine
from server import Controller,Server
from playwright.sync_api import sync_playwright
def main():
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp); live=root/"config"/"custom_components";live.mkdir(parents=True);data=root/"data";data.mkdir()
        pairs=[];allowed=[]
        for i in range(12):
            d=f"tofos_demo_{i:02d}";base=release(d,"1.0.0");new=release(d,"1.0.1","1.0.0")
            pairs.extend([base,new]);allowed.append(d)
            for n,body in base[1].items():
                p=live/d/n;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(body)
        gh=FakeGH(pairs);sup=FakeSupervisor(live);clk=SimClock()
        e=Engine(root/"config",data,gh,sup,allowed,enable_apply=True,clock=clk.monotonic,sleep=clk.sleep)
        e.sync();ctl=Controller(e);srv=Server(("127.0.0.1",0),ctl,allowed_peers=("127.0.0.1",))
        thr=threading.Thread(target=srv.serve_forever,daemon=True);thr.start()
        try:
            with sync_playwright() as pw:
                browser=pw.chromium.launch(executable_path="/usr/bin/chromium",args=["--no-sandbox"])
                page=browser.new_page(viewport={"width":390,"height":844})
                url=f"http://127.0.0.1:{srv.server_address[1]}/"
                errors=[];page.on("console",lambda msg:errors.append(msg.text) if msg.type=="error" else None)
                page.goto(url);dock=page.locator("#job-status-dock")
                for width in (320,390,768,1440):
                    page.set_viewport_size({"width":width,"height":844});page.evaluate("window.scrollTo(0,1200)")
                    box=dock.bounding_box();assert box and abs(box["y"]+box["height"]-844)<2,box
                    assert page.evaluate("document.documentElement.scrollWidth")<=width
                    assert page.locator("#job-status-dock").count()==1
                    page.locator("#job-status-dock summary").click()
                    assert dock.locator(".dock-expanded").is_visible()
                    box=dock.bounding_box();assert box and abs(box["y"]+box["height"]-844)<2 and box["height"]<480,box
                    page.locator("#job-status-dock summary").click()
                page.set_viewport_size({"width":390,"height":844});page.evaluate("window.scrollTo(0,0)")
                gate=threading.Event();normal=e.sync
                def slow():gate.wait(3);return normal()
                e.sync=slow
                page.get_by_role("button",name="Sync catalogue").click()
                page.wait_for_load_state("domcontentloaded")
                assert "dock-running" in dock.get_attribute("class")
                assert dock.locator(".dock-progress").is_visible()
                assert "Sync catalogue" in dock.inner_text()
                gate.set();end=time.monotonic()+5
                while ctl.running and time.monotonic()<end:time.sleep(.02)
                page.reload();assert "dock-success" in dock.get_attribute("class")
                assert "Sync catalogue" in dock.inner_text()
                page.locator("#job-status-dock summary").click();page.reload()
                assert page.locator("#job-status-details").evaluate("el=>el.open")
                page.locator("#job-status-dock summary").click()
                page.evaluate("window.scrollTo(0,100000)")
                assert page.evaluate("document.documentElement.scrollHeight - window.innerHeight - window.scrollY")<3
                assert not [x for x in errors if "Content Security Policy" in x],errors
                assert not sup.calls.count("restart")
                page.screenshot(path="/tmp/tofos_updater_v134_mobile.png")
                browser.close()
                print("Chromium passed on 320/390/768/1440 px: fixed dock, expansion, running/complete, scroll, no restart")
        finally:srv.shutdown();srv.server_close();thr.join()
if __name__=="__main__":main()
