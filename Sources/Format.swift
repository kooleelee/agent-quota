import Foundation

func useEnglish(_ preference: String?, _ env: [String: String] = ProcessInfo.processInfo.environment, _ preferred: [String] = Locale.preferredLanguages) -> Bool {
    for choice in [preference, env["LC_ALL"], env["LC_MESSAGES"], env["LANGUAGE"], env["LANG"], preferred.first] {
        guard let raw = choice, !raw.isEmpty else { continue }
        var a: UInt8 = 0, b: UInt8 = 0, c: UInt8 = 0, len = 0, started = false, valid = true
        let s = (raw.utf8.first ?? 0) >= 0x80 ? String(raw.unicodeScalars.drop(while: { CharacterSet.whitespacesAndNewlines.contains($0) })) : raw
        for byte in s.utf8 {
            if !started { if isASCIISpace(byte) { continue }; started = true }
            if byte == 95 || byte == 45 || byte == 46 || byte == 64 || byte == 58 { break }
            let ch = asciiLower(byte); if ch < 97 || ch > 122 || len == 3 { valid = false; break }
            if len == 0 { a = ch } else if len == 1 { b = ch } else { c = ch }; len += 1
        }
        guard valid && (len == 2 || len == 3), !(len == 3 && ((a == 117 && b == 110 && c == 100) || (a == 117 && b == 116 && c == 102))) else { continue }
        return !((len == 2 && a == 122 && b == 104) || (len == 3 && ((a == 122 && b == 104 && c == 111) || (a == 99 && b == 109 && c == 110) || (a == 121 && b == 117 && c == 101))))
    }
    return true
}

func isLanguagePreference(_ value: String) -> Bool {
    if value.isEmpty { return true }; var state: UInt8 = 0, len = 0, a: UInt8 = 0, b: UInt8 = 0, c: UInt8 = 0, d: UInt8 = 0
    for byte in value.utf8 {
        if state == 0 {
            let ch = byte | 32
            if ch >= 97 && ch <= 122 { if len == 0 { a = ch } else if len == 1 { b = ch } else if len == 2 { c = ch } else if len == 3 { d = ch }; len += 1; if len > 4 { return false } }
            else if (byte == 45 || byte == 95) && (len == 2 || len == 3) { state = 1; len = 0 } else { return false }
        } else if byte == 45 || byte == 95 { guard (1...8).contains(len) else { return false }; len = 0 } else if isASCIIDigit(byte) || isASCIIAlpha(byte) { len += 1; if len > 8 { return false } } else { return false }
    }
    return state == 0 ? (len == 2 || len == 3 || (len == 4 && a == 97 && b == 117 && c == 116 && d == 111)) : (1...8).contains(len)
}

enum QuotaLayout: String, CaseIterable, Sendable { case chat, monospace }

private let monoDig: [[UInt8]] = (0..<10).map { [0xF0, 0x9D, 0x9F, UInt8(0xB6 + $0)] }
private let monoPair: [[UInt8]] = (0..<100).map { monoDig[$0 / 10] + monoDig[$0 % 10] }
private let mD = Array("𝚍".utf8), mH = Array("𝚑".utf8), mM = Array("𝚖".utf8), bBlank: [UInt8] = [0xE2, 0xA0, 0x80], rFull = Array("𝙵𝚞𝚕𝚕".utf8), rUnk = Array("𝚄𝚗𝚔𝚗𝚘𝚠𝚗".utf8), rNow = Array("𝙽𝚘𝚠".utf8)
private let rowChat = buildGaugePct(false), rowTerm = buildGaugePct(true)

private func buildGaugePct(_ term: Bool) -> [[UInt8]] {
    let lv = Array("⣀⣄⣤⣦⣶⣷⣿").map { Array(String($0).utf8) }, pad: [UInt8] = term ? [32] : bBlank
    return (0...100).map { p in
        var out: [UInt8] = [32]; let u = p == 0 ? 0 : p == 100 ? 48 : min(47, max(1, (p * 48 + 50) / 100))
        for i in 0..<8 { out += lv[max(0, min(6, u - i * 6))] }; out.append(32)
        for _ in 0..<(3 - (p < 10 ? 1 : p < 100 ? 2 : 3)) { out += pad }
        return out + (p == 100 ? (monoDig[1] + monoPair[0]) : (p >= 10 ? monoPair[p] : monoDig[p])) + [37, 32, 0xC2, 0xB7, 32]
    }
}

@inline(__always) private func put(_ src: [UInt8], _ dst: UnsafeMutableBufferPointer<UInt8>, _ p: inout Int) { src.withUnsafeBufferPointer { sb in _ = UnsafeMutableBufferPointer(start: dst.baseAddress! + p, count: sb.count).initialize(from: sb) }; p += src.count }
private func putInt(_ val: Int, _ dst: UnsafeMutableBufferPointer<UInt8>, _ p: inout Int) -> Int {
    if val < 10 { put(monoDig[val], dst, &p); return 1 }; if val < 100 { put(monoPair[val], dst, &p); return 2 }
    var v = val, digs = [Int](); while v > 0 { digs.append(v % 10); v /= 10 }; for d in digs.reversed() { put(monoDig[d], dst, &p) }; return digs.count
}
private func putPeriod(_ period: QuotaPeriod, _ dst: UnsafeMutableBufferPointer<UInt8>, _ p: inout Int) -> Int {
    switch period {
    case .days(let n) where n > 0: let c = putInt(n, dst, &p); put(mD, dst, &p); return c + 1
    case .hours(let n) where n > 0: let c = putInt(n, dst, &p); put(mH, dst, &p); return c + 1
    case .minutes(let n) where n > 0: let c = putInt(n, dst, &p); put(mM, dst, &p); return c + 1
    default: dst[p] = 63; dst[p + 1] = 63; p += 2; return 2
    }
}

func quotaHeading(english: Bool, terminal: Bool = false, periodWidth: Int = 2) -> String {
    let extra = periodWidth > 2 ? String(repeating: terminal ? " " : "\u{2800}", count: periodWidth - 2) : ""
    let p = terminal ? (english ? "Remaining          " : "剩余额度           ") : (english ? "Remaining\u{00a0}\u{00a0}\u{2800}\u{2800}\u{2800}\u{2800}\u{2800}\u{2800}\u{2800}\u{2800}" : "剩余额度\u{00a0}\u{00a0}\u{00a0}\u{00a0}\u{2800}\u{2800}\u{2800}\u{2800}\u{2800}\u{2800}\u{2800}\u{2800}")
    return p + extra + (english ? "Resets in" : "距重置")
}

func groupTitles(_ groups: [QuotaGroup]) -> [String] {
    let n = groups.count; guard n > 1 else { return groups.map(\.shortTitle) }
    let names = groups.map(\.shortTitle), allASCII = names.allSatisfy { $0.utf8.allSatisfy { $0 < 0x80 } }
    @inline(__always) func same(_ a: String, _ b: String) -> Bool { allASCII ? (a.utf8.count == b.utf8.count && a.utf8.elementsEqual(b.utf8)) : a == b }
    var counts = [Int](repeating: 0, count: n), firstOf = [Int](repeating: 0, count: n), hasDup = false
    for i in 0..<n { if let prev = (0..<i).first(where: { same(names[$0], names[i]) }) { firstOf[i] = prev; counts[prev] += 1; hasDup = true } else { firstOf[i] = i; counts[i] = 1 } }
    guard hasDup else { return names }
    var reserved = names, nextK = [Int](repeating: 1, count: n), out = [String](); reserved.reserveCapacity(n * 2); out.reserveCapacity(n)
    for i in 0..<n {
        let root = firstOf[i]; guard counts[root] > 1 else { out.append(names[i]); continue }; var k = nextK[root]
        while true {
            let tag = "(\(k))", maxStem = max(0, QuotaGroup.titleLimit - tag.count - 1), name = names[i]
            var st = allASCII ? String(decoding: name.utf8.prefix(maxStem), as: UTF8.self)[...] : name.prefix(maxStem)
            while let last = st.last, last == " " || last == "\t" || last == "\u{00A0}" { st = st.dropLast() }
            let title = st.isEmpty ? tag : "\(st) \(tag)"
            if !reserved.contains(where: { same($0, title) }) { reserved.append(title); nextK[root] = k + 1; out.append(title); break }; k += 1
        }
    }
    return out
}

func periodLabel(_ w: QuotaWindow) -> String { String(unsafeUninitializedCapacity: 40) { buf in var p = 0; _ = putPeriod(w.period, buf, &p); return p } }

func render(_ w: QuotaWindow, terminal: Bool = false, periodWidth: Int = 2) -> String {
    let parts = QuotaFormatter.countdownParts(for: w.resetState, now: Date())
    return String(unsafeUninitializedCapacity: w.caption.utf8.count + max(periodWidth, 12) * 4 + 128) { buf in
        var p = 0; if !w.caption.isEmpty { for b in w.caption.utf8 { buf[p] = b; p += 1 }; buf[p] = 10; p += 1 }
        let lc = putPeriod(w.period, buf, &p); if periodWidth > lc { for _ in 0..<(periodWidth - lc) { if terminal { buf[p] = 32; p += 1 } else { put(bBlank, buf, &p) } } }
        put((terminal ? rowTerm : rowChat)[w.remainingPercent], buf, &p)
        switch parts.kind {
        case 0: put(rFull, buf, &p); case 1: put(rUnk, buf, &p); case 2: put(rNow, buf, &p)
        case 3: if parts.major < 100 { put(monoPair[parts.major], buf, &p) } else { _ = putInt(parts.major, buf, &p) }; put(mD, buf, &p); buf[p] = 32; p += 1; put(monoPair[parts.minor], buf, &p); put(mH, buf, &p)
        default: put(monoPair[parts.major], buf, &p); put(mH, buf, &p); buf[p] = 32; p += 1; put(monoPair[parts.minor], buf, &p); put(mM, buf, &p)
        }
        return p
    }
}
