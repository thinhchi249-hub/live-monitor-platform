import AppKit

final class RecorderLauncher: NSObject, NSApplicationDelegate {
    let service = Process()
    func applicationDidFinishLaunching(_ notification: Notification) {
        guard let script = Bundle.main.url(forResource: "recorder", withExtension: "py") else { NSApp.terminate(nil); return }
        service.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        service.arguments = ["-B", script.path]
        service.terminationHandler = { _ in DispatchQueue.main.async { NSApp.terminate(nil) } }
        do { try service.run() }
        catch {
            let alert = NSAlert(); alert.messageText = "无法启动录制台"; alert.informativeText = error.localizedDescription
            alert.runModal(); NSApp.terminate(nil)
        }
    }
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        let signal = URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent("Library/Application Support/同刻直播录制/reopen")
        FileManager.default.createFile(atPath: signal.path, contents: nil)
        return true
    }
}
let app = NSApplication.shared
let delegate = RecorderLauncher()
app.delegate = delegate
app.run()
