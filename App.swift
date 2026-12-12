import AppKit
import SwiftUI
import UniformTypeIdentifiers

@main
struct ConverterApp: App {
    var body: some Scene {
        WindowGroup("ChromaTOF Converter") {
            ConverterView()
                .frame(minWidth: 695, idealWidth: 760, minHeight: 630, idealHeight: 710)
        }
        .defaultSize(width: 760, height: 710)
        .windowResizability(.contentMinSize)
    }
}

struct ConverterView: View {
    @State private var inputs: [URL] = []
    @State private var selection = Set<URL>()
    @State private var output: URL?
    @State private var recursive = false
    @State private var advanced = false
    @State private var timeUnit = ""
    @State private var spectrumMode = "auto"
    @State private var polarity = "auto"
    @State private var indexBase = "0"
    @State private var overwrite = false
    @State private var running = false
    @State private var status = "Add files or folders to begin"
    @State private var log = ""
    @State private var converting = false
    @State private var progress: Double?
    @State private var progressDetail = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            VStack(alignment: .leading, spacing: 4) {
                Text("CDF to mzML").font(.largeTitle.bold()).accessibilityAddTraits(.isHeader)
                Text("LECO ChromaTOF · ANDI-MS · GC–EI–MS")
                    .foregroundStyle(.secondary)
            }
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text("Inputs").font(.headline)
                    Spacer()
                    Button("Add Files…") { chooseInputs(folders: false) }
                    Button("Add Folders…") { chooseInputs(folders: true) }
                    Button("Remove") {
                        inputs.removeAll { selection.contains($0) }
                        selection.removeAll()
                        status = inputs.isEmpty ? "Add files or folders to begin" : "Ready"
                    }
                    .disabled(selection.isEmpty)
                }
                ZStack {
                    List(inputs, id: \.self, selection: $selection) { url in
                        Label {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(url.lastPathComponent)
                                Text(url.deletingLastPathComponent().path)
                                    .font(.caption).foregroundStyle(.secondary)
                                    .lineLimit(1).truncationMode(.middle)
                            }
                        } icon: {
                            Image(systemName: url.hasDirectoryPath ? "folder" : "doc")
                        }
                        .tag(url)
                    }
                    .accessibilityLabel("Conversion queue")
                    if inputs.isEmpty {
                        Text("Drop .cdf files or folders here")
                            .foregroundStyle(.secondary).allowsHitTesting(false)
                    }
                }
                .frame(minHeight: 110, idealHeight: 135, maxHeight: 175)
                .overlay(RoundedRectangle(cornerRadius: 7).strokeBorder(.quaternary))
                .clipShape(RoundedRectangle(cornerRadius: 7))
                .dropDestination(for: URL.self) { urls, _ in addInputs(urls) }
                Toggle("Include subfolders", isOn: $recursive)
            }
            .disabled(running)

            HStack(spacing: 10) {
                Text("Output Folder").font(.headline)
                Text(output?.path ?? "Choose an output folder")
                    .lineLimit(1).truncationMode(.middle)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .foregroundStyle(output == nil ? .secondary : .primary)
                    .help(output?.path ?? "")
                Button("Choose…", action: chooseOutput).disabled(running)
            }

            DisclosureGroup("Conversion Options", isExpanded: $advanced) {
                Grid(alignment: .leading, horizontalSpacing: 16, verticalSpacing: 6) {
                    GridRow {
                        Picker("Input Time Unit", selection: $timeUnit) {
                            Text("Read from CDF").tag("")
                            Text("Seconds").tag("s")
                            Text("Milliseconds").tag("ms")
                            Text("Minutes").tag("min")
                        }
                        Picker("Spectrum Type", selection: $spectrumMode) {
                            Text("Read from CDF").tag("auto")
                            Text("Centroid").tag("centroid")
                            Text("Profile").tag("profile")
                        }
                    }
                    GridRow {
                        Picker("Polarity", selection: $polarity) {
                            Text("Read from CDF").tag("auto")
                            Text("Positive").tag("positive")
                            Text("Negative").tag("negative")
                            Text("Unspecified").tag("unknown")
                        }
                        Picker("Index Base", selection: $indexBase) {
                            Text("0 (default)").tag("0")
                            Text("1").tag("1")
                        }
                    }
                    GridRow {
                        Toggle("Replace existing outputs after validation", isOn: $overwrite)
                            .gridCellColumns(2)
                    }
                }
                .padding(.top, 8)
            }
            .disabled(running)

            VStack(alignment: .leading, spacing: 7) {
                HStack {
                    Text("Activity Log").font(.headline)
                    Spacer()
                    Button("Copy Log") {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(log, forType: .string)
                    }
                    .disabled(log.isEmpty)
                }
                ScrollViewReader { proxy in
                    ScrollView {
                        VStack(alignment: .leading, spacing: 0) {
                            Text(log.isEmpty ? "Structure checks and validation results appear here." : log)
                                .font(.system(.callout, design: .monospaced))
                                .foregroundStyle(log.isEmpty ? .secondary : .primary)
                                .textSelection(.enabled)
                                .frame(maxWidth: .infinity, alignment: .leading)
                            Color.clear.frame(height: 1).id("lastLine")
                        }
                        .padding(10)
                    }
                    .onChange(of: log) { _, _ in proxy.scrollTo("lastLine", anchor: .bottom) }
                }
                .frame(minHeight: 100, maxHeight: .infinity)
                .background(.quaternary.opacity(0.4), in: RoundedRectangle(cornerRadius: 7))
                .accessibilityLabel("Conversion log")
            }

            if converting {
                VStack(alignment: .leading, spacing: 5) {
                    HStack {
                        Text(progressDetail)
                        Spacer()
                        if let progress {
                            Text("\(Int(progress * 100))%").monospacedDigit()
                        }
                    }
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    if let progress {
                        ProgressView(value: progress)
                            .accessibilityLabel("Batch conversion progress")
                    } else {
                        ProgressView().progressViewStyle(.linear)
                            .accessibilityLabel("Finding CDF files")
                    }
                }
            }

            HStack(spacing: 10) {
                if running && !converting { ProgressView().controlSize(.small) }
                Text(status).foregroundStyle(.secondary)
                Spacer()
                Button("Open Output Folder") {
                    if let output { NSWorkspace.shared.open(output) }
                }
                .disabled(output == nil)
                Button("Inspect Structure") { start(inspect: true) }
                    .disabled(running || inputs.isEmpty)
                Button("Convert") { start(inspect: false) }
                    .buttonStyle(.borderedProminent)
                    .keyboardShortcut(.defaultAction)
                    .disabled(running || inputs.isEmpty || output == nil)
            }
        }
        .padding(22)
    }

    private func chooseInputs(folders: Bool) {
        let panel = NSOpenPanel()
        panel.title = folders ? "Choose CDF Folders" : "Choose CDF Files"
        panel.canChooseFiles = !folders
        panel.canChooseDirectories = folders
        panel.allowsMultipleSelection = true
        if !folders, let cdf = UTType(filenameExtension: "cdf") {
            panel.allowedContentTypes = [cdf]
        }
        if panel.runModal() == .OK { _ = addInputs(panel.urls) }
    }

    private func chooseOutput() {
        let panel = NSOpenPanel()
        panel.title = "Choose the mzML Output Folder"
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.canCreateDirectories = true
        panel.prompt = "Choose"
        if panel.runModal() == .OK { output = panel.url }
    }

    @discardableResult
    private func addInputs(_ urls: [URL]) -> Bool {
        guard !running else { return false }
        var accepted = false
        var skipped = 0
        for url in urls where url.isFileURL {
            var isDirectory: ObjCBool = false
            guard FileManager.default.fileExists(atPath: url.path, isDirectory: &isDirectory),
                  isDirectory.boolValue || url.pathExtension.lowercased() == "cdf" else {
                skipped += 1
                continue
            }
            let canonical = URL(fileURLWithPath: url.path, isDirectory: isDirectory.boolValue)
                .standardizedFileURL
            if !inputs.contains(canonical) { inputs.append(canonical) }
            accepted = true
        }
        if skipped > 0 { status = "Skipped \(skipped) unsupported inputs" }
        else if accepted { status = "Queued \(inputs.count) inputs" }
        return accepted
    }

    private func start(inspect: Bool) {
        guard let engine = Bundle.main.resourceURL?
            .appendingPathComponent("Engine/cdf-engine"),
              FileManager.default.isExecutableFile(atPath: engine.path) else {
            status = "Could not start"
            log = "The conversion engine is missing. Rebuild or extract the complete app."
            return
        }
        var arguments: [String] = []
        if recursive { arguments.append("--recursive") }
        if inspect {
            arguments.append("--inspect")
        } else {
            guard let output else { return }
            arguments += ["--progress", "--output-dir", output.path,
                          "--spectrum-mode", spectrumMode, "--polarity", polarity,
                          "--index-base", indexBase]
            if !timeUnit.isEmpty { arguments += ["--time-unit", timeUnit] }
            if overwrite { arguments.append("--overwrite") }
        }
        arguments.append("--")
        let chosen = inspect && !selection.isEmpty
            ? inputs.filter { selection.contains($0) } : inputs
        arguments += chosen.map(\.path)

        log = ""
        running = true
        converting = !inspect
        progress = nil
        progressDetail = "Finding CDF files…"
        status = inspect ? "Inspecting structure…" : "Finding CDF files…"
        let process = Process()
        let pipe = Pipe()
        process.executableURL = engine
        process.arguments = arguments
        process.environment = ProcessInfo.processInfo.environment.merging(
            ["PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"]
        ) { _, value in value }
        process.standardOutput = pipe
        process.standardError = pipe

        do {
            try process.run()
            try? pipe.fileHandleForWriting.close()
        } catch {
            running = false
            converting = false
            status = "Could not start"
            log = error.localizedDescription
            return
        }

        DispatchQueue.global(qos: .userInitiated).async {
            let reader = pipe.fileHandleForReading
            var pending = Data()
            while let bytes = try? reader.read(upToCount: 8192), !bytes.isEmpty {
                pending.append(bytes)
                if let newline = pending.lastIndex(of: 0x0a) {
                    let end = pending.index(after: newline)
                    let block = String(decoding: pending[..<end], as: UTF8.self)
                    pending.removeSubrange(..<end)
                    DispatchQueue.main.async { receive(block) }
                }
            }
            let tail = String(decoding: pending, as: UTF8.self)
            try? reader.close()
            process.waitUntilExit()
            let success = process.terminationStatus == 0
            DispatchQueue.main.async {
                log += tail
                running = false
                if success {
                    status = inspect ? "Inspection complete" : "Conversion complete"
                    if !inspect { progressDetail = "All files validated" }
                } else {
                    status = "Some inputs failed. See the activity log."
                    if !inspect { progressDetail = "Batch ended with errors" }
                }
            }
        }
    }
    private func receive(_ block: String) {
        for line in block.split(separator: "\n", omittingEmptySubsequences: false).dropLast() {
            let fields = line.split(separator: "\t")
            guard fields.count == 6, fields[0] == "CDF_PROGRESS",
                  let file = Int(fields[1]), let total = Int(fields[2]),
                  let scans = Int(fields[4]), let count = Int(fields[5]), total > 0,
                  (1...total).contains(file), scans >= 0, count >= scans else {
                log += line + "\n"
                continue
            }
            let stage = fields[3]
            let scanFraction = count == 0 ? 0 : Double(scans) / Double(count)
            switch stage {
            case "read":
                progress = Double(file - 1) / Double(total)
                progressDetail = "File \(file) of \(total) · Reading CDF"
            case "write", "validate":
                let phase = stage == "write" ? 0.0 : 0.5
                progress = (Double(file - 1) + phase + scanFraction / 2) / Double(total)
                let label = stage == "write" ? "Writing" : "Validating"
                progressDetail = "File \(file) of \(total) · \(label) scan \(scans) of \(count)"
            case "done":
                progress = Double(file) / Double(total)
                progressDetail = "Processed \(file) of \(total) files"
            default:
                log += line + "\n"
            }
        }
    }

}
