// Tests/test_parity.py: decodes each hex-encoded document with Foundation's JSONDecoder and prints
// the fields, so the Python decoder (py/agent_quota/fjson.py) can be compared with it.
import Foundation

struct Window: Decodable { let usedPercent: Double; let windowDurationMins: Int?; let resetsAt: Double? }
struct Probe: Decodable {
    let id: Int?; let i: Int?; let n: Double?; let method: String?; let s: String?; let w: Window?
    let m: [String: Int]?; let a: [Int]?
}

func scalars(_ s: String?) -> String { s.map { $0.unicodeScalars.map { String($0.value, radix: 16) }.joined(separator: ".") } ?? "-" }
func bits(_ d: Double?) -> String { d.map { String($0.bitPattern, radix: 16) } ?? "-" }

let text = try! String(contentsOfFile: CommandLine.arguments[1], encoding: .utf8)
for line in text.split(separator: "\n", omittingEmptySubsequences: false).dropLast() {
    var bytes = [UInt8]()
    var it = line.makeIterator()
    while let a = it.next(), let b = it.next() { bytes.append(UInt8(String([a, b]), radix: 16)!) }
    do {
        let p = try JSONDecoder().decode(Probe.self, from: Data(bytes))
        let m = p.m.map { $0.map { "\(scalars($0.key))=\($0.value)" }.sorted().joined(separator: ",") } ?? "-"
        let w = p.w.map { "\(bits($0.usedPercent))/\($0.windowDurationMins.map(String.init) ?? "-")/\(bits($0.resetsAt))" } ?? "-"
        let a = p.a.map { $0.map(String.init).joined(separator: ",") } ?? "-"
        print("ok id=\(p.id.map(String.init) ?? "-") i=\(p.i.map(String.init) ?? "-") n=\(bits(p.n)) method=\(scalars(p.method)) s=\(scalars(p.s)) w=\(w) m=\(m) a=\(a)")
    } catch {
        print("fail")
    }
}
