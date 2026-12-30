"""Actual macOS Safari via SafariDriver; no provider or hosted requests."""
import json
import pathlib
import subprocess
import threading
import time
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from urllib.request import Request,urlopen
from urllib.error import URLError

ROOT=pathlib.Path(__file__).resolve().parents[1]
ASSETS=ROOT/"app"/"web"

class Handler(SimpleHTTPRequestHandler):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,directory=str(ASSETS),**kwargs)
    def do_GET(self):
        if self.path=="/demo/config":
            body=b'{"enabled":false}'
            self.send_response(200); self.send_header("Content-Type","application/json")
            self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body)
            return
        if self.path.startswith("/static/"):
            self.path=self.path.removeprefix("/static")
        elif self.path=="/":
            self.path="/index.html"
        return super().do_GET()

def main():
    server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    driver=subprocess.Popen(["/usr/bin/safaridriver","-p","4444"])
    session=None
    def send(path,payload=None,method=None):
        request=Request("http://127.0.0.1:4444"+path,
            data=None if payload is None else json.dumps(payload).encode(),
            headers={"Content-Type":"application/json"},method=method)
        with urlopen(request,timeout=30) as response:
            return json.load(response)["value"]
    try:
        for _ in range(20):
            try:
                send("/status"); break
            except URLError:
                time.sleep(1)
        session=send("/session",{"capabilities":{"alwaysMatch":{"browserName":"safari"}}})
        sid=session["sessionId"]
        print("Native Safari capabilities:",session["capabilities"].get("browserVersion"))
        base="/session/"+sid
        send(base+"/url",{"url":f"http://127.0.0.1:{server.server_port}/"})
        def js(code):
            return send(base+"/execute/sync",{"script":code,"args":[]})
        for width,height in [(1280,800),(390,844)]:
            send(base+"/window/rect",{"width":width,"height":height})
            js('document.querySelector(\'.nav-item[data-view="evaluation"]\').click();')
            for _ in range(20):
                result=js("return document.querySelector('#commerce-eval-summary')?.innerText || ''")
                if "300 / 300" in result and "40 / 40" in result: break
                time.sleep(.25)
            assert "300 / 300" in result and "40 / 40" in result,result
            dims=js("return [innerWidth,document.documentElement.scrollWidth]")
            assert dims[1]<=dims[0]+1,dims
            print("Safari viewport check passed:",dims)
    finally:
        if session:
            try: send("/session/"+session["sessionId"],method="DELETE")
            except Exception: pass
        driver.terminate()
        server.shutdown()

if __name__=="__main__":
    main()
