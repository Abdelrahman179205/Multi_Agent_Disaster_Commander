"""One process, one local port; no Streamlit process required."""
import json
import socket
import threading
import time
import urllib.request
import webbrowser
import uvicorn

PORT = 8012
URL = f'http://127.0.0.1:{PORT}'


def open_when_ready():
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            with opener.open(URL + '/city/ready', timeout=1) as response:
                if json.load(response).get('service') == 'parallel_city_simulator':
                    webbrowser.open(URL + '/dispatch/')
                    return
        except (OSError, ValueError):
            pass
        time.sleep(.3)


def main():
    with socket.socket() as sock:
        try:
            sock.bind(('127.0.0.1', PORT))
        except OSError:
            print(f'Port {PORT} is already occupied. If the city is already running, open {URL}; otherwise stop that service first.')
            return 1
    print(f'Parallel City simulator: {URL}\nKeep this window open. Ctrl+C stops the server.', flush=True)
    threading.Thread(target=open_when_ready, daemon=True).start()
    uvicorn.run('api.parallel_city:create_parallel_city_app', factory=True, host='127.0.0.1', port=PORT)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
