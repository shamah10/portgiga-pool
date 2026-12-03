// roda com: node web/teste_minerador.mjs  (vetores gerados por testes/gerar_vetores_js.py)
import { readFileSync } from 'node:fs';
import { alvoDeDificuldade, bytesHex, cabecalhoDoNotify, hexBytes, minerar } from './ptg.mjs';

const v = JSON.parse(readFileSync(new URL('./vetores.json', import.meta.url)));
const falha = (m) => { console.error('FALHOU:', m); process.exit(1); };
const cab = cabecalhoDoNotify(v.notify, hexBytes(v.en1), hexBytes(v.en2), v.ntime, v.nonce);
if (bytesHex(cab) !== v.cabecalho) falha('cabeçalho ' + bytesHex(cab));
if (alvoDeDificuldade(v.dif).toString(16).padStart(64, '0') !== v.alvo) falha('alvo dif');
if (alvoDeDificuldade(0.0001).toString(16).padStart(64, '0') !== v.alvo_0001) falha('alvo 0.0001');
const r = minerar({ cabecalho76Hex: v.cabecalho.slice(0, 152), alvoHex: v.alvo, nonceInicial: 0, passos: v.nonce + 10 });
if (!r || r.nonce !== v.nonce || r.hashHex !== v.hash_pow) falha('minerar ' + JSON.stringify(r));
if (minerar({ cabecalho76Hex: v.cabecalho.slice(0, 152), alvoHex: v.alvo, nonceInicial: v.nonce + 1, passos: 1 }) !== null) falha('nonce+1');
console.log('vetores OK');
