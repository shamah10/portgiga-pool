// Worker (módulo) do minerador do navegador: recebe um trabalho, varre nonces e avisa as cotas achadas.
import { minerar } from './ptg.mjs';

let geracao = 0;
self.onmessage = (e) => {
  const g = ++geracao;
  if (e.data.parar) return;
  const { cabecalho76Hex, alvoHex, id, en2, ntime } = e.data;
  let nonce = 0, feitos = 0, t0 = performance.now();
  const PASSO = 20000;
  const laco = () => {
    if (g !== geracao) return;
    const r = minerar({ cabecalho76Hex, alvoHex, nonceInicial: nonce, passos: PASSO });
    if (r) {
      self.postMessage({ achou: true, id, en2, ntime, nonce: r.nonce });
      feitos += r.nonce - nonce + 1; nonce = r.nonce + 1;
    } else { nonce += PASSO; feitos += PASSO; }
    const agora = performance.now();
    if (agora - t0 > 1000) { self.postMessage({ hps: (feitos * 1000) / (agora - t0) }); feitos = 0; t0 = agora; }
    if (nonce >= 0x100000000) { self.postMessage({ esgotou: true, id }); return; }
    setTimeout(laco, 0);
  };
  laco();
};
