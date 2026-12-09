"""Start both local services; stop only our own child processes."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser

ROOT=Path(__file__).resolve().parent


def check_port(port):
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1",port))
        except OSError as exc:
            raise RuntimeError(f"Port {port} is already in use. Stop the previous project server first.") from exc


def wait_http(url, proc, expected=None, timeout=35):
    deadline=time.monotonic()+timeout
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    while time.monotonic()<deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"Server exited with code {proc.returncode}; inspect output above.")
        try:
            with opener.open(url,timeout=1) as response:
                if response.status==200 and (expected is None or json.load(response).get("service")==expected):
                    return
        except (OSError,ValueError):
            pass
        time.sleep(.25)
    raise RuntimeError(f"Server did not become ready: {url}")


def main():
    children=[]
    try:
        for port in (8000,8501): check_port(port)
        env=os.environ.copy()
        env["COMMAND_CENTER_API_URL"]="http://127.0.0.1:8000"
        env["STREAMLIT_BROWSER_GATHER_USAGE_STATS"]="false"
        backend=subprocess.Popen([sys.executable,"-m","uvicorn","api.command_center:create_command_center_app","--factory","--host","127.0.0.1","--port","8000"],cwd=ROOT,env=env)
        children.append(backend)
        wait_http("http://127.0.0.1:8000/health",backend,"command_center")
        frontend=subprocess.Popen([sys.executable,"-m","streamlit","run","dashboard/command_center.py","--server.address","127.0.0.1","--server.port","8501","--server.headless","true","--theme.base","dark","--theme.primaryColor","#38BDF8","--theme.backgroundColor","#081321","--theme.secondaryBackgroundColor","#112235","--theme.textColor","#E7EFFB"],cwd=ROOT,env=env)
        children.append(frontend)
        wait_http("http://127.0.0.1:8501/_stcore/health",frontend)
        print("Command center ready: http://127.0.0.1:8501",flush=True)
        print("Keep this window open. Ctrl+C stops both project services.",flush=True)
        webbrowser.open("http://127.0.0.1:8501")
        while all(p.poll() is None for p in children): time.sleep(.5)
        raise RuntimeError("A project server stopped unexpectedly.")
    except KeyboardInterrupt:
        print("Stopping project services.")
        return 0
    except (RuntimeError,OSError) as exc:
        print(f"Startup stopped: {exc}",file=sys.stderr)
        return 1
    finally:
        for p in reversed(children):
            if p.poll() is None: p.terminate()
        for p in reversed(children):
            try: p.wait(timeout=5)
            except subprocess.TimeoutExpired: p.kill();p.wait()

if __name__=="__main__": raise SystemExit(main())
