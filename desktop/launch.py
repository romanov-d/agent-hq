"""Desktop controller for the loopback dashboard. No external Python required."""
from http.client import HTTPConnection
import json
import os
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk

from agenthq import server


def smoke():
    window = tk.Tk()
    window.withdraw()
    window.update()
    window.destroy()
    with tempfile.TemporaryDirectory() as folder:
        os.environ["AGENTHQ_DB"] = os.path.join(folder, "test.db")
        repo = os.path.join(folder, "Git project")
        subprocess.run(["git", "init", "-q", repo], check=True)
        server.do_action({"action": "project_import", "path": repo})
        with server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler) as http:
            threading.Thread(target=http.serve_forever, daemon=True).start()
            try:
                for path in ["/", "/assets/base.css", "/api/action", "/api/state"]:
                    client = HTTPConnection(*http.server_address, timeout=15)
                    if path == "/api/action":
                        client.request("POST", path, json.dumps({"action":"task_add","title":"Desktop QA"}),
                                       {"X-AgentHQ":"1","Content-Type":"application/json"})
                    else:
                        client.request("GET", path)
                    response = client.getresponse()
                    data = response.read()
                    client.close()
                    if response.status != 200 or not data:
                        raise RuntimeError(path)
                    if path == "/api/state" and json.loads(data)["tasks"][0]["title"] != "Desktop QA":
                        raise RuntimeError("Missing task")
            finally:
                http.shutdown()


def main():
    root = tk.Tk()
    root.withdraw()
    root.title("Agent HQ")
    url = f"http://127.0.0.1:{server.PORT}"
    if server.running():
        webbrowser.open(url)
        root.destroy()
        return
    try:
        http = server.ThreadingHTTPServer(("127.0.0.1", server.PORT), server.Handler)
    except OSError:
        messagebox.showerror("Agent HQ", f"Port {server.PORT} is busy. Close the other server and try again.")
        root.destroy()
        return
    with http:
        threading.Thread(target=http.serve_forever, daemon=True).start()
        panel = ttk.Frame(root, padding=26)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text="Agent HQ", font=("Helvetica", 21, "bold")).pack(anchor="w")
        ttk.Label(panel, text=f"Running locally · {url}", padding=(0, 12)).pack()
        ttk.Button(panel, text="Open dashboard", command=lambda: webbrowser.open(url)).pack(fill="x")
        ttk.Button(panel, text="Stop server and quit", command=root.destroy).pack(fill="x")
        root.resizable(False, False)
        root.deiconify()
        root.after(300, lambda: webbrowser.open(url))
        try:
            root.mainloop()
        finally:
            http.shutdown()


if __name__ == "__main__":
    if sys.argv[1:] == ["--smoke-test"]:
        try:
            smoke()
        except Exception:
            if sys.stderr is not None:
                raise
            import traceback
            with open("desktop-error.log", "w", encoding="utf-8") as report:
                traceback.print_exc(file=report)
            sys.exit(1)
    elif not sys.argv[1:]:
        main()
    else:
        sys.exit(2)
