// Funções puras do minerador Portgiga no navegador (e testadas no node).
// hash_pow = SHA256d("PTG\x01" + cabeçalho de 80 bytes), lido em little-endian e comparado com o alvo.
const K = new Uint32Array([
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01,
  0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc,
  0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147,
  0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
  0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116, 0x1e376c08,
  0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
  0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2]);
const H0 = [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19];
const W = new Uint32Array(64);

export const hexBytes = (h) => Uint8Array.from(h.match(/../g) || [], (x) => parseInt(x, 16));
export const bytesHex = (b) => Array.from(b, (x) => x.toString(16).padStart(2, '0')).join('');

// uma compressão: estado (8 palavras) + bloco de 64 bytes (b, a partir de off) -> novo estado
export function comprimir(st, b, off = 0) {
  for (let i = 0; i < 16; i++) W[i] = (b[off + 4 * i] << 24) | (b[off + 4 * i + 1] << 16) | (b[off + 4 * i + 2] << 8) | b[off + 4 * i + 3];
  for (let i = 16; i < 64; i++) {
    const x = W[i - 15], y = W[i - 2];
    const s0 = ((x >>> 7) | (x << 25)) ^ ((x >>> 18) | (x << 14)) ^ (x >>> 3);
    const s1 = ((y >>> 17) | (y << 15)) ^ ((y >>> 19) | (y << 13)) ^ (y >>> 10);
    W[i] = (W[i - 16] + s0 + W[i - 7] + s1) | 0;
  }
  let [a, bb, c, d, e, f, g, h] = st;
  for (let i = 0; i < 64; i++) {
    const S1 = ((e >>> 6) | (e << 26)) ^ ((e >>> 11) | (e << 21)) ^ ((e >>> 25) | (e << 7));
    const t1 = (h + S1 + ((e & f) ^ (~e & g)) + K[i] + W[i]) | 0;
    const S0 = ((a >>> 2) | (a << 30)) ^ ((a >>> 13) | (a << 19)) ^ ((a >>> 22) | (a << 10));
    const t2 = (S0 + ((a & bb) ^ (a & c) ^ (bb & c))) | 0;
    h = g; g = f; f = e; e = (d + t1) | 0; d = c; c = bb; bb = a; a = (t1 + t2) | 0;
  }
  return [(st[0] + a) | 0, (st[1] + bb) | 0, (st[2] + c) | 0, (st[3] + d) | 0, (st[4] + e) | 0, (st[5] + f) | 0, (st[6] + g) | 0, (st[7] + h) | 0];
}

const palavrasBytes = (st) => {
  const o = new Uint8Array(32);
  st.forEach((w, i) => { o[4 * i] = w >>> 24; o[4 * i + 1] = (w >>> 16) & 255; o[4 * i + 2] = (w >>> 8) & 255; o[4 * i + 3] = w & 255; });
  return o;
};

export function sha256(dados) {
  const n = dados.length, tot = Math.ceil((n + 9) / 64) * 64;
  const b = new Uint8Array(tot);
  b.set(dados); b[n] = 0x80;
  const bits = n * 8;
  b[tot - 4] = (bits >>> 24) & 255; b[tot - 3] = (bits >>> 16) & 255; b[tot - 2] = (bits >>> 8) & 255; b[tot - 1] = bits & 255;
  b[tot - 5] = Math.floor(bits / 2 ** 32) & 255;
  let st = H0.slice();
  for (let o = 0; o < tot; o += 64) st = comprimir(st, b, o);
  return palavrasBytes(st);
}
export const sha256d = (b) => sha256(sha256(b));

const le32 = (v) => Uint8Array.of(v & 255, (v >>> 8) & 255, (v >>> 16) & 255, (v >>> 24) & 255);
const trocarPalavras = (b) => { const o = new Uint8Array(b.length); for (let i = 0; i < b.length; i += 4) for (let j = 0; j < 4; j++) o[i + j] = b[i + 3 - j]; return o; };

// mesmo que ptgpool.cabecalho.montar_cabecalho + Trabalho.cabecalho (convenções Stratum v1)
export function cabecalhoDoNotify(n, en1, en2, ntime, nonce) {
  const [, prev, c1, c2, ramo, ver, nbits] = n;
  const cb = new Uint8Array([...hexBytes(c1), ...en1, ...en2, ...hexBytes(c2)]);
  let raiz = sha256d(cb);
  for (const r of ramo) raiz = sha256d(new Uint8Array([...raiz, ...hexBytes(r)]));
  const cab = new Uint8Array(80);
  cab.set(le32(parseInt(ver, 16)), 0);
  cab.set(trocarPalavras(hexBytes(prev)), 4);
  cab.set(raiz, 36);
  cab.set(le32(ntime), 68);
  cab.set(le32(parseInt(nbits, 16)), 72);
  cab.set(le32(nonce), 76);
  return cab;
}

const DIF1 = 0xffffn << 208n;
export function alvoDeDificuldade(d) {
  if (Number.isInteger(d)) return DIF1 / BigInt(d);
  const escala = 10n ** 12n;
  let a = (DIF1 * escala) / BigInt(Math.max(1, Math.round(d * 1e12)));
  const max = (1n << 256n) - 1n;
  return a > max ? max : a;
}

// procura nonce em [nonceInicial, nonceInicial+passos): devolve {nonce, hashHex} ou null
export function minerar({ cabecalho76Hex, alvoHex, nonceInicial, passos }) {
  const cab = hexBytes(cabecalho76Hex);
  const msg = new Uint8Array(128);
  msg.set([0x50, 0x54, 0x47, 0x01]); msg.set(cab, 4);       // "PTG\x01" + 76 bytes
  msg[84] = 0x80; msg[126] = (84 * 8) >>> 8; msg[127] = (84 * 8) & 255;
  const meio = comprimir(H0, msg, 0);                        // primeiro bloco: fixo para o trabalho
  const seg = new Uint8Array(64); seg[32] = 0x80; seg[62] = 1; // segundo SHA: 32 bytes -> 256 bits
  const alvo = hexBytes(alvoHex);                             // big-endian
  for (let k = 0; k < passos; k++) {
    const nonce = (nonceInicial + k) >>> 0;
    msg[80] = nonce & 255; msg[81] = (nonce >>> 8) & 255; msg[82] = (nonce >>> 16) & 255; msg[83] = nonce >>> 24;
    const h1 = comprimir(meio, msg, 64);
    for (let i = 0; i < 8; i++) { const w = h1[i]; seg[4 * i] = w >>> 24; seg[4 * i + 1] = (w >>> 16) & 255; seg[4 * i + 2] = (w >>> 8) & 255; seg[4 * i + 3] = w & 255; }
    const h2 = comprimir(H0, seg, 0);
    // hash em little-endian: o byte mais significativo é o último byte do digest (= byte baixo de h2[7])
    if ((h2[7] & 0xff) > alvo[0]) continue;                   // atalho rápido
    const hash = palavrasBytes(h2);
    let ok = true;
    for (let i = 0; i < 32; i++) { const x = hash[31 - i], y = alvo[i]; if (x !== y) { ok = x < y; break; } }
    if (ok) return { nonce, hashHex: bytesHex(hash) };
  }
  return null;
}
