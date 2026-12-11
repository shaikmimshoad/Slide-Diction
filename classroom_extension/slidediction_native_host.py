#!/usr/bin/env python3
# Slide Diction Native Messaging Host
# Compile with: pyinstaller --onefile --name slidediction_native_host slidediction_native_host.py
# Place resulting .exe next to this script and slidediction_host.json

import sys
import json
import struct
import threading
import queue
import time
import urllib.request
import urllib.error

# ---- StdIO messaging (Chrome Native Messaging protocol) ----
def read_message():
    """Read a message from stdin (4-byte length prefix + JSON)."""
    raw = sys.stdin.buffer.read(4)
    if not raw:
        return None
    length = struct.unpack("@I", raw)[0]
    data = sys.stdin.buffer.read(length)
    if not data:
        return None
    return json.loads(data.decode("utf-8"))

def send_message(msg):
    """Send a message to stdout (4-byte length prefix + JSON)."""
    data = json.dumps(msg, ensure_ascii=False).encode("utf-8")
    sys.stdout.buffer.write(struct.pack("@I", len(data)))
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()

# ---- Configuration ----
APP_URL = "http://127.0.0.1:47831"
REQUEST_TIMEOUT = 15  # seconds

# ---- Forward requests to Slide Diction desktop app (HTTP bridge) ----
def forward_to_app(msg):
    """Forward a native messaging request to the Slide Diction HTTP bridge."""
    endpoint = msg.get("endpoint", "")
    payload = msg.get("payload", {})
    method = msg.get("method", "GET")
    
    url = APP_URL + "/" + endpoint
    if method == "GET" and payload:
        # Append query params for GET
        from urllib.parse import urlencode
        url += "?" + urlencode(payload)
        payload = None
    
    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8") if payload else None,
            headers={
                "Content-Type": "application/json;charset=UTF-8",
                "Accept": "application/json"
            } if payload else {"Accept": "application/json"},
            method=method
        )
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
            resp_data = resp.read().decode("utf-8")
            return json.loads(resp_data) if resp_data else {"ok": True}
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode("utf-8"))
        except:
            return {"ok": False, "error": f"HTTP {e.code}: {e.reason}"}
    except urllib.error.URLError as e:
        return {"ok": False, "error": f"Connection failed: {e.reason} (is Slide Diction running?)"}
    except Exception as e:
        return {"ok": False, "error": str(e)}

# ---- Main message loop ----
def main():
    """Main loop: read messages from Chrome, forward to Slide Diction, send responses."""
    while True:
        msg = read_message()
        if msg is None:
            break  # Chrome closed the pipe
        
        # Expected message format:
        # {
        #   "id": 123,                    # request ID for response matching
        #   "endpoint": "course|file|state|lookup|known|hello",
        #   "payload": {...},             # request body
        #   "method": "GET|POST"
        # }
        
        request_id = msg.get("id")
        response = forward_to_app(msg)
        
        # Send response back to Chrome
        send_message({
            "id": request_id,
            "response": response
        })

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        # Log to stderr (visible in Chrome's extension console)
        sys.stderr.write(f"Slide Diction native host error: {e}\n")
        sys.stderr.flush()