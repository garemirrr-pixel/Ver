// Encrypts the chat's GitHub token with the chat password and prints docs/access.json.
// Used by .github/workflows/chat-password.yml. Needs CHAT_TOKEN and CHAT_PASSWORD.
import { webcrypto as crypto } from 'node:crypto';

const token = (process.env.CHAT_TOKEN || '').trim();
const password = process.env.CHAT_PASSWORD || '';
if (!token || !password) {
  console.error('Missing secret: add CHAT_TOKEN and CHAT_PASSWORD under Settings → Secrets and variables → Actions.');
  process.exit(1);
}

// High iteration count makes each password guess slow (~1 s on a phone).
const iterations = 1000000;
const salt = crypto.getRandomValues(new Uint8Array(16));
const iv = crypto.getRandomValues(new Uint8Array(12));
const base = await crypto.subtle.importKey('raw', new TextEncoder().encode(password), 'PBKDF2', false, ['deriveKey']);
const key = await crypto.subtle.deriveKey(
  { name: 'PBKDF2', salt, iterations, hash: 'SHA-256' },
  base, { name: 'AES-GCM', length: 256 }, false, ['encrypt']);
const data = new Uint8Array(await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, key, new TextEncoder().encode(token)));
const b64 = (u) => Buffer.from(u).toString('base64');

console.log(JSON.stringify({
  v: 1, repo: process.env.REPO || undefined, iterations,
  salt: b64(salt), iv: b64(iv), data: b64(data),
}, null, 2));
