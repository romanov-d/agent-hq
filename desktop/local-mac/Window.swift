import AppKit
import WebKit
import CoreFoundation

// Native frontend for a separately started local Agent HQ service.
// It neither binds a port nor reads, creates or selects a database.
func validPort(_ raw: Any?) -> Int? {
    guard let raw = raw, let p = Int(String(describing: raw)), (1024...65535).contains(p) else { return nil }
    if let n = raw as? NSNumber, CFGetTypeID(n) == CFBooleanGetTypeID() { return nil }
    return p
}
let resolvedPort: Int?
#if HQ_NATIVE_SMOKE
resolvedPort = validPort(Bundle.main.object(forInfoDictionaryKey: "HQDefaultPort"))
#else
// The command-line preference domain works for Finder launches, while
// AGENTHQ_PORT supports a terminal launch. Never fall back on invalid input.
if let configured = ProcessInfo.processInfo.environment["AGENTHQ_PORT"] {
    resolvedPort = validPort(configured)
} else if let configured = UserDefaults.standard.object(forKey: "HQPort") {
    resolvedPort = validPort(configured)
} else {
    resolvedPort = validPort(Bundle.main.object(forInfoDictionaryKey: "HQDefaultPort"))
}
#endif
func requirePort(_ port: Int?) -> Int {
    guard let p = port else {
        fputs("Invalid Agent HQ port. Choose a port between 1024 and 65535.\n",stderr)
        exit(78)
    }
    return p
}
let hqPort = requirePort(resolvedPort)
let origin = URL(string: "http://127.0.0.1:\(hqPort)/")!
func localURL(_ url: URL?) -> Bool {
    guard let u = url else { return false }
    return u.scheme == "http" && u.host == "127.0.0.1" && u.port == hqPort && u.user == nil && u.password == nil
}
final class NoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
        completionHandler: @escaping (URLRequest?) -> Void) { completionHandler(nil) }
}
final class HQ: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate {
    var window: NSWindow!
    var web: WKWebView!
    var status: NSTextField!
    var timer: Timer?
    var probing = false
    var started = false
    var online = false
    var lastProbe = Date.distantPast
    var activeNavigation: WKNavigation?
    var lastLocalURL: URL?
    var downloads: [WKDownload] = []
    lazy var health: URLSession = {
        let c = URLSessionConfiguration.ephemeral
        c.timeoutIntervalForRequest = 2
        c.timeoutIntervalForResource = 3
        c.requestCachePolicy = .reloadIgnoringLocalCacheData
        c.httpCookieStorage = nil
        c.urlCredentialStorage = nil
        c.connectionProxyDictionary = ["HTTPEnable": 0, "HTTPSEnable": 0, "SOCKSEnable": 0]
        return URLSession(configuration: c, delegate: NoRedirect(), delegateQueue: nil)
    }()
    func applicationDidFinishLaunching(_ note: Notification) {
        let cfg = WKWebViewConfiguration()
        cfg.preferences.javaScriptCanOpenWindowsAutomatically = false
        #if HQ_NATIVE_SMOKE
        cfg.websiteDataStore = .nonPersistent()
        #endif
        web = WKWebView(frame: .zero, configuration: cfg)
        web.navigationDelegate = self
        web.uiDelegate = self
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1180, height: 780),
            styleMask: [.titled, .closable, .resizable, .miniaturizable], backing: .buffered, defer: false)
        window.title = "Agent HQ"
        window.minSize = NSSize(width: 520, height: 400)
        window.contentView = web
        status = NSTextField(labelWithString: "Waiting for the local Agent HQ service…")
        status.translatesAutoresizingMaskIntoConstraints = false
        status.drawsBackground = true
        status.backgroundColor = .windowBackgroundColor
        web.addSubview(status)
        NSLayoutConstraint.activate([status.centerXAnchor.constraint(equalTo: web.centerXAnchor),
            status.centerYAnchor.constraint(equalTo: web.centerYAnchor)])
        window.center()
        window.setFrameAutosaveName("AgentHQLocalWorkspace")
        let menu = NSMenu()
        func add(_ name: String, _ commands: [(String, Selector, String)]) {
            let item = menu.addItem(withTitle: name, action: nil, keyEquivalent: "")
            let sub = NSMenu(title: name); item.submenu = sub
            for (name, action, key) in commands { let command = sub.addItem(withTitle: name, action: action, keyEquivalent: key); if action == #selector(reload(_:)) { command.target = self } }
        }
        add("Agent HQ", [("Quit Agent HQ", #selector(NSApplication.terminate(_:)), "q")])
        add("Edit", [("Undo", Selector(("undo:")), "z"), ("Redo", Selector(("redo:")), "Z"),
            ("Cut", #selector(NSText.cut(_:)), "x"), ("Copy", #selector(NSText.copy(_:)), "c"),
            ("Paste", #selector(NSText.paste(_:)), "v"), ("Select All", #selector(NSText.selectAll(_:)), "a")])
        add("View", [("Reload dashboard", #selector(reload(_:)), "r")])
        NSApp.mainMenu = menu
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        #if HQ_NATIVE_SMOKE
        DispatchQueue.main.asyncAfter(deadline: .now()+18) { NSApp.terminate(nil) }
        #endif
        probe()
        timer = Timer.scheduledTimer(withTimeInterval: 3.0, repeats: true) { [weak self] _ in
            guard let self = self else { return }
            if !self.started || Date().timeIntervalSince(self.lastProbe) >= 12 { self.probe() }
        }
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        window?.makeKeyAndOrderFront(nil); return true
    }
    func applicationWillTerminate(_ note: Notification) { timer?.invalidate(); health.invalidateAndCancel() }
    @objc func reload(_ sender: Any?) { if localURL(web.url) { lastLocalURL = web.url }; started = false; probe() }
    func probe() {
        guard !probing else { return }; probing = true; lastProbe = Date()
        health.dataTask(with: origin.appendingPathComponent("api/health")) { [weak self] data, response, _ in
            var ok = false
            if let d = data, d.count <= 256, let r = response as? HTTPURLResponse,
                localURL(r.url), r.statusCode == 200, r.mimeType == "application/json",
                let obj = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
                obj["service"] as? String == "agent-hq", let version = obj["protocol"] as? NSNumber,
                CFGetTypeID(version) != CFBooleanGetTypeID(), version == 1 { ok = true }
            DispatchQueue.main.async {
                guard let self = self else { return }
                self.probing = false
                if !ok {
                    if self.started { self.status.stringValue = "Agent HQ is reconnecting. Your window stays open."
                        self.status.isHidden = false }
                    self.online = false
                    return
                }
                if self.started { if !self.online { self.status.isHidden = true }; self.online = true; return }
                self.online = true
                self.started = true
                self.activeNavigation = self.web.load(URLRequest(url: self.lastLocalURL ?? origin, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 8))
            }
        }.resume()
    }
    func interrupted() {
        activeNavigation = nil
        started = false
        status.isHidden = false
        status.stringValue = "Reconnecting to Agent HQ…"
    }
    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { interrupted() }
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { interrupted() }
    }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { interrupted() }
    }
    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        if localURL(webView.url) { lastLocalURL = webView.url; status.isHidden = true
            #if HQ_NATIVE_SMOKE
            DispatchQueue.main.asyncAfter(deadline: .now()+1) { NSApp.terminate(nil) }
            #endif
        }
    }
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let u = action.request.url
        if action.shouldPerformDownload, localURL(action.sourceFrame.request.url), permittedDownload(u) {
            decisionHandler(.download); return
        }
        if localURL(u) {
            if action.targetFrame == nil {
                decisionHandler(.cancel); _ = webView.load(action.request); return
            }
            decisionHandler(.allow); return
        }
        // External links are never automatic browser launches.
        decisionHandler(.cancel)
        if let u = u, action.navigationType == .linkActivated, ["https","http"].contains(u.scheme ?? ""),
           let host = u.host, u.user == nil, u.password == nil {
            let a = NSAlert(); a.messageText = "Open \(host) in your browser?"
            a.addButton(withTitle: "Cancel"); a.addButton(withTitle: "Open")
            if a.runModal() == .alertSecondButtonReturn { NSWorkspace.shared.open(u) }
        }
    }
    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        guard localURL(response.response.url), let r = response.response as? HTTPURLResponse else {
            decisionHandler(.cancel); return
        }
        if response.isForMainFrame && !(200..<300).contains(r.statusCode) {
            decisionHandler(.cancel); interrupted(); return
        }
        decisionHandler(response.canShowMIMEType ? .allow : .download)
    }
    func permittedDownload(_ url: URL?) -> Bool {
        guard let u = url else { return false }
        if localURL(u) { return true }
        return u.scheme == "blob" && u.absoluteString.hasPrefix("blob:\(origin.absoluteString)")
    }
    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        downloads.append(download); download.delegate = self
    }
    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        downloads.append(download); download.delegate = self
    }
    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        // Destination always chosen by owner; do not silently overwrite an existing file.
        guard permittedDownload(response.url) else { completionHandler(nil); return }
        let panel = NSSavePanel(); panel.nameFieldStringValue = URL(fileURLWithPath: suggestedFilename).lastPathComponent
        panel.beginSheetModal(for: window) { answer in
            guard answer == .OK, let url = panel.url, !FileManager.default.fileExists(atPath: url.path) else {
                completionHandler(nil); return
            }
            completionHandler(url)
        }
    }
    func downloadDidFinish(_ download: WKDownload) { downloads.removeAll { $0 === download } }
    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        downloads.removeAll { $0 === download }
    }
    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        guard localURL(frame.request.url) else { completionHandler(false); return }
        let a = NSAlert(); a.messageText = message; a.addButton(withTitle: "Cancel"); a.addButton(withTitle: "OK")
        completionHandler(a.runModal() == .alertSecondButtonReturn)
    }
    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        if localURL(frame.request.url) { let a = NSAlert(); a.messageText = message; a.runModal() }
        completionHandler()
    }
    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        guard localURL(frame.request.url) else { completionHandler(nil); return }
        let p = NSOpenPanel(); p.allowsMultipleSelection = parameters.allowsMultipleSelection
        p.canChooseDirectories = parameters.allowsDirectories; p.canChooseFiles = !parameters.allowsDirectories
        p.beginSheetModal(for: window) { answer in completionHandler(answer == .OK ? p.urls : nil) }
    }
}
let app = NSApplication.shared
let hq = HQ()
app.setActivationPolicy(.regular)
app.delegate = hq
app.run()
