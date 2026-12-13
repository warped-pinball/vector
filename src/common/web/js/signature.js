import { sha256 } from "./sha256.js";

// Warped Pinball's public key, the one the board checks update files with.
// dev/build.py puts it here from src/common/update.py.
const KEY = BigInt(RELEASE_KEY); // eslint-disable-line no-undef
const hex = (bytes) =>
  Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");

// true when `signature` (base64) is Warped Pinball's signature of `text`
// (RSA, PKCS#1 v1.5, SHA-256): the signature raised to 65537 must be the
// padded hash of the text.
export function signedByWarpedPinball(text, signature) {
  let base;
  try {
    base = BigInt(
      "0x" + hex(Uint8Array.from(atob(signature), (c) => c.charCodeAt(0))),
    );
  } catch (error) {
    return false;
  }
  if (base >= KEY) return false;
  let opened = base;
  for (let i = 0; i < 16; i++) opened = (opened * opened) % KEY;
  opened = (opened * base) % KEY;
  const size = Math.ceil(KEY.toString(16).length / 2);
  const hash =
    "3031300d060960864801650304020105000420" +
    hex(sha256(new TextEncoder().encode(text)));
  const expected =
    "0001" + "ff".repeat(size - 3 - hash.length / 2) + "00" + hash;
  return opened.toString(16).padStart(size * 2, "0") === expected;
}
