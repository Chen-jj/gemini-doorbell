import Foundation
import CryptoKit

struct Record: Decodable {
    let id: Int
    let key: String
    let nonce: String
    let sealed: String
}
struct Input: Decodable { let records: [Record] }
struct Decoded: Encodable {
    let id: Int
    let plaintext: String?
}
struct Output: Encodable { let records: [Decoded] }

let input = try JSONDecoder().decode(Input.self, from: FileHandle.standardInput.readDataToEndOfFile())
let records = input.records.map { record -> Decoded in
    do {
        guard let key = Data(base64Encoded: record.key), key.count == 32,
              let nonce = Data(base64Encoded: record.nonce), nonce.count == 12,
              let sealed = Data(base64Encoded: record.sealed), sealed.count >= 16 else {
            return Decoded(id: record.id, plaintext: nil)
        }
        let box = try AES.GCM.SealedBox(nonce: AES.GCM.Nonce(data: nonce),
            ciphertext: sealed.dropLast(16), tag: sealed.suffix(16))
        let plaintext = try AES.GCM.open(box, using: SymmetricKey(data: key))
        return Decoded(id: record.id, plaintext: plaintext.base64EncodedString())
    } catch {
        return Decoded(id: record.id, plaintext: nil)
    }
}
FileHandle.standardOutput.write(try JSONEncoder().encode(Output(records: records)))
